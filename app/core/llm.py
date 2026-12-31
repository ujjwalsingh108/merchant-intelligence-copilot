import asyncio
import hashlib
import json
import random
import time
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Any, Protocol

import boto3
import tiktoken
from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from sqlalchemy import text

from app.auth.models import AIUsageLedger
from app.core.application_database import ApplicationSession
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)
_TOKENIZER = tiktoken.get_encoding("cl100k_base")
_TRANSIENT_CATEGORIES = {"provider_timeout", "provider_unavailable", "provider_rate_limited"}


class LLMCallError(RuntimeError):
    def __init__(
        self,
        category: str,
        *,
        retry_after: int | None = None,
        status_code: int = 503,
    ) -> None:
        super().__init__(category)
        self.category = category
        self.retry_after = retry_after
        self.status_code = status_code


@dataclass(frozen=True)
class LLMMessage:
    role: str
    content: str


@dataclass(frozen=True)
class ProviderResponse:
    content: str
    input_tokens: int | None
    output_tokens: int | None
    request_id: str | None = None


@dataclass(frozen=True)
class LLMResponse:
    content: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    prompt_template_id: str
    prompt_template_version: str
    prompt_hash: str
    latency_ms: int
    estimated_cost_usd: float | None


@dataclass(frozen=True)
class ProviderRequest:
    messages: list[LLMMessage]
    model: str
    max_output_tokens: int
    temperature: float
    timeout_seconds: float


class LLMProvider(Protocol):
    name: str

    async def complete(self, request: ProviderRequest) -> ProviderResponse: ...


class LLMQuota(Protocol):
    async def reserve(
        self,
        *,
        company_id: str,
        provider: str,
        estimated_input_tokens: int,
        max_output_tokens: int,
    ) -> Any: ...

    async def reconcile(
        self,
        reservation: Any,
        *,
        actual_tokens: int,
        actual_cost_usd: float | None,
    ) -> None: ...

    async def release(self, reservation: Any) -> None: ...


class GroqProvider:
    name = "groq"

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        if settings.GROQ_API_KEY is None:
            raise LLMCallError("provider_configuration_error")
        model = ChatGroq(
            api_key=settings.GROQ_API_KEY,
            model=request.model,
            temperature=request.temperature,
            max_tokens=request.max_output_tokens,
            timeout=request.timeout_seconds,
            max_retries=0,
        )
        messages = [
            SystemMessage(content=message.content)
            if message.role == "system"
            else HumanMessage(content=message.content)
            for message in request.messages
        ]
        result = await model.ainvoke(messages)
        content = result.content
        if not isinstance(content, str):
            raise LLMCallError("provider_invalid_response", status_code=502)
        usage = getattr(result, "usage_metadata", None) or {}
        if not usage:
            usage = getattr(result, "response_metadata", {}).get("token_usage", {})
        return ProviderResponse(
            content=content,
            input_tokens=_optional_int(usage.get("input_tokens", usage.get("prompt_tokens"))),
            output_tokens=_optional_int(usage.get("output_tokens", usage.get("completion_tokens"))),
            request_id=_safe_request_id(getattr(result, "response_metadata", {}).get("id")),
        )


class BedrockProvider:
    name = "bedrock"

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        if not settings.BEDROCK_ENABLED or not settings.AWS_REGION or not settings.BEDROCK_MODEL_ID:
            raise LLMCallError("provider_configuration_error")
        client = _bedrock_client(settings.AWS_REGION, request.timeout_seconds)
        system = [
            {"text": message.content} for message in request.messages if message.role == "system"
        ]
        messages = [
            {
                "role": "assistant" if message.role == "assistant" else "user",
                "content": [{"text": message.content}],
            }
            for message in request.messages
            if message.role != "system"
        ]

        def converse() -> dict[str, Any]:
            return client.converse(
                modelId=request.model,
                system=system,
                messages=messages,
                inferenceConfig={
                    "maxTokens": request.max_output_tokens,
                    "temperature": request.temperature,
                },
            )

        try:
            response = await asyncio.wait_for(
                asyncio.to_thread(converse),
                timeout=request.timeout_seconds,
            )
        except TimeoutError as exc:
            raise LLMCallError("provider_timeout", status_code=504) from exc
        except (ClientError, BotoCoreError) as exc:
            raise _bedrock_error(exc) from None

        try:
            content = "".join(
                item["text"] for item in response["output"]["message"]["content"] if "text" in item
            )
            usage = response["usage"]
            if not content:
                raise ValueError("empty model response")
        except (KeyError, TypeError, ValueError):
            raise LLMCallError("provider_invalid_response", status_code=502) from None
        return ProviderResponse(
            content=content,
            input_tokens=_optional_int(usage.get("inputTokens")),
            output_tokens=_optional_int(usage.get("outputTokens")),
            request_id=_safe_request_id(response.get("ResponseMetadata", {}).get("RequestId")),
        )


class FakeLLMProvider:
    name = "fake"

    def __init__(self, responses: list[ProviderResponse | LLMCallError]) -> None:
        self.responses = list(responses)
        self.calls: list[ProviderRequest] = []

    async def complete(self, request: ProviderRequest) -> ProviderResponse:
        self.calls.append(request)
        if not self.responses:
            raise LLMCallError("provider_unavailable")
        response = self.responses.pop(0)
        if isinstance(response, LLMCallError):
            raise response
        return response


@lru_cache(maxsize=4)
def _bedrock_client(region: str, timeout_seconds: float) -> Any:
    from botocore.config import Config

    return boto3.client(
        "bedrock-runtime",
        region_name=region,
        config=Config(
            connect_timeout=min(timeout_seconds, 5),
            read_timeout=timeout_seconds,
            retries={"total_max_attempts": 1, "mode": "standard"},
        ),
    )


def estimate_tokens(messages: list[LLMMessage]) -> int:
    content = "\n".join(f"{message.role}:{message.content}" for message in messages)
    return len(_TOKENIZER.encode(content))


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and value >= 0 else None


def _safe_request_id(value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 128:
        return None
    if not all(char.isalnum() or char in "-_." for char in value):
        return None
    return value


def _provider_error(exc: Exception) -> LLMCallError:
    if isinstance(exc, LLMCallError):
        return exc
    name = type(exc).__name__.lower()
    status = getattr(exc, "status_code", None)
    if isinstance(exc, TimeoutError) or "timeout" in name:
        return LLMCallError("provider_timeout", status_code=504)
    if status == 429 or "ratelimit" in name or "throttl" in name:
        retry_after = getattr(exc, "retry_after", None)
        return LLMCallError(
            "provider_rate_limited",
            retry_after=retry_after if isinstance(retry_after, int) else None,
            status_code=429,
        )
    if status in {401, 403} or "auth" in name or "permission" in name:
        return LLMCallError("provider_auth_failed")
    if status in {400, 404, 422} or "validation" in name or "notfound" in name:
        return LLMCallError("provider_configuration_error")
    if status is not None and status >= 500 or "connection" in name or "serviceunavailable" in name:
        return LLMCallError("provider_unavailable")
    return LLMCallError("provider_invalid_response", status_code=502)


def _bedrock_error(exc: ClientError | BotoCoreError) -> LLMCallError:
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        code = str(error.get("Code", "")).lower()
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if "throttl" in code or status == 429:
            return LLMCallError("provider_rate_limited", status_code=429)
        if "accessdenied" in code or "unauthorized" in code or status in {401, 403}:
            return LLMCallError("provider_auth_failed")
        if "validation" in code or "modelnotfound" in code or status == 404:
            return LLMCallError("provider_configuration_error")
        if status and status >= 500:
            return LLMCallError("provider_unavailable")
    if "timeout" in type(exc).__name__.lower():
        return LLMCallError("provider_timeout", status_code=504)
    return LLMCallError("provider_unavailable")


def _pricing(provider: str) -> tuple[float, float]:
    if provider == "groq":
        return (
            settings.LLM_GROQ_INPUT_USD_PER_MILLION,
            settings.LLM_GROQ_OUTPUT_USD_PER_MILLION,
        )
    return (
        settings.LLM_BEDROCK_INPUT_USD_PER_MILLION,
        settings.LLM_BEDROCK_OUTPUT_USD_PER_MILLION,
    )


def estimate_cost(provider: str, input_tokens: int, output_tokens: int) -> float | None:
    input_price, output_price = _pricing(provider)
    if input_price <= 0 or output_price <= 0:
        return None
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


def _model_for(provider: str) -> str:
    if provider == "bedrock" and not settings.BEDROCK_ENABLED:
        raise LLMCallError("provider_configuration_error")
    model = settings.GROQ_MODEL if provider == "groq" else settings.BEDROCK_MODEL_ID
    if not model:
        raise LLMCallError("provider_configuration_error")
    return model


def _provider_for(provider: str) -> LLMProvider:
    if provider == "groq":
        return GroqProvider()
    if provider == "bedrock":
        return BedrockProvider()
    raise LLMCallError("provider_configuration_error")


def _usage_context(tenant: dict[str, Any] | None) -> tuple[str, str, str | None] | None:
    if not tenant:
        return None
    company_id = tenant.get("company_id")
    user_id = tenant.get("user_id")
    data_source_id = tenant.get("data_source_id")
    if not company_id or not user_id:
        raise LLMCallError("provider_configuration_error")
    return str(company_id), str(user_id), str(data_source_id) if data_source_id else None


async def _record_usage(
    *,
    tenant: dict[str, Any] | None,
    request_id: str | None,
    operation: str,
    provider: str,
    model: str,
    template_id: str,
    template_version: str,
    prompt_hash: str,
    input_tokens: int | None,
    output_tokens: int | None,
    estimated_cost_usd: float | None,
    latency_ms: int,
    attempt: int,
    status: str,
    error_category: str | None,
) -> None:
    context = _usage_context(tenant)
    if context is None:
        if settings.APP_ENV.strip().lower() in {"staging", "production", "prod"}:
            raise LLMCallError("usage_ledger_unavailable")
        return
    company_id, user_id, data_source_id = context
    try:
        async with ApplicationSession() as session:
            await session.execute(
                text(
                    "SELECT set_config('app.company_id', :company_id, true), "
                    "set_config('app.user_id', :user_id, true)"
                ),
                {"company_id": company_id, "user_id": user_id},
            )
            session.add(
                AIUsageLedger(
                    company_id=company_id,
                    user_id=user_id,
                    data_source_id=data_source_id,
                    request_id=request_id,
                    operation=operation,
                    provider=provider,
                    model=model,
                    prompt_template_id=template_id,
                    prompt_template_version=template_version,
                    prompt_hash=prompt_hash,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    total_tokens=(
                        input_tokens + output_tokens
                        if input_tokens is not None and output_tokens is not None
                        else None
                    ),
                    estimated_cost_usd=(
                        Decimal(str(estimated_cost_usd)) if estimated_cost_usd is not None else None
                    ),
                    currency="USD" if estimated_cost_usd is not None else None,
                    pricing_version="configured" if estimated_cost_usd is not None else None,
                    latency_ms=max(0, latency_ms),
                    attempt=attempt,
                    status=status,
                    error_category=error_category,
                    cache_hit=False,
                )
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error("ai_usage_ledger_write_failed (error_type=%s)", type(exc).__name__)
        if settings.LLM_LEDGER_FAIL_CLOSED:
            raise LLMCallError("usage_ledger_unavailable") from None


async def _invoke_provider(
    *,
    provider_name: str,
    messages: list[LLMMessage],
    model: str,
    operation: str,
    tenant: dict[str, Any] | None,
    request_id: str | None,
    template_id: str,
    template_version: str,
    prompt_hash: str,
    temperature: float,
    max_output_tokens: int,
    deadline: float,
    attempt_offset: int,
    adapter: LLMProvider | None,
    quota: LLMQuota | None,
    success_status: str,
    failure_status: str,
) -> LLMResponse:
    input_tokens = estimate_tokens(messages)
    if input_tokens > settings.LLM_MAX_INPUT_TOKENS:
        raise LLMCallError("input_token_limit", status_code=413)
    selected_adapter = adapter or _provider_for(provider_name)
    final_error: LLMCallError | None = None
    for attempt in range(1, settings.LLM_MAX_RETRIES + 2):
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise LLMCallError("deadline_exceeded", status_code=504)
        timeout = min(settings.LLM_REQUEST_TIMEOUT_SECONDS, remaining)
        request = ProviderRequest(
            messages=messages,
            model=model,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            timeout_seconds=timeout,
        )
        started = time.perf_counter()
        reservation = None
        company_id = tenant.get("company_id") if tenant else None
        if quota is not None and company_id:
            try:
                reservation = await quota.reserve(
                    company_id=str(company_id),
                    provider=provider_name,
                    estimated_input_tokens=input_tokens,
                    max_output_tokens=max_output_tokens,
                )
            except LLMCallError as quota_error:
                await _record_usage(
                    tenant=tenant,
                    request_id=request_id,
                    operation=operation,
                    provider=provider_name,
                    model=model,
                    template_id=template_id,
                    template_version=template_version,
                    prompt_hash=prompt_hash,
                    input_tokens=input_tokens,
                    output_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=0,
                    attempt=attempt_offset + attempt,
                    status="quota_denied",
                    error_category=quota_error.category,
                )
                raise
            except Exception:  # noqa: BLE001
                raise LLMCallError("quota_backend_unavailable") from None
        elif settings.APP_ENV.strip().lower() in {"staging", "production", "prod"}:
            raise LLMCallError("quota_backend_unavailable")
        try:
            result = await asyncio.wait_for(selected_adapter.complete(request), timeout=timeout)
        except asyncio.CancelledError:
            if quota is not None and reservation is not None:
                try:
                    reserved_cost = getattr(reservation, "reserved_cost_micros", 0) / 1_000_000
                    await quota.reconcile(
                        reservation,
                        actual_tokens=reservation.reserved_tokens,
                        actual_cost_usd=reserved_cost,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.error(
                        "llm_quota_reconciliation_failed_on_cancel (error_type=%s)",
                        type(exc).__name__,
                    )
            raise
        except Exception as exc:  # noqa: BLE001
            provider_error = _provider_error(exc)
            latency_ms = round((time.perf_counter() - started) * 1000)
            if quota is not None and reservation is not None:
                try:
                    reserved_cost = getattr(reservation, "reserved_cost_micros", 0) / 1_000_000
                    await quota.reconcile(
                        reservation,
                        actual_tokens=reservation.reserved_tokens,
                        actual_cost_usd=reserved_cost,
                    )
                except Exception:  # noqa: BLE001
                    raise LLMCallError("quota_backend_unavailable") from None
                reservation = None
            await _record_usage(
                tenant=tenant,
                request_id=request_id,
                operation=operation,
                provider=provider_name,
                model=model,
                template_id=template_id,
                template_version=template_version,
                prompt_hash=prompt_hash,
                input_tokens=input_tokens,
                output_tokens=None,
                estimated_cost_usd=None,
                latency_ms=latency_ms,
                attempt=attempt_offset + attempt,
                status=(
                    failure_status
                    if failure_status != "provider_error"
                    else (
                        "timeout"
                        if provider_error.category == "provider_timeout"
                        else "provider_error"
                    )
                ),
                error_category=provider_error.category,
            )
            final_error = provider_error
            remaining = deadline - asyncio.get_running_loop().time()
            if (
                provider_error.category not in _TRANSIENT_CATEGORIES
                or attempt > settings.LLM_MAX_RETRIES
            ):
                break
            delay_cap = min(1.0, 0.25 * (2 ** (attempt - 1)))
            delay = (
                provider_error.retry_after
                if provider_error.retry_after is not None
                else random.uniform(0, delay_cap)
            )
            if delay >= remaining:
                break
            await asyncio.sleep(max(0, delay))
            continue

        latency_ms = round((time.perf_counter() - started) * 1000)
        used_input = result.input_tokens if result.input_tokens is not None else input_tokens
        used_output = result.output_tokens
        if used_output is None or used_output > max_output_tokens:
            invalid_response_error = LLMCallError("provider_invalid_response", status_code=502)
            if quota is not None and reservation is not None:
                reserved_cost = getattr(reservation, "reserved_cost_micros", 0) / 1_000_000
                try:
                    await quota.reconcile(
                        reservation,
                        actual_tokens=reservation.reserved_tokens,
                        actual_cost_usd=reserved_cost,
                    )
                except Exception:  # noqa: BLE001
                    raise LLMCallError("quota_backend_unavailable") from None
            await _record_usage(
                tenant=tenant,
                request_id=request_id,
                operation=operation,
                provider=provider_name,
                model=model,
                template_id=template_id,
                template_version=template_version,
                prompt_hash=prompt_hash,
                input_tokens=used_input,
                output_tokens=used_output,
                estimated_cost_usd=None,
                latency_ms=latency_ms,
                attempt=attempt_offset + attempt,
                status=failure_status if failure_status != "provider_error" else "provider_error",
                error_category=invalid_response_error.category,
            )
            raise invalid_response_error
        cost = estimate_cost(provider_name, used_input, used_output)
        if quota is not None and reservation is not None:
            try:
                await quota.reconcile(
                    reservation,
                    actual_tokens=used_input + used_output,
                    actual_cost_usd=cost,
                )
            except Exception:  # noqa: BLE001
                raise LLMCallError("quota_backend_unavailable") from None
        await _record_usage(
            tenant=tenant,
            request_id=request_id,
            operation=operation,
            provider=provider_name,
            model=model,
            template_id=template_id,
            template_version=template_version,
            prompt_hash=prompt_hash,
            input_tokens=used_input,
            output_tokens=used_output,
            estimated_cost_usd=cost,
            latency_ms=latency_ms,
            attempt=attempt_offset + attempt,
            status=success_status,
            error_category=None,
        )
        return LLMResponse(
            content=result.content,
            provider=provider_name,
            model=model,
            input_tokens=used_input,
            output_tokens=used_output,
            prompt_template_id=template_id,
            prompt_template_version=template_version,
            prompt_hash=prompt_hash,
            latency_ms=latency_ms,
            estimated_cost_usd=cost,
        )
    if final_error is None:
        raise LLMCallError("provider_unavailable")
    raise final_error


async def invoke_llm(
    *,
    system_prompt: str,
    user_prompt: str,
    operation: str,
    template_id: str,
    template_version: str,
    tenant: dict[str, Any] | None,
    request_id: str | None = None,
    temperature: float = 0.0,
    max_output_tokens: int | None = None,
    deadline: float | None = None,
    adapter: LLMProvider | None = None,
    fallback_adapter: LLMProvider | None = None,
    quota: LLMQuota | None = None,
) -> LLMResponse:
    messages = [
        LLMMessage("system", system_prompt),
        LLMMessage("user", user_prompt),
    ]
    max_tokens = min(
        max_output_tokens or settings.LLM_MAX_OUTPUT_TOKENS, settings.LLM_MAX_OUTPUT_TOKENS
    )
    prompt_hash = hashlib.sha256(
        json.dumps(
            [(message.role, message.content) for message in messages],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    hard_deadline = deadline or (
        asyncio.get_running_loop().time() + settings.QUERY_DEADLINE_SECONDS
    )
    primary = settings.LLM_PROVIDER
    try:
        return await _invoke_provider(
            provider_name=primary,
            messages=messages,
            model=_model_for(primary),
            operation=operation,
            tenant=tenant,
            request_id=request_id,
            template_id=template_id,
            template_version=template_version,
            prompt_hash=prompt_hash,
            temperature=temperature,
            max_output_tokens=max_tokens,
            deadline=hard_deadline,
            attempt_offset=0,
            adapter=adapter,
            quota=quota,
            success_status="success",
            failure_status="provider_error",
        )
    except LLMCallError as primary_error:
        tenant_is_demo = bool(tenant and tenant.get("kind") == "demo_olist")
        fallback_provider = settings.LLM_FALLBACK_PROVIDER
        if (
            not settings.LLM_FALLBACK_ENABLED
            or fallback_provider is None
            or fallback_provider == primary
            or (fallback_provider == "bedrock" and not settings.BEDROCK_ENABLED)
            or primary_error.category not in _TRANSIENT_CATEGORIES
            or (not tenant_is_demo and not settings.LLM_FALLBACK_ALLOW_REAL_COMPANY)
        ):
            raise
        return await _invoke_provider(
            provider_name=fallback_provider,
            messages=messages,
            model=_model_for(fallback_provider),
            operation=operation,
            tenant=tenant,
            request_id=request_id,
            template_id=template_id,
            template_version=template_version,
            prompt_hash=prompt_hash,
            temperature=temperature,
            max_output_tokens=max_tokens,
            deadline=hard_deadline,
            attempt_offset=settings.LLM_MAX_RETRIES + 1,
            adapter=fallback_adapter,
            quota=quota,
            success_status="fallback_success",
            failure_status="fallback_failed",
        )


def map_llm_error(error: LLMCallError) -> tuple[int, str]:
    status_by_category = {
        "provider_timeout": 504,
        "deadline_exceeded": 504,
        "provider_rate_limited": 429,
        "quota_exceeded": 429,
        "budget_exceeded": 429,
        "provider_unavailable": 503,
        "provider_auth_failed": 503,
        "provider_configuration_error": 503,
        "usage_ledger_unavailable": 503,
        "provider_invalid_response": 502,
        "provider_content_rejected": 502,
        "input_token_limit": 413,
    }
    return status_by_category.get(error.category, 503), error.category

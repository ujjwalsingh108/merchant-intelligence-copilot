import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from botocore.exceptions import ClientError
from pydantic import SecretStr

from app.core import llm
from app.core.config import settings
from app.core.llm_quota import CompanyLLMQuota

TENANT = {
    "company_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
    "user_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
    "data_source_id": "cccccccc-cccc-cccc-cccc-cccccccccccc",
    "kind": "tenant_schema",
}


def _response(content: str = "SELECT 1") -> llm.ProviderResponse:
    return llm.ProviderResponse(
        content=content,
        input_tokens=8,
        output_tokens=3,
        request_id="provider-request-1",
    )


def _call(**kwargs):
    return llm.invoke_llm(
        system_prompt="Only return a read-only query.",
        user_prompt="How many orders?",
        operation="sql_generation",
        template_id="sql_generation",
        template_version="1",
        tenant=TENANT,
        request_id="request-1",
        max_output_tokens=16,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_fake_provider_success_records_metadata_without_prompt(monkeypatch) -> None:
    record = AsyncMock()
    monkeypatch.setattr(llm, "_record_usage", record)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_GROQ_INPUT_USD_PER_MILLION", 0.5)
    monkeypatch.setattr(settings, "LLM_GROQ_OUTPUT_USD_PER_MILLION", 1.0)
    provider = llm.FakeLLMProvider([_response()])

    result = await _call(adapter=provider)

    assert result.content == "SELECT 1"
    assert result.provider == "groq"
    assert result.model == settings.GROQ_MODEL
    assert len(result.prompt_hash) == 64
    assert result.estimated_cost_usd is not None
    assert result.input_tokens == 8
    recorded_call = record.await_args
    assert recorded_call is not None
    recorded_metadata = recorded_call.kwargs
    assert recorded_metadata["provider"] == "groq"
    assert recorded_metadata["model"] == settings.GROQ_MODEL
    assert recorded_metadata["template_id"] == "sql_generation"
    assert recorded_metadata["template_version"] == "1"
    assert recorded_metadata["prompt_hash"] == result.prompt_hash
    assert recorded_metadata["input_tokens"] == 8
    assert recorded_metadata["output_tokens"] == 3
    assert recorded_metadata["latency_ms"] >= 0
    assert recorded_metadata["status"] == "success"
    assert recorded_metadata["estimated_cost_usd"] == result.estimated_cost_usd
    assert "user_prompt" not in recorded_call.kwargs
    assert "How many orders?" not in repr(recorded_call.kwargs)


@pytest.mark.asyncio
async def test_provider_timeout_retries_once_then_succeeds(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 1)
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    provider = llm.FakeLLMProvider([llm.LLMCallError("provider_timeout"), _response("SELECT 2")])

    result = await _call(adapter=provider)

    assert result.content == "SELECT 2"
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_authentication_error_is_not_retried(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 3)
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    provider = llm.FakeLLMProvider([llm.LLMCallError("provider_auth_failed")])

    with pytest.raises(llm.LLMCallError, match="provider_auth_failed"):
        await _call(adapter=provider)

    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_input_token_cap_rejects_before_provider_call(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MAX_INPUT_TOKENS", 1)
    provider = llm.FakeLLMProvider([_response()])

    with pytest.raises(llm.LLMCallError, match="input_token_limit"):
        await _call(adapter=provider)

    assert provider.calls == []


@pytest.mark.asyncio
async def test_output_token_cap_rejects_provider_overrun(monkeypatch) -> None:
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    provider = llm.FakeLLMProvider(
        [llm.ProviderResponse("too long", input_tokens=8, output_tokens=17)]
    )

    with pytest.raises(llm.LLMCallError, match="provider_invalid_response"):
        await _call(adapter=provider)


class DeniedQuota:
    async def reserve(self, **_kwargs):
        raise llm.LLMCallError("quota_exceeded", retry_after=60, status_code=429)


@pytest.mark.asyncio
async def test_quota_denial_is_recorded_before_provider_call(monkeypatch) -> None:
    record = AsyncMock()
    monkeypatch.setattr(llm, "_record_usage", record)
    provider = llm.FakeLLMProvider([_response()])

    with pytest.raises(llm.LLMCallError, match="quota_exceeded"):
        await _call(adapter=provider, quota=DeniedQuota())

    assert provider.calls == []
    recorded_call = record.await_args
    assert recorded_call is not None
    assert recorded_call.kwargs["status"] == "quota_denied"


@pytest.mark.asyncio
async def test_quota_reserves_provider_cost_in_micros(monkeypatch) -> None:
    redis = MagicMock()
    redis.eval = AsyncMock(return_value=[1, b"reserved"])
    monkeypatch.setattr(settings, "LLM_GROQ_INPUT_USD_PER_MILLION", 1.0)
    monkeypatch.setattr(settings, "LLM_GROQ_OUTPUT_USD_PER_MILLION", 2.0)

    reservation = await CompanyLLMQuota(redis).reserve(
        company_id=TENANT["company_id"],
        provider="groq",
        estimated_input_tokens=1000,
        max_output_tokens=1000,
    )

    assert reservation.reserved_cost_micros == 3000
    assert redis.eval.call_args.args[-9] == "3000"


@pytest.mark.asyncio
async def test_fallback_is_disabled_by_default_for_real_company(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "bedrock-test-model")
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    primary = llm.FakeLLMProvider([llm.LLMCallError("provider_unavailable")])
    fallback = llm.FakeLLMProvider([_response("must not be used")])

    with pytest.raises(llm.LLMCallError, match="provider_unavailable"):
        await _call(adapter=primary, fallback_adapter=fallback)

    assert len(primary.calls) == 1
    assert fallback.calls == []


@pytest.mark.asyncio
async def test_bedrock_selection_without_enablement_fails_without_fallback(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "groq")
    primary = llm.FakeLLMProvider([_response()])
    fallback = llm.FakeLLMProvider([_response("must not be called")])

    with pytest.raises(llm.LLMCallError, match="provider_configuration_error"):
        await _call(adapter=primary, fallback_adapter=fallback)

    assert primary.calls == []
    assert fallback.calls == []


@pytest.mark.asyncio
async def test_groq_failure_does_not_fall_back_to_disabled_bedrock(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_FALLBACK_ALLOW_REAL_COMPANY", True)
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    primary = llm.FakeLLMProvider([llm.LLMCallError("provider_unavailable")])
    fallback = llm.FakeLLMProvider([_response("must not be called")])

    with pytest.raises(llm.LLMCallError, match="provider_unavailable"):
        await _call(adapter=primary, fallback_adapter=fallback)

    assert len(primary.calls) == 1
    assert fallback.calls == []


@pytest.mark.asyncio
async def test_approved_demo_fallback_records_actual_provider(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "bedrock-test-model")
    record = AsyncMock()
    monkeypatch.setattr(llm, "_record_usage", record)
    primary = llm.FakeLLMProvider([llm.LLMCallError("provider_unavailable")])
    fallback = llm.FakeLLMProvider([_response("fallback answer")])

    result = await llm.invoke_llm(
        system_prompt="System",
        user_prompt="Question",
        operation="synthesis",
        template_id="answer_synthesis",
        template_version="1",
        tenant={**TENANT, "kind": "demo_olist"},
        adapter=primary,
        fallback_adapter=fallback,
    )

    assert result.provider == "bedrock"
    assert result.content == "fallback answer"
    assert record.await_args_list[-1].kwargs["status"] == "fallback_success"


@pytest.mark.asyncio
async def test_real_company_fallback_requires_explicit_approval(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ALLOW_REAL_COMPANY", False)
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "bedrock-test-model")
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    primary = llm.FakeLLMProvider([llm.LLMCallError("provider_unavailable")])
    fallback = llm.FakeLLMProvider([_response("must not be used")])

    with pytest.raises(llm.LLMCallError, match="provider_unavailable"):
        await _call(adapter=primary, fallback_adapter=fallback)

    assert fallback.calls == []


@pytest.mark.asyncio
async def test_fallback_failure_is_explicit_and_recorded(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDER", "bedrock")
    monkeypatch.setattr(settings, "LLM_FALLBACK_ALLOW_REAL_COMPANY", True)
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "bedrock-test-model")
    record = AsyncMock()
    monkeypatch.setattr(llm, "_record_usage", record)
    primary = llm.FakeLLMProvider([llm.LLMCallError("provider_timeout")])
    fallback = llm.FakeLLMProvider([llm.LLMCallError("provider_unavailable")])

    with pytest.raises(llm.LLMCallError, match="provider_unavailable"):
        await _call(adapter=primary, fallback_adapter=fallback)

    assert record.await_args_list[-1].kwargs["status"] == "fallback_failed"


@pytest.mark.asyncio
async def test_groq_adapter_disables_sdk_retries_and_maps_usage(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("test-key"))
    model = MagicMock()
    model.ainvoke = AsyncMock(
        return_value=SimpleNamespace(
            content="SELECT 1",
            usage_metadata={"input_tokens": 4, "output_tokens": 2},
            response_metadata={"id": "req-1"},
        )
    )
    with patch("app.core.llm.ChatGroq", return_value=model) as constructor:
        result = await llm.GroqProvider().complete(
            llm.ProviderRequest(
                messages=[llm.LLMMessage("user", "question")],
                model="groq-test-model",
                max_output_tokens=10,
                temperature=0,
                timeout_seconds=2,
            )
        )
    assert result.input_tokens == 4
    assert result.output_tokens == 2
    assert result.request_id == "req-1"
    assert constructor.call_args.kwargs["max_retries"] == 0
    assert constructor.call_args.kwargs["timeout"] == 2


@pytest.mark.asyncio
async def test_groq_adapter_errors_map_to_provider_categories(monkeypatch) -> None:
    monkeypatch.setattr(settings, "GROQ_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    model = MagicMock()
    model.ainvoke = AsyncMock(side_effect=TimeoutError())
    with patch("app.core.llm.ChatGroq", return_value=model):
        with pytest.raises(llm.LLMCallError, match="provider_timeout"):
            await _call(adapter=llm.GroqProvider())

    class AuthenticationError(Exception):
        status_code = 401

    model.ainvoke = AsyncMock(side_effect=AuthenticationError())
    with patch("app.core.llm.ChatGroq", return_value=model):
        with pytest.raises(llm.LLMCallError, match="provider_auth_failed"):
            await _call(adapter=llm.GroqProvider())


@pytest.mark.asyncio
async def test_bedrock_converse_uses_default_client_and_maps_usage(monkeypatch) -> None:
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", True)
    monkeypatch.setattr(settings, "AWS_REGION", "test-region-1")
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "bedrock-test-model")
    client = MagicMock()
    client.converse.return_value = {
        "output": {"message": {"content": [{"text": "answer"}]}},
        "usage": {"inputTokens": 12, "outputTokens": 6, "totalTokens": 18},
        "ResponseMetadata": {"RequestId": "bedrock-request-1"},
    }
    with patch("app.core.llm._bedrock_client", return_value=client):
        result = await llm.BedrockProvider().complete(
            llm.ProviderRequest(
                messages=[
                    llm.LLMMessage("system", "system prompt"),
                    llm.LLMMessage("user", "question"),
                ],
                model="bedrock-test-model",
                max_output_tokens=32,
                temperature=0.2,
                timeout_seconds=2,
            )
        )
    assert result.content == "answer"
    assert result.input_tokens == 12
    assert result.output_tokens == 6
    assert result.request_id == "bedrock-request-1"
    client.converse.assert_called_once()
    assert client.converse.call_args.kwargs["modelId"] == "bedrock-test-model"


@pytest.mark.asyncio
async def test_bedrock_adapter_is_disabled_without_explicit_enablement(monkeypatch) -> None:
    monkeypatch.setattr(settings, "BEDROCK_ENABLED", False)
    monkeypatch.setattr(settings, "AWS_REGION", "test-region-1")
    monkeypatch.setattr(settings, "BEDROCK_MODEL_ID", "bedrock-test-model")
    with patch("app.core.llm._bedrock_client") as client_factory:
        with pytest.raises(llm.LLMCallError, match="provider_configuration_error"):
            await llm.BedrockProvider().complete(
                llm.ProviderRequest(
                    messages=[llm.LLMMessage("user", "question")],
                    model="bedrock-test-model",
                    max_output_tokens=10,
                    temperature=0,
                    timeout_seconds=2,
                )
            )
    client_factory.assert_not_called()


def test_bedrock_throttling_error_maps_to_stable_category() -> None:
    error = ClientError(
        {"Error": {"Code": "ThrottlingException"}, "ResponseMetadata": {"HTTPStatusCode": 429}},
        "Converse",
    )
    mapped = llm._bedrock_error(error)
    assert mapped.category == "provider_rate_limited"
    assert mapped.status_code == 429


@pytest.mark.asyncio
async def test_provider_call_timeout_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(settings, "LLM_REQUEST_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())

    class SlowProvider:
        name = "fake"

        async def complete(self, _request):
            await asyncio.sleep(1)
            return _response()

    with pytest.raises(llm.LLMCallError, match="provider_timeout"):
        await _call(adapter=SlowProvider())


@pytest.mark.asyncio
async def test_cancellation_reconciles_quota_reservation(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 0)
    monkeypatch.setattr(llm, "_record_usage", AsyncMock())
    reservation = SimpleNamespace(reserved_tokens=20, reserved_cost_micros=500)
    reconcile = AsyncMock()

    class Quota:
        async def reserve(self, **_kwargs):
            return reservation

        async def reconcile(self, selected, **kwargs):
            await reconcile(selected, **kwargs)

        async def release(self, _reservation):
            return None

    class CancellableProvider:
        name = "fake"

        async def complete(self, _request):
            await asyncio.Event().wait()
            return _response()

    task = asyncio.create_task(_call(adapter=CancellableProvider(), quota=Quota()))
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    reconcile.assert_awaited_once_with(
        reservation,
        actual_tokens=20,
        actual_cost_usd=0.0005,
    )

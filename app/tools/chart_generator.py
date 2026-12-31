import asyncio
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from e2b_code_interpreter import Sandbox
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable

from app.core.config import settings
from app.core.llm import LLMQuota, invoke_llm
from app.core.logging import get_logger

logger = get_logger(__name__)

CHART_SYSTEM_PROMPT = """You are a Senior Data Visualization Engineer.
Write clean Python code using `matplotlib.pyplot` (as `plt`) to visualize the provided dataset.

Rules:
- A pandas DataFrame named `df` is ALREADY loaded in memory. Do NOT recreate `df` or read files.
- Use `plt.figure(figsize=(10, 5))` and call `plt.tight_layout()` followed by `plt.show()`.
- Include a clear title, labeled axes, and readable tick formatting.
- Return ONLY raw Python code with no explanations or markdown fences.
"""


@dataclass(frozen=True)
class ChartResult:
    code: str
    image_base64: str | None
    stdout: str
    error: str | None = None


def extract_python_code(raw_text: str) -> str:
    fenced = re.search(r"```(?:python)?\s*(.*?)```", raw_text, re.IGNORECASE | re.DOTALL)
    candidate = fenced.group(1) if fenced else raw_text
    return candidate.strip()


async def generate_chart_code(
    question: str,
    columns: list[str],
    sample_rows: list[dict[str, Any]],
    llm: Runnable[Any, Any] | None = None,
    tenant: dict[str, Any] | None = None,
    request_id: str | None = None,
    deadline: float | None = None,
    quota: LLMQuota | None = None,
) -> str:
    sample_json = json.dumps(sample_rows[:5], default=str, indent=2)

    user_prompt = (
        f"User Question: {question}\n"
        f"Columns: {columns}\n"
        f"Sample Rows (first 5):\n{sample_json}\n\n"
        "Write matplotlib code using `df` to best answer this question."
    )
    if llm is None:
        response = await invoke_llm(
            system_prompt=CHART_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            operation="chart_spec",
            template_id="chart_code",
            template_version="1",
            tenant=tenant,
            request_id=request_id,
            temperature=0.0,
            max_output_tokens=1024,
            deadline=deadline,
            quota=quota,
        )
        return extract_python_code(response.content)
    response = await llm.ainvoke(
        [
            SystemMessage(content=CHART_SYSTEM_PROMPT),
            HumanMessage(content=user_prompt),
        ]
    )
    return extract_python_code(str(response.content))


def _run_in_sandbox_sync(
    code: str,
    rows: list[dict[str, Any]],
    api_key: str,
    sandbox_factory: Callable[..., Any] = Sandbox.create,
    timeout_seconds: float = 30,
    termination_timeout_seconds: float = 5,
) -> ChartResult:
    data_json = json.dumps(rows, default=str)
    if len(data_json.encode()) > 1_000_000 or len(code.encode()) > 16_384:
        return ChartResult(code="", image_base64=None, stdout="", error="chart_payload_too_large")
    setup_code = (
        "import json\n"
        "import pandas as pd\n"
        "import matplotlib.pyplot as plt\n"
        f"_raw_data = json.loads({data_json!r})\n"
        "df = pd.DataFrame(_raw_data)\n"
    )
    full_code = f"{setup_code}\n{code}"

    sandbox = None
    started = time.monotonic()
    try:
        sandbox = sandbox_factory(
            api_key=api_key,
            timeout=timeout_seconds,
            request_timeout=timeout_seconds,
            allow_internet_access=False,
        )
        execution_timeout = (
            timeout_seconds - (time.monotonic() - started) - termination_timeout_seconds
        )
        if execution_timeout <= 0:
            return ChartResult(code="", image_base64=None, stdout="", error="chart_timeout")
        execution = sandbox.run_code(
            full_code,
            timeout=execution_timeout,
            request_timeout=execution_timeout,
        )
    except TimeoutError:
        return ChartResult(code="", image_base64=None, stdout="", error="chart_timeout")
    except Exception as exc:  # noqa: BLE001
        logger.warning("E2B chart call failed (error_type=%s)", type(exc).__name__)
        return ChartResult(code="", image_base64=None, stdout="", error="chart_failed")
    finally:
        if sandbox is not None:
            try:
                sandbox.kill(request_timeout=termination_timeout_seconds)
            except Exception as exc:  # noqa: BLE001
                logger.warning("E2B sandbox cleanup failed (error_type=%s)", type(exc).__name__)

    stdout = "\n".join(execution.logs.stdout) if execution.logs and execution.logs.stdout else ""
    if execution.error:
        logger.warning("E2B sandbox execution returned an error")
        return ChartResult(code=code, image_base64=None, stdout="", error="chart_failed")

    image_b64: str | None = None
    for result in execution.results or []:
        if getattr(result, "png", None):
            image_b64 = result.png
            break

    logger.info("E2B chart execution finished (has_image=%s)", image_b64 is not None)
    return ChartResult(code=code, image_base64=image_b64, stdout=stdout, error=None)


async def execute_chart_in_sandbox(
    code: str,
    rows: list[dict[str, Any]],
    api_key: str | None = None,
    sandbox_factory: Callable[..., Any] = Sandbox.create,
) -> ChartResult:
    if settings.CHART_GENERATION_MODE == "disabled":
        return ChartResult(code="", image_base64=None, stdout="", error="chart_unavailable")
    resolved_key = api_key or (
        settings.E2B_API_KEY.get_secret_value() if settings.E2B_API_KEY else ""
    )
    if not resolved_key:
        raise ValueError("E2B_API_KEY is not configured")
    work = partial(
        _run_in_sandbox_sync,
        code,
        rows,
        resolved_key,
        sandbox_factory,
        settings.E2B_TIMEOUT_SECONDS,
        settings.E2B_TERMINATION_TIMEOUT_SECONDS,
    )
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(work),
            timeout=settings.E2B_TIMEOUT_SECONDS + settings.E2B_TERMINATION_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        return ChartResult(code="", image_base64=None, stdout="", error="chart_timeout")

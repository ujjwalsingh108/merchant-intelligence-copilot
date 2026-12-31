import asyncio
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from e2b_code_interpreter import Sandbox
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import Runnable

from app.core.config import settings
from app.core.llm import get_resilient_llm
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
) -> str:
    model = llm or get_resilient_llm(temperature=0.0, max_tokens=1024)
    sample_json = json.dumps(sample_rows[:5], default=str, indent=2)

    user_prompt = (
        f"User Question: {question}\n"
        f"Columns: {columns}\n"
        f"Sample Rows (first 5):\n{sample_json}\n\n"
        "Write matplotlib code using `df` to best answer this question."
    )
    messages = [
        SystemMessage(content=CHART_SYSTEM_PROMPT),
        HumanMessage(content=user_prompt),
    ]
    response = await model.ainvoke(messages)
    return extract_python_code(str(response.content))


def _run_in_sandbox_sync(
    code: str,
    rows: list[dict[str, Any]],
    api_key: str,
    sandbox_factory: Callable[..., Any] = Sandbox.create,
) -> ChartResult:
    data_json = json.dumps(rows, default=str)
    setup_code = (
        "import json\n"
        "import pandas as pd\n"
        "import matplotlib.pyplot as plt\n"
        f"_raw_data = json.loads({data_json!r})\n"
        "df = pd.DataFrame(_raw_data)\n"
    )
    full_code = f"{setup_code}\n{code}"

    with sandbox_factory(api_key=api_key) as sandbox:
        execution = sandbox.run_code(full_code)

    stdout = "\n".join(execution.logs.stdout) if execution.logs and execution.logs.stdout else ""
    if execution.error:
        err_msg = f"{execution.error.name}: {execution.error.value}"
        logger.error("E2B sandbox execution error: %s", err_msg)
        return ChartResult(code=code, image_base64=None, stdout=stdout, error=err_msg)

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
    resolved_key = api_key or (
        settings.E2B_API_KEY.get_secret_value() if settings.E2B_API_KEY else ""
    )
    if not resolved_key:
        msg = "E2B_API_KEY is not configured."
        raise ValueError(msg)

    return await asyncio.to_thread(
        _run_in_sandbox_sync,
        code,
        rows,
        resolved_key,
        sandbox_factory,
    )

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import settings
from app.tools.chart_generator import (
    execute_chart_in_sandbox,
    extract_python_code,
    generate_chart_code,
)


def test_extract_python_code_strips_markdown_fences() -> None:
    raw = "```python\nplt.plot(df['x'], df['y'])\nplt.show()\n```"
    assert extract_python_code(raw) == "plt.plot(df['x'], df['y'])\nplt.show()"


@pytest.mark.asyncio
async def test_generate_chart_code_returns_clean_python() -> None:
    mock_llm = AsyncMock()
    mock_llm.ainvoke.return_value = SimpleNamespace(
        content="```python\ndf.plot(kind='bar', x='state', y='revenue')\nplt.show()\n```"
    )

    code = await generate_chart_code(
        question="Revenue by state",
        columns=["state", "revenue"],
        sample_rows=[{"state": "SP", "revenue": 1500.0}],
        llm=mock_llm,
    )
    assert "df.plot" in code
    assert "```" not in code
    mock_llm.ainvoke.assert_awaited_once()


@pytest.mark.asyncio
async def test_execute_chart_in_sandbox_returns_base64_png() -> None:
    fake_execution = SimpleNamespace(
        logs=SimpleNamespace(stdout=["Chart generated"]),
        error=None,
        results=[SimpleNamespace(png="iVBORw0KGgoAAAANSUhEUg==")],
    )
    mock_sandbox = MagicMock()
    mock_sandbox.run_code.return_value = fake_execution
    mock_sandbox.__enter__.return_value = mock_sandbox
    mock_sandbox.__exit__.return_value = None

    factory = MagicMock(return_value=mock_sandbox)

    result = await execute_chart_in_sandbox(
        code="plt.bar(df['state'], df['revenue'])\nplt.show()",
        rows=[{"state": "SP", "revenue": 1500.0}],
        api_key="test-e2b-key",
        sandbox_factory=factory,
    )

    assert result.error is None
    assert result.image_base64 == "iVBORw0KGgoAAAANSUhEUg=="
    assert result.stdout == "Chart generated"
    assert mock_sandbox.kill.call_args.kwargs["request_timeout"] == (
        settings.E2B_TERMINATION_TIMEOUT_SECONDS
    )
    factory.assert_called_once_with(
        api_key="test-e2b-key",
        timeout=settings.E2B_TIMEOUT_SECONDS,
        request_timeout=settings.E2B_TIMEOUT_SECONDS,
        allow_internet_access=False,
    )


@pytest.mark.asyncio
async def test_execute_chart_in_sandbox_captures_runtime_error() -> None:
    fake_execution = SimpleNamespace(
        logs=SimpleNamespace(stdout=[]),
        error=SimpleNamespace(name="KeyError", value="'missing_col'"),
        results=[],
    )
    mock_sandbox = MagicMock()
    mock_sandbox.run_code.return_value = fake_execution
    mock_sandbox.__enter__.return_value = mock_sandbox
    mock_sandbox.__exit__.return_value = None

    result = await execute_chart_in_sandbox(
        code="df['missing_col'].plot()",
        rows=[{"state": "SP"}],
        api_key="test-e2b-key",
        sandbox_factory=MagicMock(return_value=mock_sandbox),
    )
    assert result.image_base64 is None
    assert result.error == "chart_failed"


@pytest.mark.asyncio
async def test_execute_chart_in_sandbox_raises_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.tools.chart_generator.settings.E2B_API_KEY", None)
    with pytest.raises(ValueError, match="E2B_API_KEY is not configured"):
        await execute_chart_in_sandbox(code="plt.show()", rows=[])

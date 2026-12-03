import json
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import PostgresDsn, SecretStr

from app.core.config import Settings
from app.core.config import Settings
from app.core.database import check_db_health
from app.core.llm import get_llm, get_resilient_llm
from app.core.logging import JsonFormatter

def test_settings_url_conversion_and_secret_masking() -> None:
    cfg = Settings(
        DATABASE_URL=PostgresDsn("postgresql://admin:secret@localhost:5432/olist_db"),
        GROQ_API_KEY=SecretStr("gsk_test_key"),
        E2B_API_KEY=SecretStr("e2b_test_key"),
    )
    assert cfg.async_database_url.startswith("postgresql+asyncpg://")
    assert cfg.sync_database_url.startswith("postgresql://")
    assert "gsk_test_key" not in repr(cfg.GROQ_API_KEY)
    assert cfg.GROQ_MODEL == "openai/gpt-oss-20b"

def test_json_formatter_outputs_valid_json() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="test.logger",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "test.logger"
    assert parsed["message"] == "hello world"
    assert "timestamp" in parsed

@pytest.mark.asyncio
async def test_check_db_health_success() -> None:
    mock_conn = AsyncMock()
    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_conn

    mock_engine = MagicMock()
    mock_engine.connect.return_value = mock_ctx

    assert await check_db_health(mock_engine) is True
    mock_conn.execute.assert_awaited_once()

@pytest.mark.asyncio
async def test_check_db_health_failure() -> None:
    mock_engine = MagicMock()
    mock_engine.connect.side_effect = RuntimeError("connection refused")

    assert await check_db_health(mock_engine) is False

def test_get_llm_initializes_chat_groq() -> None:
    llm = get_llm(temperature=0.0, max_tokens=1024)
    assert llm.model_name == "openai/gpt-oss-20b"
    assert llm.temperature == 0.0

    resilient = get_resilient_llm()
    assert resilient is not None
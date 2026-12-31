from typing import Any

from langchain_core.runnables import Runnable
from langchain_groq import ChatGroq

from app.core.config import settings


def get_llm(temperature: float = 0.0, max_tokens: int = 2048) -> ChatGroq:
    return ChatGroq(
        api_key=settings.GROQ_API_KEY,
        model=settings.GROQ_MODEL,
        temperature=temperature,
        max_tokens=max_tokens,
    )


def get_resilient_llm(
    temperature: float = 0.0,
    max_tokens: int = 2048,
    max_retries: int = 3,
) -> Runnable[Any, Any]:
    llm = get_llm(temperature=temperature, max_tokens=max_tokens)
    return llm.with_retry(
        stop_after_attempt=max_retries,
        wait_exponential_jitter=True,
    )

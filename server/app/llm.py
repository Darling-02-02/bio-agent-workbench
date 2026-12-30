"""Compatibility stubs: direct provider access is disabled by workbench policy."""
from typing import AsyncIterator

LOCAL_AGENT_ONLY_MESSAGE = "已关闭自定义 API 直连，请使用本机 Agent CLI 引擎"


class LLMError(RuntimeError):
    pass


async def list_models() -> list[dict]:
    return []


async def stream_chat(messages: list[dict], model: str, temperature: float = 0.7) -> AsyncIterator[dict]:
    raise LLMError(LOCAL_AGENT_ONLY_MESSAGE)
    yield  # Keep the async iterator interface for legacy callers.


async def stream_chat_custom(messages: list[dict], base_url: str, api_key: str, model: str, temperature: float = 0.7) -> AsyncIterator[dict]:
    raise LLMError(LOCAL_AGENT_ONLY_MESSAGE)
    yield

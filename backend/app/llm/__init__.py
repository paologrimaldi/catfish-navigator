from ..config import get_settings
from .base import Analysis, LLMProvider
from .heuristic import HeuristicProvider


def get_provider() -> LLMProvider:
    s = get_settings()
    choice = s.llm_provider
    if choice == "auto":
        choice = "anthropic" if s.anthropic_api_key else "openai" if s.openai_api_key else "none"
    if choice == "anthropic":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(s.anthropic_api_key, s.anthropic_model)
    if choice == "openai":
        from .openai_provider import OpenAIProvider

        return OpenAIProvider(s.openai_api_key, s.openai_model)
    return HeuristicProvider()


__all__ = ["Analysis", "LLMProvider", "get_provider"]

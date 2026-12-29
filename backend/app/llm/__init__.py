from ..collectors.base import CollectedDoc
from ..config import get_settings
from ..subject import Subject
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


async def analyze(llm: LLMProvider, subject: Subject, doc: CollectedDoc) -> Analysis:
    """Analyse a page, falling back to rules (and counting the failure) when the LLM service doesn't answer."""
    result = await llm.analyze_page(subject, doc)
    if result is None:
        llm.failures += 1
        result = await HeuristicProvider().analyze_page(subject, doc)
    return result


__all__ = ["Analysis", "LLMProvider", "analyze", "get_provider"]

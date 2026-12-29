import logging
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from ..collectors.base import CollectedDoc
from ..subject import Subject
from .base import (
    SUMMARY_PROMPT, SYSTEM_PROMPT, Analysis, LLMProvider, PageAnalysis, SummaryDraft, to_analysis, user_message,
)

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str | None, model: str):
        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        self.model = model

    async def _ask(self, system: str, message: str, schema: type[T], what: str) -> T | None:
        try:
            response = await self.client.messages.parse(
                model=self.model,
                max_tokens=16000,
                system=system,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": message}],
                output_format=schema,
            )
        except anthropic.RateLimitError:
            log.warning("Anthropic rate limit while %s", what)
            return None
        except anthropic.APIStatusError as e:
            log.warning("Anthropic API error %s while %s", e.status_code, what)
            return None
        except anthropic.APIConnectionError:
            log.warning("Could not reach Anthropic while %s", what)
            return None
        return None if response.stop_reason == "refusal" else response.parsed_output

    async def analyze_page(self, subject: Subject, doc: CollectedDoc) -> Analysis | None:
        parsed = await self._ask(SYSTEM_PROMPT, user_message(subject, doc), PageAnalysis, f"analysing {doc.url}")
        return to_analysis(parsed) if parsed else None

    async def write_summary(self, findings: str) -> SummaryDraft | None:
        return await self._ask(SUMMARY_PROMPT, findings, SummaryDraft, "writing the summary")

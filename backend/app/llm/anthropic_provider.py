import logging

import anthropic

from ..collectors.base import CollectedDoc
from ..subject import Subject
from .base import SYSTEM_PROMPT, Analysis, LLMProvider, PageAnalysis, to_analysis, user_message

log = logging.getLogger(__name__)


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str | None, model: str):
        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        self.model = model

    async def analyze_page(self, subject: Subject, doc: CollectedDoc) -> Analysis | None:
        try:
            response = await self.client.messages.parse(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                output_config={"effort": "low"},
                messages=[{"role": "user", "content": user_message(subject, doc)}],
                output_format=PageAnalysis,
            )
        except anthropic.RateLimitError:
            log.warning("Anthropic rate limit while analysing %s", doc.url)
            return None
        except anthropic.APIStatusError as e:
            log.warning("Anthropic API error %s while analysing %s", e.status_code, doc.url)
            return None
        except anthropic.APIConnectionError:
            log.warning("Could not reach Anthropic while analysing %s", doc.url)
            return None
        if response.stop_reason == "refusal" or response.parsed_output is None:
            return None
        return to_analysis(response.parsed_output)

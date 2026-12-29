import logging

import openai

from ..collectors.base import CollectedDoc
from ..subject import Subject
from .base import SYSTEM_PROMPT, Analysis, LLMProvider, PageAnalysis, to_analysis, user_message

log = logging.getLogger(__name__)


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, api_key: str | None, model: str):
        self.client = openai.AsyncOpenAI(api_key=api_key)
        self.model = model

    async def analyze_page(self, subject: Subject, doc: CollectedDoc) -> Analysis | None:
        try:
            response = await self.client.responses.parse(
                model=self.model,
                instructions=SYSTEM_PROMPT,
                input=user_message(subject, doc),
                text_format=PageAnalysis,
            )
        except openai.OpenAIError as e:
            log.warning("OpenAI error while analysing %s: %s", doc.url, type(e).__name__)
            return None
        parsed = response.output_parsed
        return to_analysis(parsed) if parsed else None

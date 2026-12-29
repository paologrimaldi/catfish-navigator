import logging
from typing import TypeVar

import openai
from pydantic import BaseModel

from ..collectors.base import CollectedDoc
from ..subject import Subject
from .base import (
    SUMMARY_PROMPT, SYSTEM_PROMPT, Analysis, LLMProvider, PageAnalysis, SummaryDraft, to_analysis, user_message,
)

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class OpenAIProvider(LLMProvider):
    name = "openai"

    def __init__(self, api_key: str | None, model: str):
        self.client = openai.AsyncOpenAI(api_key=api_key)
        self.model = model

    async def _ask(self, instructions: str, message: str, schema: type[T], what: str) -> T | None:
        try:
            response = await self.client.responses.parse(
                model=self.model, instructions=instructions, input=message, text_format=schema)
        except openai.OpenAIError as e:
            log.warning("OpenAI error while %s: %s", what, type(e).__name__)
            return None
        return response.output_parsed

    async def analyze_page(self, subject: Subject, doc: CollectedDoc) -> Analysis | None:
        parsed = await self._ask(SYSTEM_PROMPT, user_message(subject, doc), PageAnalysis, f"analysing {doc.url}")
        return to_analysis(parsed) if parsed else None

    async def write_summary(self, findings: str) -> SummaryDraft | None:
        return await self._ask(SUMMARY_PROMPT, findings, SummaryDraft, "writing the summary")

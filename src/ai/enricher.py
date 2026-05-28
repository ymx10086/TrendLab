"""Content enrichment using AI (second-pass analysis).

For items that pass the score threshold, this module:
1. Searches the web for relevant context (via DuckDuckGo)
2. Feeds search results + item content to AI to generate grounded background knowledge
"""

import asyncio
import json
import sys
import os
from typing import List, Optional
from tenacity import retry, stop_after_attempt, wait_exponential
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, MofNCompleteColumn
from ddgs import DDGS

from .client import AIClient
from .prompts import (
    CONCEPT_EXTRACTION_SYSTEM, CONCEPT_EXTRACTION_USER,
    CONTENT_ENRICHMENT_SYSTEM, CONTENT_ENRICHMENT_USER,
    ENRICHMENT_TRANSLATION_SYSTEM, ENRICHMENT_TRANSLATION_USER,
)
from .utils import parse_json_response
from ..models import ContentItem


LANGUAGE_FIELD_HINTS = {
    "en": {
        "title": "short headline in English, <=15 words",
        "whats_new": "1-2 complete English sentences",
        "why_it_matters": "1-2 complete English sentences",
        "key_details": "1-2 complete English sentences",
        "background": "2-4 complete English sentences, or empty string",
        "community_discussion": "1-3 complete English sentences, or empty string",
    },
    "zh": {
        "title": "用中文写一个简短标题，不超过15个词",
        "whats_new": "用中文写1-2句完整句子",
        "why_it_matters": "用中文写1-2句完整句子",
        "key_details": "用中文写1-2句完整句子",
        "background": "用中文写2-4句完整句子，或空字符串",
        "community_discussion": "用中文写1-3句完整句子，或空字符串",
    },
}

LANGUAGE_RULES = {
    "en": "- Every *_en field must be written in English.",
    "zh": (
        "- Every *_zh field MUST be written in Simplified Chinese. "
        "Only keep technical abbreviations, acronyms, and widely-used proper nouns "
        '(for example "GPT-4", "CUDA", "Rust") in English.'
    ),
}

ENRICHMENT_FIELDS = (
    "title",
    "whats_new",
    "why_it_matters",
    "key_details",
    "background",
    "community_discussion",
)


class ContentEnricher:
    """Enriches high-scoring content items with background knowledge."""

    def __init__(self, ai_client: AIClient):
        self.client = ai_client

    def _get_concurrency(self) -> int:
        """Return the configured enrichment concurrency, clamped to 1 or above."""
        config = getattr(self.client, "config", None)
        concurrency = getattr(config, "enrichment_concurrency", 1)
        return max(concurrency, 1)

    def _get_languages(self) -> list[str]:
        """Return configured summary languages supported by enrichment."""
        config = getattr(self.client, "config", None)
        languages = getattr(config, "languages", None) or ["en"]
        selected = [lang for lang in languages if lang in LANGUAGE_FIELD_HINTS]
        return selected or ["en"]

    def _get_concept_max_tokens(self) -> int:
        config = getattr(self.client, "config", None)
        return max(int(getattr(config, "concept_extraction_max_tokens", 512)), 128)

    def _get_enrichment_max_tokens(self) -> int:
        config = getattr(self.client, "config", None)
        return max(int(getattr(config, "enrichment_max_tokens", 4096)), 512)

    def _get_translation_max_tokens(self) -> int:
        config = getattr(self.client, "config", None)
        return max(int(getattr(config, "translation_max_tokens", 4096)), 512)

    def _get_item_timeout_sec(self) -> float:
        config = getattr(self.client, "config", None)
        return max(float(getattr(config, "enrichment_item_timeout_sec", 75.0)), 5.0)

    def _get_web_search_timeout_sec(self) -> float:
        config = getattr(self.client, "config", None)
        return max(float(getattr(config, "web_search_timeout_sec", 10.0)), 1.0)

    def _build_enrichment_contract(self) -> tuple[str, str]:
        """Build the English enrichment instructions and JSON schema example."""
        lang = "en"
        rules = LANGUAGE_RULES[lang]
        lines = ["{"]
        hints = LANGUAGE_FIELD_HINTS[lang]
        for field in ENRICHMENT_FIELDS:
            lines.append(f'  "{field}_{lang}": "<{hints[field]}>",')
        lines.append('  "sources": ["<url from search results>", "..."]')
        lines.append("}")
        return rules, "\n".join(lines)

    async def enrich_batch(self, items: List[ContentItem]) -> None:
        """Enrich items in-place with background knowledge.

        Args:
            items: Content items to enrich (modified in-place)
        """
        concurrency = self._get_concurrency()
        semaphore = asyncio.Semaphore(concurrency)

        async def _process(item: ContentItem, progress_task) -> None:
            async with semaphore:
                try:
                    await asyncio.wait_for(
                        self._enrich_item(item),
                        timeout=self._get_item_timeout_sec(),
                    )
                except asyncio.TimeoutError:
                    print(f"Warning: enrichment timed out for {item.id}, skipping enrichment")
                except Exception as e:
                    print(f"Error enriching item {item.id}: {e}")
            progress.advance(progress_task)

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            transient=True,
        ) as progress:
            task = progress.add_task("Enriching", total=len(items))
            coros = [
                _process(item, task) for item in items
            ]
            await asyncio.gather(*coros)

    async def _web_search(self, query: str, max_results: int = 3) -> list:
        """Search the web for context via DuckDuckGo.

        Returns:
            List of dicts with keys: title, url, body
        """
        try:
            # Suppress primp "Impersonate ... does not exist" stderr warning
            stderr = sys.stderr
            sys.stderr = open(os.devnull, "w")
            try:
                ddgs = DDGS()
                results = await asyncio.wait_for(
                    asyncio.to_thread(ddgs.text, query, max_results=max_results),
                    timeout=self._get_web_search_timeout_sec(),
                )
            finally:
                sys.stderr.close()
                sys.stderr = stderr
        except Exception:
            return []

        return [
            {"title": r.get("title", ""), "url": r.get("href", ""), "body": r.get("body", "")}
            for r in (results or [])
        ]

    @staticmethod
    def _parse_json_response(response: str) -> Optional[dict]:
        """Try multiple strategies to extract a JSON object from an AI response.

        Returns the parsed dict, or None if all strategies fail.
        """
        return parse_json_response(response)

    async def _extract_concepts(self, item: ContentItem, content_text: str) -> List[str]:
        """Ask AI to identify concepts that need explanation.

        Args:
            item: Content item
            content_text: Extracted content text

        Returns:
            List of search queries for concepts that need explanation
        """
        user_prompt = CONCEPT_EXTRACTION_USER.format(
            title=item.title,
            summary=item.ai_summary or item.title,
            tags=", ".join(item.ai_tags) if item.ai_tags else "",
            content=content_text[:1000],
        )

        try:
            response = await self.client.complete(
                system=CONCEPT_EXTRACTION_SYSTEM,
                user=user_prompt,
                max_tokens=self._get_concept_max_tokens(),
            )
            result = self._parse_json_response(response)
            if result is None:
                return []
            queries = result.get("queries", [])
            return queries[:3]
        except Exception:
            return []

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(min=2, max=10)
    )
    async def _enrich_item(self, item: ContentItem) -> None:
        """Enrich a single item with background knowledge.

        Steps:
        1. Ask AI which concepts in the news need explanation
        2. Search the web for those concepts
        3. Ask AI to generate background based on search results

        Args:
            item: Content item to enrich (modified in-place via metadata)
        """
        # Extract content text and comments separately
        content_text = ""
        comments_text = ""
        if item.content:
            if "--- Top Comments ---" in item.content:
                main, comments_part = item.content.split("--- Top Comments ---", 1)
                content_text = main.strip()[:4000]
                comments_text = comments_part.strip()[:2000]
            else:
                content_text = item.content[:4000]

        # Step 1: AI identifies concepts to explain
        queries = await self._extract_concepts(item, content_text)

        # Step 2: Search web for each concept
        all_results = []
        web_sections = []
        for query in queries:
            results = await self._web_search(query)
            all_results.extend(results)
            if results:
                lines = [f"- [{r['title']}]({r['url']}): {r['body']}" for r in results]
                web_sections.append(f"**{query}:**\n" + "\n".join(lines))
        web_context = "\n\n".join(web_sections) if web_sections else ""

        # Index of available URLs for citation validation
        available_urls = {r["url"]: r["title"] for r in all_results if r.get("url")}

        # Step 3: AI generates background grounded in search results
        language_rules, output_schema = self._build_enrichment_contract()
        user_prompt = CONTENT_ENRICHMENT_USER.format(
            title=item.title,
            url=str(item.url),
            summary=item.ai_summary or item.title,
            score=item.ai_score or 0,
            reason=item.ai_reason or "",
            tags=", ".join(item.ai_tags) if item.ai_tags else "",
            content=content_text,
            comments_section=f"\n**Community Comments:**\n{comments_text}" if comments_text else "",
            web_context=web_context or "No web search results available.",
            language_rules=language_rules,
            output_schema=output_schema,
        )

        response = await self.client.complete(
            system=CONTENT_ENRICHMENT_SYSTEM,
            user=user_prompt,
            max_tokens=self._get_enrichment_max_tokens(),
        )

        # Parse JSON response with robust fallback
        result = self._parse_json_response(response)
        if result is None:
            # Gracefully degrade: skip enrichment instead of raising
            # (raising would trigger retries that won't help with a parse error)
            print(f"Warning: could not parse enrichment response for {item.id}, skipping enrichment")
            return

        # Combine structured sub-fields into per-language detailed_summary
        for lang in ("en", "zh"):
            if result.get(f"title_{lang}"):
                val = result[f"title_{lang}"]
                item.metadata[f"title_{lang}"] = val.get("text") or str(val) if isinstance(val, dict) else str(val)

            parts = []
            for field in ("whats_new", "why_it_matters", "key_details"):
                text = result.get(f"{field}_{lang}", "").strip()
                if text:
                    parts.append(text)
            if parts:
                item.metadata[f"detailed_summary_{lang}"] = " ".join(parts)

            if result.get(f"background_{lang}"):
                val = result[f"background_{lang}"]
                item.metadata[f"background_{lang}"] = val.get("text") or str(val) if isinstance(val, dict) else str(val)

            if result.get(f"community_discussion_{lang}"):
                val = result[f"community_discussion_{lang}"]
                item.metadata[f"community_discussion_{lang}"] = val.get("text") or str(val) if isinstance(val, dict) else str(val)

        # Store citation sources — only URLs that actually came from our search results
        if result.get("sources") and available_urls:
            valid = [
                {"url": u, "title": available_urls[u]}
                for u in result["sources"]
                if u in available_urls
            ]
            if valid:
                item.metadata["sources"] = valid

        if "zh" in self._get_languages():
            await self._translate_enrichment_to_zh(item)

        # Backward-compatible fallback fields (English as default)
        item.metadata["detailed_summary"] = item.metadata.get("detailed_summary_en", "")
        item.metadata["background"] = item.metadata.get("background_en", "")
        item.metadata["community_discussion"] = item.metadata.get("community_discussion_en", "")

    async def _translate_enrichment_to_zh(self, item: ContentItem) -> None:
        """Translate English enrichment fields into Simplified Chinese."""
        payload = {
            "title_en": item.metadata.get("title_en") or item.title,
            "detailed_summary_en": item.metadata.get("detailed_summary_en") or item.ai_summary or "",
            "background_en": item.metadata.get("background_en") or "",
            "community_discussion_en": item.metadata.get("community_discussion_en") or "",
        }
        response = await self.client.complete(
            system=ENRICHMENT_TRANSLATION_SYSTEM,
            user=ENRICHMENT_TRANSLATION_USER.format(
                english_json=json.dumps(payload, ensure_ascii=False, indent=2)
            ),
            max_tokens=self._get_translation_max_tokens(),
        )
        result = self._parse_json_response(response)
        if result is None:
            print(f"Warning: could not parse enrichment translation response for {item.id}, using English fallback")
            return

        for key in (
            "title_zh",
            "detailed_summary_zh",
            "background_zh",
            "community_discussion_zh",
        ):
            value = result.get(key)
            if isinstance(value, str):
                item.metadata[key] = value

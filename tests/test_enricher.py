import asyncio
from types import SimpleNamespace

from src.ai.enricher import ContentEnricher
from src.models import ContentItem, SourceType


def _make_item() -> ContentItem:
    item = ContentItem(
        id="rss:test",
        source_type=SourceType.RSS,
        title="Test",
        url="https://example.com",
        published_at="2026-05-27T00:00:00Z",
    )
    item.ai_summary = "English summary."
    item.metadata["title_en"] = "English title"
    item.metadata["detailed_summary_en"] = "Detailed English summary."
    item.metadata["background_en"] = "English background."
    item.metadata["community_discussion_en"] = "English discussion."
    return item


def test_build_enrichment_contract_uses_english_schema():
    client = SimpleNamespace(config=SimpleNamespace(languages=["en"]))
    enricher = ContentEnricher(client)

    rules, schema = enricher._build_enrichment_contract()

    assert "*_en" in rules
    assert '"title_en"' in schema
    assert '"background_en"' in schema
    assert '"title_zh"' not in schema
    assert "*_zh" not in rules


def test_extract_concepts_uses_dedicated_token_limit():
    calls = []

    class FakeClient:
        config = SimpleNamespace(
            languages=["en"],
            concept_extraction_max_tokens=123,
        )

        async def complete(self, **kwargs):
            calls.append(kwargs)
            return '{"queries": []}'

    item = _make_item()
    enricher = ContentEnricher(FakeClient())

    asyncio.run(enricher._extract_concepts(item, "content"))

    assert calls[0]["max_tokens"] == 128


def test_extract_concepts_uses_configured_token_limit_above_floor():
    calls = []

    class FakeClient:
        config = SimpleNamespace(
            languages=["en"],
            concept_extraction_max_tokens=700,
        )

        async def complete(self, **kwargs):
            calls.append(kwargs)
            return '{"queries": []}'

    item = _make_item()
    enricher = ContentEnricher(FakeClient())

    asyncio.run(enricher._extract_concepts(item, "content"))

    assert calls[0]["max_tokens"] == 700


def test_translate_enrichment_to_zh_populates_zh_metadata():
    calls = []

    class FakeClient:
        config = SimpleNamespace(
            languages=["en", "zh"],
            enrichment_max_tokens=2048,
            translation_max_tokens=1536,
        )

        async def complete(self, **kwargs):
            calls.append(kwargs)
            return (
                '{"title_zh":"中文标题",'
                '"detailed_summary_zh":"中文摘要。",'
                '"background_zh":"中文背景。",'
                '"community_discussion_zh":"中文讨论。"}'
            )

    item = _make_item()
    enricher = ContentEnricher(FakeClient())

    asyncio.run(enricher._translate_enrichment_to_zh(item))

    assert calls[0]["max_tokens"] == 1536
    assert item.metadata["title_zh"] == "中文标题"
    assert item.metadata["detailed_summary_zh"] == "中文摘要。"
    assert item.metadata["background_zh"] == "中文背景。"
    assert item.metadata["community_discussion_zh"] == "中文讨论。"


def test_enrichment_timeouts_have_floors():
    client = SimpleNamespace(
        config=SimpleNamespace(
            enrichment_item_timeout_sec=1,
            web_search_timeout_sec=0,
        )
    )
    enricher = ContentEnricher(client)

    assert enricher._get_item_timeout_sec() == 5.0
    assert enricher._get_web_search_timeout_sec() == 1.0


def test_enrichment_timeouts_use_configured_values():
    client = SimpleNamespace(
        config=SimpleNamespace(
            enrichment_item_timeout_sec=80,
            web_search_timeout_sec=12,
        )
    )
    enricher = ContentEnricher(client)

    assert enricher._get_item_timeout_sec() == 80
    assert enricher._get_web_search_timeout_sec() == 12

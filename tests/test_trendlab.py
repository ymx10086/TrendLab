from datetime import datetime, timezone

from src.ai.trendlab import fallback_trendlab_item
from src.models import ContentItem, SourceType
from src.trendlab import render_markdown
from src.ai.trendlab import TrendLabReport


def _make_content_item() -> ContentItem:
    item = ContentItem(
        id="rss:test",
        source_type=SourceType.RSS,
        title="New AI Benchmark",
        url="https://example.com/benchmark",
        content="A benchmark with code and demo.",
        author="tester",
        published_at=datetime(2026, 5, 27, tzinfo=timezone.utc),
    )
    item.ai_score = 8.0
    item.ai_summary = "A new AI benchmark was released with code."
    item.ai_reason = "Strong technical relevance."
    item.ai_tags = ["AI", "benchmark", "research"]
    return item


def test_fallback_trendlab_item_has_required_shape():
    result = fallback_trendlab_item(_make_content_item(), "parse failed")

    assert result.title == "New AI Benchmark"
    assert result.url == "https://example.com/benchmark"
    assert 0 <= result.trendlab_score.overall_score <= 10
    assert result.trendlab_score.decision in {
        "deep_dive",
        "quick_note",
        "watchlist",
        "possible_hype",
        "ignore",
    }
    assert result.experiment_plan.metrics
    assert result.creator_topics.wechat_title


def test_render_markdown_contains_required_sections():
    item = fallback_trendlab_item(_make_content_item())
    item.trendlab_score.decision = "deep_dive"
    report = TrendLabReport(
        date="2026-05-27",
        generated_at="2026-05-27T00:00:00+00:00",
        total_topics=1,
        source_total=3,
        threshold=4.0,
        items=[item],
    )

    markdown = render_markdown(report)

    assert "# TrendLab - 2026-05-27" in markdown
    assert "TrendLab scores are annotations" in markdown
    assert "## 全部 Horizon 入选热点（保留原每日速递）" in markdown
    assert "## 今日最值得写的 AI 科技选题" in markdown
    assert "## 今日可以快速跟进的热点" in markdown
    assert "## 今日值得观察的方向" in markdown
    assert "## 可能是 Hype 的内容" in markdown
    assert "## 今日实验候选" in markdown
    assert "## 今日创作标题池" in markdown
    assert "[New AI Benchmark](https://example.com/benchmark)" in markdown

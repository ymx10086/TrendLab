"""TrendLab CLI mode built on top of the Horizon pipeline."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from dotenv import load_dotenv
from rich.console import Console

from .ai.client import create_ai_client
from .ai.trendlab import TrendLabAnalyzer, TrendLabItem, TrendLabReport
from .models import ContentItem
from .orchestrator import HorizonOrchestrator
from .storage.manager import ConfigError, StorageManager


console = Console()


def _source_label(item: ContentItem) -> str:
    meta = item.metadata
    if meta.get("subreddit"):
        return f"{item.source_type.value}/r/{meta['subreddit']}"
    if meta.get("feed_name"):
        return f"{item.source_type.value}/{meta['feed_name']}"
    if meta.get("channel"):
        return f"{item.source_type.value}/@{meta['channel']}"
    if meta.get("repo"):
        return f"{item.source_type.value}/{meta['repo']}"
    return item.source_type.value


def _limit_items(items: list[ContentItem], max_topics: int | None) -> list[ContentItem]:
    if max_topics is None or max_topics <= 0:
        return items
    return items[:max_topics]


def _decision_items(items: Iterable[TrendLabItem], decision: str) -> list[TrendLabItem]:
    return [
        item
        for item in sorted(items, key=lambda x: x.trendlab_score.overall_score, reverse=True)
        if item.trendlab_score.decision == decision
    ]


def _experiment_candidates(items: Iterable[TrendLabItem]) -> list[TrendLabItem]:
    return [
        item
        for item in sorted(items, key=lambda x: x.trendlab_score.reproducibility_score, reverse=True)
        if item.trendlab_score.reproducibility_score >= 5
        and item.experiment_plan.difficulty in {"low", "medium"}
    ]


def render_markdown(report: TrendLabReport) -> str:
    """Render a TrendLab report as Markdown."""
    items = sorted(report.items, key=lambda x: x.trendlab_score.overall_score, reverse=True)
    counts = Counter(item.trendlab_score.decision for item in items)
    lines: list[str] = [
        f"# TrendLab - {report.date}",
        "",
        "> AI Tech Topic Radar for creators, researchers, and engineers. TrendLab scores are annotations on Horizon-selected items, not a second filter.",
        "",
        f"- Total topics: {report.total_topics}",
        f"- Source items: {report.source_total}",
        f"- Horizon threshold: {report.threshold}",
        f"- Horizon-selected topics retained: {len(items)}",
        f"- Deep Dive labels: {counts.get('deep_dive', 0)}",
        f"- Quick Note labels: {counts.get('quick_note', 0)}",
        f"- Watchlist labels: {counts.get('watchlist', 0)}",
        f"- Possible Hype labels: {counts.get('possible_hype', 0)}",
        "",
        "TrendLab labels below are lenses for reading and creation planning. They do not remove anything from the original daily briefing.",
        "",
        "---",
        "",
    ]

    lines.extend(["## 全部 Horizon 入选热点（保留原每日速递）", ""])
    if not items:
        lines.extend(["No data", ""])
    else:
        for item in items:
            score = item.trendlab_score
            lines.extend(
                [
                    f"### [{item.title}]({item.url})",
                    "",
                    f"- TrendLab label: `{score.decision}`",
                    f"- Overall: **{score.overall_score}/10**",
                    f"- Creator value: {score.creator_value_score}/10",
                    f"- Evidence: {score.evidence_score}/10",
                    f"- Reproducibility: {score.reproducibility_score}/10",
                    f"- Hype risk: {score.hype_risk_score}/10",
                    f"- Source: `{item.source}`",
                    "",
                    item.summary or "No data",
                    "",
                    f"**Why this label:** {score.reasoning or 'No data'}",
                    "",
                ]
            )
    lines.extend(["---", ""])

    sections = [
        ("今日最值得写的 AI 科技选题", _decision_items(items, "deep_dive")),
        ("今日可以快速跟进的热点", _decision_items(items, "quick_note")),
        ("今日值得观察的方向", _decision_items(items, "watchlist")),
        ("可能是 Hype 的内容", _decision_items(items, "possible_hype")),
        ("今日实验候选", _experiment_candidates(items)),
    ]

    for heading, section_items in sections:
        lines.extend([f"## {heading}", ""])
        if not section_items:
            lines.extend(["No data", ""])
            continue
        for item in section_items:
            score = item.trendlab_score
            lines.extend(
                [
                    f"### [{item.title}]({item.url})",
                    "",
                    f"- Decision: `{score.decision}`",
                    f"- Overall: **{score.overall_score}/10**",
                    f"- Creator value: {score.creator_value_score}/10",
                    f"- Reproducibility: {score.reproducibility_score}/10",
                    f"- Hype risk: {score.hype_risk_score}/10",
                    f"- Source: `{item.source}`",
                    "",
                    item.summary or "No data",
                    "",
                    f"**Content angle:** {item.content_angle or 'No data'}",
                    "",
                    f"**Research angle:** {item.research_angle or 'No data'}",
                    "",
                    f"**Reasoning:** {score.reasoning or 'No data'}",
                    "",
                ]
            )
            if heading == "今日实验候选":
                plan = item.experiment_plan
                lines.extend(
                    [
                        f"**Experiment goal:** {plan.goal or 'No data'}",
                        "",
                        f"**Baseline:** {plan.baseline or 'No data'}",
                        "",
                        "**Variants:**",
                        *[f"- {variant}" for variant in (plan.variants or ["No data"])],
                        "",
                        "**Metrics:**",
                        *[f"- {metric}" for metric in (plan.metrics or ["No data"])],
                        "",
                    ]
                )
        lines.append("---")
        lines.append("")

    lines.extend(["## 今日创作标题池", ""])
    if not items:
        lines.extend(["No data", ""])
    else:
        for item in items:
            topics = item.creator_topics
            lines.extend(
                [
                    f"### {item.title}",
                    "",
                    f"- 微信: {topics.wechat_title or 'No data'}",
                    f"- 小红书: {topics.xiaohongshu_title or 'No data'}",
                    f"- B站: {topics.bilibili_title or 'No data'}",
                    f"- Hook: {topics.one_sentence_hook or 'No data'}",
                    "",
                ]
            )

    return "\n".join(lines).rstrip() + "\n"


def save_outputs(report: TrendLabReport, markdown: str, root: Path) -> tuple[Path, Path, Path]:
    """Save TrendLab JSON/Markdown and copy JSON to docs assets for the frontend."""
    out_dir = root / "outputs" / "trendlab"
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / f"{report.date}.json"
    md_path = out_dir / f"{report.date}.md"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    md_path.write_text(markdown, encoding="utf-8")

    docs_data_dir = root / "docs" / "assets" / "data" / "trendlab"
    docs_data_dir.mkdir(parents=True, exist_ok=True)
    docs_json_path = docs_data_dir / "latest.json"
    shutil.copy2(json_path, docs_json_path)
    return md_path, json_path, docs_json_path


async def run_trendlab(hours: int | None, max_topics: int | None) -> TrendLabReport:
    """Run Horizon fetch/score/filter, then append TrendLab analysis."""
    load_dotenv()
    storage = StorageManager(data_dir="data")
    config = storage.load_config()
    orchestrator = HorizonOrchestrator(config, storage)

    since = orchestrator._determine_time_window(hours)
    console.print(f"[bold cyan]🧪 TrendLab - AI Tech Topic Radar[/bold cyan]")
    console.print(f"📅 Fetching content since: {since.strftime('%Y-%m-%d %H:%M:%S')}\n")

    all_items = await orchestrator.fetch_all_sources(since)
    merged_items = orchestrator.merge_cross_source_duplicates(all_items)
    analyzed_items = await orchestrator._analyze_content(merged_items)

    threshold = config.filtering.ai_score_threshold
    important_items = [
        item for item in analyzed_items
        if item.ai_score is not None and item.ai_score >= threshold
    ]
    important_items.sort(key=lambda x: x.ai_score or 0, reverse=True)
    important_items = _limit_items(important_items, max_topics)

    console.print(
        f"⭐️ {len(important_items)} items scored ≥ {threshold}; running TrendLab analysis\n"
    )
    for source, count in sorted(Counter(_source_label(item) for item in important_items).items()):
        console.print(f"      • {source}: {count}")
    console.print("")

    ai_client = create_ai_client(config.ai)
    analyzer = TrendLabAnalyzer(
        ai_client,
        concurrency=max(config.ai.analysis_concurrency, 1),
        timeout_sec=config.ai.timeout_sec,
    )
    trendlab_items = await analyzer.analyze_batch(important_items)
    trendlab_items.sort(key=lambda x: x.trendlab_score.overall_score, reverse=True)

    now = datetime.now(timezone.utc)
    return TrendLabReport(
        date=now.strftime("%Y-%m-%d"),
        generated_at=now.isoformat(),
        total_topics=len(trendlab_items),
        source_total=len(all_items),
        threshold=threshold,
        items=trendlab_items,
    )


def main() -> None:
    """TrendLab command-line entry point."""
    parser = argparse.ArgumentParser(description="TrendLab - AI Tech Topic Radar")
    parser.add_argument("--hours", type=int, help="Fetch from the last N hours")
    parser.add_argument("--max-topics", type=int, default=None, help="Analyze only the top N Horizon-scored items")
    args = parser.parse_args()

    try:
        report = asyncio.run(run_trendlab(hours=args.hours, max_topics=args.max_topics))
        markdown = render_markdown(report)
        md_path, json_path, docs_json_path = save_outputs(report, markdown, Path.cwd())
    except FileNotFoundError:
        console.print("[bold red]❌ Configuration file not found. Create data/config.json first.[/bold red]")
        sys.exit(1)
    except ConfigError as exc:
        console.print(f"[bold red]❌ Error loading configuration: {exc}[/bold red]")
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted[/yellow]")
        sys.exit(130)
    except Exception as exc:
        console.print(f"[bold red]❌ TrendLab failed: {exc}[/bold red]")
        raise

    console.print("[bold green]✅ TrendLab completed[/bold green]")
    console.print(f"📝 Markdown: {md_path}")
    console.print(f"🧾 JSON: {json_path}")
    console.print(f"🌐 Frontend data: {docs_json_path}")


if __name__ == "__main__":
    main()

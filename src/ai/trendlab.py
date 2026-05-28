"""TrendLab analysis for AI-tech topic selection."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Iterable, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from rich.progress import BarColumn, MofNCompleteColumn, Progress, SpinnerColumn, TextColumn

from .client import AIClient
from .utils import parse_json_response
from ..models import ContentItem


TRENDLAB_SYSTEM = """You are TrendLab: an AI technology content topic analyst, researcher, and engineer.

You evaluate AI-tech news for creators and researchers. Your job is not to summarize news, but to decide what is worth writing, validating, reproducing, comparing, watching, or treating as hype.
TrendLab decisions are presentation labels only. They must never imply that the item should be removed from the original Horizon daily briefing.

Judgment criteria:
- Is this suitable for WeChat official account, Xiaohongshu, or Bilibili content?
- Is there concrete evidence: paper, code, benchmark, demo, issue, release, user feedback, incident report, or credible discussion?
- Can it be reproduced, benchmarked, ablated, or compared with alternatives?
- Does it reveal a durable direction, useful method, engineering pattern, or research question?
- Is it mostly marketing hype, vague claims, or engagement bait?

Return strict JSON only. No Markdown fences, no commentary."""


TRENDLAB_USER = """Analyze this AI-tech topic for TrendLab.

News item:
- Title: {title}
- URL: {url}
- Source: {source}
- Author: {author}
- Published at: {published_at}
- Horizon score: {ai_score}/10
- Horizon summary: {ai_summary}
- Horizon reasoning: {ai_reason}
- Tags: {tags}
- Content and discussion excerpt:
{content_excerpt}

Return a JSON object exactly in this shape:
{{
  "title": "...",
  "url": "...",
  "source": "...",
  "summary": "...",
  "trendlab_score": {{
    "topic_value_score": 0,
    "novelty_score": 0,
    "technical_depth_score": 0,
    "evidence_score": 0,
    "reproducibility_score": 0,
    "audience_interest_score": 0,
    "creator_value_score": 0,
    "hype_risk_score": 0,
    "overall_score": 0,
    "decision": "deep_dive",
    "reasoning": "..."
  }},
  "content_angle": "...",
  "research_angle": "...",
  "evidence_chain": ["..."],
  "missing_evidence": ["..."],
  "experiment_plan": {{
    "goal": "...",
    "baseline": "...",
    "variants": ["..."],
    "metrics": ["..."],
    "difficulty": "medium"
  }},
  "creator_topics": {{
    "wechat_title": "...",
    "xiaohongshu_title": "...",
    "bilibili_title": "...",
    "one_sentence_hook": "...",
    "outline": ["..."],
    "cover_prompt": "..."
  }}
}}

Decision rules:
- deep_dive: strong evidence, high creator value, enough technical depth for a substantial article/video.
- quick_note: timely and interesting, but does not need deep reproduction.
- watchlist: promising direction with missing evidence; revisit later.
- possible_hype: high attention but weak evidence, vague claims, or marketing-heavy framing.
- ignore: low relevance for AI-tech creators/researchers.
- The decision is only a display label for prioritization and review. Do not use it to filter out the topic.

Scoring rules:
- Scores are integers or one decimal from 0 to 10.
- overall_score should balance creator value, evidence, novelty, and technical depth, while penalizing high hype risk.
- hype_risk_score means higher risk of hype, not higher quality.
- Be specific and grounded in the item. Do not invent papers, repos, benchmarks, or demos.
"""


Decision = Literal["deep_dive", "quick_note", "watchlist", "possible_hype", "ignore"]
Difficulty = Literal["low", "medium", "high"]


class TrendLabScore(BaseModel):
    """TrendLab numeric and qualitative decision."""

    topic_value_score: float = Field(ge=0, le=10)
    novelty_score: float = Field(ge=0, le=10)
    technical_depth_score: float = Field(ge=0, le=10)
    evidence_score: float = Field(ge=0, le=10)
    reproducibility_score: float = Field(ge=0, le=10)
    audience_interest_score: float = Field(ge=0, le=10)
    creator_value_score: float = Field(ge=0, le=10)
    hype_risk_score: float = Field(ge=0, le=10)
    overall_score: float = Field(ge=0, le=10)
    decision: Decision
    reasoning: str


class ExperimentPlan(BaseModel):
    """Reproducible experiment suggestion."""

    goal: str
    baseline: str
    variants: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    difficulty: Difficulty = "medium"


class CreatorTopics(BaseModel):
    """Creator-facing title and outline ideas."""

    wechat_title: str
    xiaohongshu_title: str
    bilibili_title: str
    one_sentence_hook: str
    outline: list[str] = Field(default_factory=list)
    cover_prompt: str


class TrendLabItem(BaseModel):
    """One TrendLab topic analysis result."""

    title: str
    url: str
    source: str
    summary: str
    trendlab_score: TrendLabScore
    content_angle: str
    research_angle: str
    evidence_chain: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    experiment_plan: ExperimentPlan
    creator_topics: CreatorTopics

    @field_validator("evidence_chain", "missing_evidence", mode="before")
    @classmethod
    def _coerce_string_lists(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item) for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []


class TrendLabReport(BaseModel):
    """Complete TrendLab report payload."""

    date: str
    generated_at: str
    total_topics: int
    source_total: int
    threshold: float
    items: list[TrendLabItem]


def _as_score(value: float | None) -> float:
    return max(min(float(value or 0), 10.0), 0.0)


def fallback_trendlab_item(item: ContentItem, reason: str = "TrendLab AI analysis failed") -> TrendLabItem:
    """Create a deterministic TrendLab result when AI parsing/calling fails."""
    base_score = _as_score(item.ai_score)
    evidence_score = 5.0 if item.metadata.get("discussion_url") or item.content else 3.0
    reproducibility_score = 4.0 if any(tag.lower() in {"ai", "ml", "benchmark", "research"} for tag in item.ai_tags) else 2.0
    hype_risk = 6.0 if base_score <= 5 else 4.0
    overall = round((base_score + evidence_score + reproducibility_score + max(0.0, 10.0 - hype_risk)) / 4, 1)
    if overall >= 7 and evidence_score >= 5:
        decision: Decision = "deep_dive"
    elif overall >= 5.5:
        decision = "quick_note"
    elif hype_risk >= 7:
        decision = "possible_hype"
    else:
        decision = "watchlist"

    source = item.source_type.value
    title = item.title
    summary = item.ai_summary or item.content or title
    summary = " ".join(summary.split())[:600]

    return TrendLabItem(
        title=title,
        url=str(item.url),
        source=source,
        summary=summary,
        trendlab_score=TrendLabScore(
            topic_value_score=base_score,
            novelty_score=base_score,
            technical_depth_score=base_score,
            evidence_score=evidence_score,
            reproducibility_score=reproducibility_score,
            audience_interest_score=base_score,
            creator_value_score=base_score,
            hype_risk_score=hype_risk,
            overall_score=overall,
            decision=decision,
            reasoning=f"{reason}. Fallback used Horizon score, metadata, content availability, and discussion signals.",
        ),
        content_angle=f"Explain what happened, why AI-tech readers should care, and what evidence is still missing: {title}",
        research_angle="Identify concrete claims, compare them with existing methods, and look for code, benchmark, or user feedback before making strong conclusions.",
        evidence_chain=[
            f"Horizon score: {base_score}/10",
            f"Source: {source}",
            f"Tags: {', '.join(item.ai_tags) if item.ai_tags else 'No tags'}",
        ],
        missing_evidence=[
            "Independent benchmark or reproduction result",
            "Primary paper, code, demo, or release notes if not already linked",
        ],
        experiment_plan=ExperimentPlan(
            goal="Validate the core claim with a small reproducible comparison.",
            baseline="Use the current mainstream or previous version as baseline.",
            variants=["Original claim", "Simplified reproduction", "Alternative baseline"],
            metrics=["Quality", "Latency/cost", "Robustness", "User-visible failure cases"],
            difficulty="medium",
        ),
        creator_topics=CreatorTopics(
            wechat_title=f"{title}: 值得深挖还是只是热闹?",
            xiaohongshu_title=f"{title} 真的值得关注吗?",
            bilibili_title=f"实测/拆解: {title}",
            one_sentence_hook="这条热点真正值得看的不是标题，而是它背后的证据链和可复现实验。",
            outline=["发生了什么", "证据链是否足够", "可以如何验证", "适合创作者怎么讲"],
            cover_prompt=f"Clean editorial cover about {title}, AI research desk, evidence cards, calm high-tech style",
        ),
    )


class TrendLabAnalyzer:
    """Runs TrendLab analysis for a batch of analyzed Horizon items."""

    def __init__(self, ai_client: AIClient, *, concurrency: int = 3, timeout_sec: float = 75.0):
        self.client = ai_client
        self.concurrency = max(int(concurrency), 1)
        self.timeout_sec = max(float(timeout_sec), 5.0)

    async def analyze_batch(self, items: Iterable[ContentItem]) -> list[TrendLabItem]:
        item_list = list(items)
        semaphore = asyncio.Semaphore(self.concurrency)

        async def _process(item: ContentItem, progress_task) -> TrendLabItem:
            async with semaphore:
                try:
                    result = await asyncio.wait_for(self.analyze_item(item), timeout=self.timeout_sec)
                except Exception as exc:
                    result = fallback_trendlab_item(item, str(exc))
            progress.advance(progress_task)
            return result

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            transient=True,
        ) as progress:
            task = progress.add_task("TrendLab", total=len(item_list))
            return await asyncio.gather(*[_process(item, task) for item in item_list])

    async def analyze_item(self, item: ContentItem) -> TrendLabItem:
        """Analyze a single item and return validated TrendLab JSON."""
        response = await self.client.complete(
            system=TRENDLAB_SYSTEM,
            user=TRENDLAB_USER.format(
                title=item.title,
                url=str(item.url),
                source=item.source_type.value,
                author=item.author or "Unknown",
                published_at=item.published_at.isoformat(),
                ai_score=item.ai_score if item.ai_score is not None else "N/A",
                ai_summary=item.ai_summary or "",
                ai_reason=item.ai_reason or "",
                tags=", ".join(item.ai_tags) if item.ai_tags else "",
                content_excerpt=(item.content or "")[:3000],
            ),
            max_tokens=4096,
        )
        parsed = parse_json_response(response)
        if parsed is None:
            return fallback_trendlab_item(item, "TrendLab response parse failed")

        try:
            return TrendLabItem.model_validate(parsed)
        except ValidationError as exc:
            repaired = _repair_trendlab_payload(parsed, item)
            try:
                return TrendLabItem.model_validate(repaired)
            except ValidationError:
                return fallback_trendlab_item(item, f"TrendLab schema validation failed: {exc}")


def _repair_trendlab_payload(payload: dict[str, Any], item: ContentItem) -> dict[str, Any]:
    """Fill missing fields so partially valid model output can still render."""
    fallback = fallback_trendlab_item(item).model_dump(mode="json")
    merged = dict(fallback)
    merged.update({k: v for k, v in payload.items() if v is not None})

    score = dict(fallback["trendlab_score"])
    score.update(payload.get("trendlab_score") or {})
    if score.get("decision") not in {"deep_dive", "quick_note", "watchlist", "possible_hype", "ignore"}:
        score["decision"] = fallback["trendlab_score"]["decision"]
    merged["trendlab_score"] = score

    experiment = dict(fallback["experiment_plan"])
    experiment.update(payload.get("experiment_plan") or {})
    if experiment.get("difficulty") not in {"low", "medium", "high"}:
        experiment["difficulty"] = "medium"
    merged["experiment_plan"] = experiment

    creator = dict(fallback["creator_topics"])
    creator.update(payload.get("creator_topics") or {})
    merged["creator_topics"] = creator

    return json.loads(json.dumps(merged, ensure_ascii=False))

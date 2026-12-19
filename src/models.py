"""Pydantic data models for candidates, Gemini structured outputs, and verified digests."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RegionCode = Literal["US", "JP", "CN", "EU", "HK"]
CategoryLabel = Literal[
    "Regulatory",
    "Clinical Trial",
    "M&A / BD",
    "Press Release",
    "Pricing & Policy",
    "Corporate",
]


class CandidateArticle(BaseModel):
    """Normalized candidate news article collected from RSS or Google Search grounding."""

    id: int = 0
    title: str
    url: str
    source: str
    region_hint: str
    published_at: str
    snippet: str = ""
    feed_category: str = "media"
    watchlist_hits: list[str] = Field(default_factory=list)
    is_primary_company: bool = False


# ---------------------------------------------------------------------------
# Structured Output Schema returned directly by Gemini Interactions API
# ---------------------------------------------------------------------------


class ExecutiveHighlightDraft(BaseModel):
    article_id: int = Field(
        description="Exact integer ID of the source article from the provided candidate list."
    )
    headline: str = Field(
        description="Crisp, professional English headline (max 18 words)."
    )
    takeaway: str = Field(
        description="1-2 concise executive sentences summarizing the key news and significance."
    )
    region: RegionCode = Field(
        description="Primary region code: US, JP, CN, EU, or HK."
    )
    category: CategoryLabel = Field(
        description="Most relevant topic tag."
    )
    watchlist_tags: list[str] = Field(
        default_factory=list,
        description="Matched watchlist companies or therapeutic areas (e.g., ['Otsuka', 'Nephrology']).",
    )
    is_otsuka_priority: bool = Field(
        default=False,
        description="True if directly related to Otsuka Pharmaceutical, Otsuka Holdings, or Taiho.",
    )
    story_key: str = Field(
        default="",
        description=(
            "Normalized English event key in the form 'Company | Drug/Asset | Event' "
            "(e.g., 'Otsuka | sibeprenlimab | FDA priority review'). Same real-world event = same key."
        ),
    )
    merged_article_ids: list[int] = Field(
        default_factory=list,
        description="IDs of OTHER candidates covering the exact same event (different source/language) that were merged into this item.",
    )
    is_follow_up: bool = Field(
        default=False,
        description="True ONLY if this story was in PREVIOUSLY REPORTED but today brings a material new development.",
    )


class RegionalStoryDraft(BaseModel):
    article_id: int = Field(
        description="Exact integer ID of the source article from the provided candidate list."
    )
    headline: str = Field(
        description="Crisp, professional English headline translated if needed."
    )
    summary: str = Field(
        description="2-3 concise, factual sentences in professional English covering who, what, and key data/impact."
    )
    category: CategoryLabel = Field(
        description="Topic tag for the story."
    )
    watchlist_tags: list[str] = Field(
        default_factory=list,
        description="Matched watchlist companies or therapeutic areas (keep concise, max 3 tags).",
    )
    is_otsuka_priority: bool = Field(
        default=False,
        description="True if directly related to Otsuka Pharmaceutical, Otsuka Holdings, or Taiho.",
    )
    story_key: str = Field(
        default="",
        description=(
            "Normalized English event key in the form 'Company | Drug/Asset | Event' "
            "(e.g., 'Otsuka | sibeprenlimab | FDA priority review'). Same real-world event = same key."
        ),
    )
    merged_article_ids: list[int] = Field(
        default_factory=list,
        description="IDs of OTHER candidates covering the exact same event (different source/language) that were merged into this item.",
    )
    is_follow_up: bool = Field(
        default=False,
        description="True ONLY if this story was in PREVIOUSLY REPORTED but today brings a material new development.",
    )


class RegionalSectionsDraft(BaseModel):
    US: list[RegionalStoryDraft] = Field(
        default_factory=list,
        description="Top 3-5 United States pharma news items from the past 24 hours.",
    )
    JP: list[RegionalStoryDraft] = Field(
        default_factory=list,
        description="Top 3-5 Japan pharma news items from the past 24 hours.",
    )
    CN: list[RegionalStoryDraft] = Field(
        default_factory=list,
        description="Top 3-5 China pharma news items from the past 24 hours.",
    )
    EU: list[RegionalStoryDraft] = Field(
        default_factory=list,
        description="Top 3-5 Europe pharma news items from the past 24 hours.",
    )
    HK: list[RegionalStoryDraft] = Field(
        default_factory=list,
        description="Top 3-5 Hong Kong pharma/regulatory news items (empty list if none in window).",
    )


class DigestLLMResponse(BaseModel):
    """Schema enforced via Gemini structured output."""

    overview_note: str = Field(
        description="1-2 sentence executive pulse summarizing today's global pharma landscape."
    )
    executive_highlights: list[ExecutiveHighlightDraft] = Field(
        default_factory=list,
        description="Top 3-5 most impactful stories globally, prioritizing Otsuka and Watchlist items.",
    )
    regions: RegionalSectionsDraft


# ---------------------------------------------------------------------------
# Post-verified Models (URLs strictly resolved from real CandidateArticle pool)
# ---------------------------------------------------------------------------


class VerifiedHighlight(BaseModel):
    article_id: int
    headline: str
    takeaway: str
    region: str
    category: str
    watchlist_tags: list[str] = Field(default_factory=list)
    is_otsuka_priority: bool = False
    source_name: str
    source_url: str
    published_at: str
    story_key: str = ""
    original_title: str = ""
    merged_urls: list[str] = Field(default_factory=list)
    is_follow_up: bool = False


class VerifiedStory(BaseModel):
    article_id: int
    headline: str
    summary: str
    region: str
    category: str
    watchlist_tags: list[str] = Field(default_factory=list)
    is_otsuka_priority: bool = False
    source_name: str
    source_url: str
    published_at: str
    story_key: str = ""
    original_title: str = ""
    merged_urls: list[str] = Field(default_factory=list)
    is_follow_up: bool = False


class VerifiedDigest(BaseModel):
    digest_date_label: str
    generated_at_label: str
    overview_note: str
    executive_highlights: list[VerifiedHighlight] = Field(default_factory=list)
    regions: dict[str, list[VerifiedStory]] = Field(default_factory=dict)
    model_used: str = ""
    search_grounding_used: bool = False
    total_candidates_reviewed: int = 0

"""Unit tests for Gemini Interactions citation extraction, URL verification, and Free-Tier fallback."""

from types import SimpleNamespace

from src.config import load_config
from src.gemini_service import GeminiDigestService, extract_grounding_citations
from src.models import (
    CandidateArticle,
    DigestLLMResponse,
    ExecutiveHighlightDraft,
    RegionalSectionsDraft,
    RegionalStoryDraft,
)


def _mock_grounding_interaction():
    ann1 = SimpleNamespace(type="url_citation", title="Otsuka Press Release", url="https://www.otsuka.co.jp/en/news/1")
    ann2 = SimpleNamespace(type="url_citation", title="EMA News", url="https://www.ema.europa.eu/en/news/2")
    block = SimpleNamespace(type="text", text="Summary", annotations=[ann1, ann2])
    step = SimpleNamespace(type="model_output", content=[block])
    return SimpleNamespace(steps=[step], output_text="Grounded summary")


def test_extract_grounding_citations():
    citations = extract_grounding_citations(_mock_grounding_interaction())
    assert citations == [
        ("Otsuka Press Release", "https://www.otsuka.co.jp/en/news/1"),
        ("EMA News", "https://www.ema.europa.eu/en/news/2"),
    ]


def test_build_digest_verifies_ids_and_falls_back_when_search_quota_exceeded():
    cfg = load_config("config.yaml")

    llm_payload = DigestLLMResponse(
        overview_note="Otsuka leads Japan pharma developments alongside a major US FDA approval.",
        executive_highlights=[
            ExecutiveHighlightDraft(
                article_id=1,
                headline="Otsuka reports positive Phase 3 kidney readout",
                takeaway="Otsuka achieved its primary endpoint in a pivotal Phase 3 nephrology study.",
                region="JP",
                category="Clinical Trial",
                watchlist_tags=["Otsuka", "Nephrology"],
                is_otsuka_priority=True,
            ),
            # Hallucinated ID should be dropped cleanly during verification
            ExecutiveHighlightDraft(
                article_id=999,
                headline="Fabricated story",
                takeaway="Should never appear in verified digest.",
                region="US",
                category="Corporate",
            ),
        ],
        regions=RegionalSectionsDraft(
            JP=[
                RegionalStoryDraft(
                    article_id=1,
                    headline="Otsuka reports positive Phase 3 kidney readout",
                    summary="Otsuka Pharmaceutical reported statistically significant Phase 3 data in IgA nephropathy. Regulatory submissions are planned.",
                    category="Clinical Trial",
                    watchlist_tags=["Otsuka"],
                    is_otsuka_priority=True,
                )
            ],
            US=[],
            CN=[],
            EU=[],
            HK=[],
        ),
    )

    class FakeInteractions:
        def __init__(self):
            self.search_calls = 0

        def create(self, **kwargs):
            if "tools" in kwargs:
                self.search_calls += 1
                raise RuntimeError("429 You exceeded your current quota")
            return SimpleNamespace(output_text=llm_payload.model_dump_json())

    fake_interactions = FakeInteractions()
    fake_client = SimpleNamespace(interactions=fake_interactions)
    service = GeminiDigestService(cfg, client=fake_client)

    rss_candidates = [
        CandidateArticle(
            title="Otsuka reports positive Phase 3 IgA nephropathy results",
            url="https://www.otsuka.co.jp/en/news/iga",
            source="Otsuka Press Release",
            region_hint="JP",
            published_at="2026-12-06T18:00:00+00:00",
            snippet="Phase 3 trial met primary endpoint.",
            feed_category="press_release",
            watchlist_hits=["Otsuka", "IgA nephropathy"],
            is_primary_company=True,
        )
    ]

    digest = service.build_digest(rss_candidates=rss_candidates)
    assert fake_interactions.search_calls == 1
    assert digest.search_grounding_used is False
    assert len(digest.executive_highlights) == 1
    assert digest.executive_highlights[0].source_url == "https://www.otsuka.co.jp/en/news/iga"
    assert digest.executive_highlights[0].is_otsuka_priority is True
    assert len(digest.regions["JP"]) == 1
    assert digest.regions["HK"] == []

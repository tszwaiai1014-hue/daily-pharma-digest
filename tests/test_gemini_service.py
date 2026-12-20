"""Unit tests for Gemini Interactions citation extraction, URL verification, and Free-Tier fallback."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.config import load_config
from src.gemini_service import GeminiDigestService, extract_grounding_citations
from src.history import HistoryStore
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
    # Same story already in Executive Highlights must not repeat in the regional section
    assert digest.regions["JP"] == []
    assert digest.regions["HK"] == []


def _cand(title, url, region="US", category="media", primary=False):
    return CandidateArticle(
        title=title,
        url=url,
        source="Src",
        region_hint=region,
        published_at="2026-12-19T00:00:00+00:00",
        snippet=title,
        feed_category=category,
        is_primary_company=primary,
    )


def _service_with_payload(payload, captured=None):
    cfg = load_config("config.yaml")

    class FakeInteractions:
        def create(self, **kwargs):
            if captured is not None:
                captured.append(kwargs)
            return SimpleNamespace(output_text=payload.model_dump_json())

    return GeminiDigestService(cfg, client=SimpleNamespace(interactions=FakeInteractions()))


def test_same_story_merge_and_cross_day_dedup(tmp_path):
    now = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
    history = HistoryStore(tmp_path / "h.json", retention_days=14)
    history.record_sent(
        [{
            "url": "https://old.com/lilly",
            "title": "Lilly retatrutide beats Zepbound",
            "region": "US",
            "summary": "Head-to-head obesity win.",
            "story_key": "Eli Lilly | retatrutide | Phase 3 head-to-head win",
        }],
        now=now - timedelta(hours=20),
    )

    payload = DigestLLMResponse(
        overview_note="Note.",
        executive_highlights=[
            ExecutiveHighlightDraft(
                article_id=1, headline="Otsuka gets FDA priority review", takeaway="t", region="US",
                category="Regulatory", story_key="Otsuka | sibeprenlimab | FDA priority review",
                merged_article_ids=[2],
            ),
        ],
        regions=RegionalSectionsDraft(
            US=[
                # Merged duplicate re-selected -> dropped
                RegionalStoryDraft(article_id=2, headline="dup", summary="s", category="Regulatory"),
                # Same story_key as highlight -> dropped
                RegionalStoryDraft(article_id=3, headline="dup2", summary="s", category="Regulatory",
                                   story_key="otsuka |  sibeprenlimab | FDA Priority Review"),
                # Previously reported, not follow-up -> dropped
                RegionalStoryDraft(article_id=4, headline="Lilly again", summary="s", category="Clinical Trial",
                                   story_key="Eli Lilly | retatrutide | Phase 3 head-to-head win"),
                # Fresh story -> kept
                RegionalStoryDraft(article_id=5, headline="Pfizer deal", summary="s", category="M&A / BD",
                                   story_key="Pfizer | X | acquisition"),
            ],
            EU=[
                # Same story_key as previous digest but follow-up -> kept
                RegionalStoryDraft(article_id=6, headline="Lilly full data", summary="s", category="Clinical Trial",
                                   story_key="Eli Lilly | retatrutide | Phase 3 head-to-head win", is_follow_up=True),
            ],
        ),
    )
    captured: list = []
    service = _service_with_payload(payload, captured)
    cands = [
        _cand("Otsuka sibeprenlimab FDA priority review", "https://a.com/1", primary=True),
        _cand("大塚製薬 シベプレンリマブ 優先審査", "https://b.jp/2", region="JP"),
        _cand("FDA accepts Otsuka BLA with priority", "https://c.com/3"),
        _cand("Retatrutide head to head commentary", "https://d.com/4"),
        _cand("Pfizer acquires X", "https://e.com/5"),
        _cand("Retatrutide full dataset at congress", "https://f.com/6", region="EU"),
    ]
    digest = service.build_digest(rss_candidates=cands, history=history, skip_search=True, now_utc=now)

    prompt = captured[-1]["input"]
    assert "PREVIOUSLY REPORTED STORIES" in prompt
    assert "Eli Lilly | retatrutide" in prompt

    assert [h.article_id for h in digest.executive_highlights] == [1]
    assert digest.executive_highlights[0].merged_urls == ["https://b.jp/2"]
    assert [s.article_id for s in digest.regions["US"]] == [5]
    assert [s.article_id for s in digest.regions["EU"]] == [6]
    assert digest.regions["EU"][0].is_follow_up is True


def test_legacy_history_headline_dedup_and_unrelated_merge_guard(tmp_path):
    """Regression test for 2026-12-20 dry-run: legacy history without story_key + flash-lite false merge."""
    now = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
    history = HistoryStore(tmp_path / "legacy.json", retention_days=14)
    # Legacy records with NO story_key (as in sent_history.json before rollout)
    history.record_sent(
        [
            ("https://old.com/1", "Japan Approves Padcev-Keytruda Combination for Muscle-Invasive Bladder Cancer", "JP"),
            ("https://old.com/2", "Eisai Appoints 38-Year-Old Keisuke Naito as Next CEO", "JP"),
            ("https://old.com/3", "Chugai Wins Japan Approval for Tecentriq in Bladder Cancer", "JP"),
        ],
        now=now - timedelta(hours=24),
    )

    # Post-dedup sort places primary_company first: [1]=Otsuka, [2]=Novo, [3]=Padcev, [4]=Eisai
    payload = DigestLLMResponse(
        overview_note="Note.",
        executive_highlights=[
            # Flash-lite ignored prompt rule AND falsely merged unrelated Otsuka story [1] into Novo [2]
            ExecutiveHighlightDraft(
                article_id=2,
                headline="Novo Nordisk Secures FDA Approval for CagriSema",
                takeaway="Approved.",
                region="US",
                category="Regulatory",
                merged_article_ids=[1],
            ),
            # Reworded repeat of legacy Padcev story [3] -> must be dropped deterministically
            ExecutiveHighlightDraft(
                article_id=3,
                headline="MSD Wins Japan Approval for Padcev Combination in Bladder Cancer",
                takeaway="Repeat.",
                region="JP",
                category="Regulatory",
            ),
        ],
        regions=RegionalSectionsDraft(
            JP=[
                # Reworded repeat of legacy Eisai CEO story [4] -> must be dropped
                RegionalStoryDraft(
                    article_id=4,
                    headline="Eisai Elevates 38-Year-Old Keisuke Naito to Next CEO",
                    summary="Repeat.",
                    category="Corporate",
                ),
                # Otsuka story [1] that was falsely merged into [2] must NOT be blocked!
                RegionalStoryDraft(
                    article_id=1,
                    headline="Otsuka Announces Phase 3 Readout in IgA Nephropathy",
                    summary="Fresh Otsuka news.",
                    category="Clinical Trial",
                    is_otsuka_priority=True,
                ),
            ],
        ),
    )
    service = _service_with_payload(payload)
    cands = [
        _cand("Novo Nordisk CagriSema FDA approval", "https://new.com/1"),
        _cand("Padcev combo approved in Japan for bladder cancer", "https://new.com/2", region="JP"),
        _cand("エーザイ、３９年ぶり代替わり", "https://new.com/3", region="JP"),
        _cand("Otsuka Phase 3 IgA nephropathy positive results", "https://new.com/4", region="JP", primary=True),
    ]
    digest = service.build_digest(rss_candidates=cands, history=history, skip_search=True, now_utc=now)

    # Padcev & Eisai repeats dropped; unrelated Otsuka [1] rescued from false merge into [2]
    assert [h.article_id for h in digest.executive_highlights] == [2]
    assert digest.executive_highlights[0].merged_urls == []
    assert [s.article_id for s in digest.regions["JP"]] == [1]

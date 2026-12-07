"""Unit tests for RSS parsing helpers, watchlist matching, and regional balancing."""

from datetime import datetime, timezone

from src.config import WatchlistConfig
from src.fetcher import (
    balance_candidates_by_region,
    clean_html_text,
    deduplicate_candidates,
    match_watchlist,
    parse_entry_datetime,
)
from src.models import CandidateArticle


def test_clean_html_text_strips_markup_and_truncates():
    raw = "<p>Otsuka &amp; <b>FDA</b> announce <i>Phase 3</i> results.</p>"
    assert clean_html_text(raw) == "Otsuka & FDA announce Phase 3 results."
    assert clean_html_text("a" * 50, max_len=10) == "aaaaaaaaa…"


def test_parse_entry_datetime_rfc2822():
    entry = {"published": "Mon, 07 Dec 2026 00:00:00 GMT"}
    dt = parse_entry_datetime(entry)
    assert dt == datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)


def test_match_watchlist_flags_otsuka_and_therapeutic_area():
    wl = WatchlistConfig(
        primary_company=["Otsuka", "大塚製薬"],
        japanese_pharma=["Takeda"],
        global_big_pharma=["Pfizer"],
        therapeutic_areas=["IgA nephropathy", "CNS"],
    )
    is_primary, hits = match_watchlist("Otsuka reports positive IgA nephropathy Phase 3 readout", wl)
    assert is_primary is True
    assert "Otsuka" in hits
    assert "IgA nephropathy" in hits


def test_deduplicate_prefers_press_release_over_aggregator():
    now_iso = "2026-12-06T20:00:00+00:00"
    agg = CandidateArticle(
        title="Otsuka announces FDA approval for new schizophrenia therapy - Google News",
        url="https://news.google.com/rss/articles/123",
        source="Some Aggregator",
        region_hint="US",
        published_at=now_iso,
        feed_category="aggregator",
        is_primary_company=True,
    )
    pr = CandidateArticle(
        title="Otsuka announces FDA approval for new schizophrenia therapy",
        url="https://www.prnewswire.com/news-releases/otsuka-fda.html",
        source="PR Newswire",
        region_hint="US",
        published_at=now_iso,
        feed_category="press_release",
        is_primary_company=True,
    )
    deduped = deduplicate_candidates([agg, pr])
    assert len(deduped) == 1
    assert deduped[0].url == pr.url


def test_balance_candidates_preserves_smaller_regions():
    items = [
        CandidateArticle(
            title=f"US Story {i}",
            url=f"https://us.example.com/{i}",
            source="Fierce",
            region_hint="US",
            published_at="2026-12-06T20:00:00+00:00",
        )
        for i in range(40)
    ] + [
        CandidateArticle(
            title=f"HK Story {i}",
            url=f"https://hk.example.com/{i}",
            source="HK News",
            region_hint="HK",
            published_at="2026-12-06T19:00:00+00:00",
        )
        for i in range(3)
    ]
    balanced = balance_candidates_by_region(items, ["US", "JP", "CN", "EU", "HK"], max_total=20)
    hk_kept = [a for a in balanced if a.region_hint == "HK"]
    assert len(balanced) == 20
    assert len(hk_kept) == 3

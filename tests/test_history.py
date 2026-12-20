"""Unit tests for cross-day history deduplication and URL/title normalization."""

from datetime import datetime, timedelta, timezone

from src.history import HistoryStore, normalize_url, titles_are_similar


def test_normalize_url_strips_tracking_params():
    raw = "https://www.FiercePharma.com/pharma/otsuka-news/?utm_source=rss&id=42&utm_medium=feed#top"
    assert normalize_url(raw) == "https://www.fiercepharma.com/pharma/otsuka-news?id=42"


def test_titles_are_similar_detects_cross_source_duplicates():
    t1 = "Otsuka wins FDA approval for novel IgA nephropathy therapy - Fierce Pharma"
    t2 = "Otsuka wins FDA approval for novel IgA nephropathy therapy | Reuters"
    t3 = "Takeda reports Phase 3 oncology trial readout in Japan"
    assert titles_are_similar(t1, t2) is True
    assert titles_are_similar(t1, t3) is False


def test_history_store_save_load_and_prune(tmp_path):
    now = datetime(2026, 12, 7, 0, 0, tzinfo=timezone.utc)
    hist_path = tmp_path / "sent_history.json"

    store = HistoryStore(hist_path, retention_days=14)
    store.record_sent(
        [
            ("https://example.com/a?utm_campaign=x", "FDA approves new CNS drug for schizophrenia", "US"),
        ],
        now=now - timedelta(days=20),
    )
    store.record_sent(
        [
            ("https://example.com/b", "Otsuka announces Phase 3 kidney disease data", "JP"),
        ],
        now=now - timedelta(days=2),
    )
    store.save(now=now)

    reloaded = HistoryStore(hist_path, retention_days=14)
    reloaded.load(now=now)

    assert len(reloaded.sent_items) == 1
    assert reloaded.is_duplicate("https://example.com/b?utm_source=email", "Different title") is True
    assert reloaded.is_duplicate("https://other.com/c", "Otsuka announces Phase 3 kidney disease data - Reuters") is True
    assert reloaded.is_duplicate("https://example.com/a", "FDA approves new CNS drug for schizophrenia") is False


def test_history_rich_records_recent_window_and_merged_urls(tmp_path):
    now = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
    hist_path = tmp_path / "sent_history.json"
    store = HistoryStore(hist_path, retention_days=14)
    store.record_sent([("https://legacy.com/x", "Legacy tuple record", "EU")], now=now - timedelta(hours=60))
    store.record_sent(
        [{
            "url": "https://a.com/1",
            "title": "Otsuka Receives FDA Priority Review for Sibeprenlimab",
            "region": "US",
            "original_title": "大塚製薬、シベプレンリマブがFDA優先審査に指定",
            "summary": "FDA granted priority review.",
            "story_key": "Otsuka | sibeprenlimab | FDA priority review",
            "merged_urls": ["https://b.com/2?utm_source=rss"],
        }],
        now=now - timedelta(hours=10),
    )
    store.save(now=now)

    reloaded = HistoryStore(hist_path, retention_days=14)
    reloaded.load(now=now)
    assert len(reloaded.sent_items) == 2

    recent = reloaded.get_recent_items(hours=48, now=now)
    assert [r["url"] for r in recent] == ["https://a.com/1"]
    assert recent[0]["story_key"] == "Otsuka | sibeprenlimab | FDA priority review"
    assert reloaded.recent_story_keys(hours=48, now=now) == {"otsuka | sibeprenlimab | fda priority review"}

    # Merged (other-source) URL is now caught by URL dedup
    assert reloaded.is_duplicate("https://b.com/2", "Unrelated wording") is True
    # Original (non-English) title is also compared
    assert reloaded.is_duplicate("https://c.jp/3", "大塚製薬、シベプレンリマブがFDA優先審査に指定") is True


def test_headlines_match_and_strip_source_suffix():
    from src.history import headlines_match, strip_source_suffix

    assert strip_source_suffix("- GlobeNewswire") == ""
    assert strip_source_suffix("Otsuka wins approval - Reuters") == "Otsuka wins approval"
    assert headlines_match(
        "MSD Wins Japan Approval for Padcev Combination in Bladder Cancer",
        "Japan Approves Padcev-Keytruda Combination for Muscle-Invasive Bladder Cancer",
    ) is True
    assert headlines_match(
        "Eisai Elevates 38-Year-Old Keisuke Naito to Next CEO",
        "Eisai Appoints 38-Year-Old Keisuke Naito as Next CEO",
    ) is True
    assert headlines_match(
        "Pfizer Wins FDA Approval for Litfulo",
        "FDA Approves Pfizer and BioNTech XFG-Adapted COVID-19 Vaccine",
    ) is False

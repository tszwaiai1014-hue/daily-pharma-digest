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

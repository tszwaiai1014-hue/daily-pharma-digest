"""Cross-day deduplication history store persisted in data/sent_history.json."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

logger = logging.getLogger(__name__)

TRACKING_PARAM_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ocid", "ref", "src")
TOKEN_RE = re.compile(r"[a-z0-9\u4e00-\u9fff\u3040-\u30ff]+")


def normalize_url(url: str) -> str:
    """Normalize a URL by removing tracking query params, fragments, and trailing slashes."""
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
        query_pairs = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=False)
            if not any(k.lower().startswith(prefix) for prefix in TRACKING_PARAM_PREFIXES)
        ]
        clean_query = urlencode(sorted(query_pairs))
        clean_path = parts.path.rstrip("/") or "/"
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), clean_path, clean_query, ""))
    except Exception:
        return url.strip().lower()


def tokenize_title(title: str) -> set[str]:
    """Tokenize title into normalized words/CJK sequences for similarity matching."""
    if not title:
        return set()
    # Remove common trailing source suffix like " - Reuters" or " | Fierce Pharma"
    cleaned = re.split(r"\s+[-|—–]\s+[^-|—–]{2,40}$", title.strip())[0]
    tokens = set(TOKEN_RE.findall(cleaned.lower()))
    # Drop ultra-short English stopwords that skew Jaccard similarity
    stopwords = {"the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "with", "by", "at", "from", "as", "is"}
    return {t for t in tokens if len(t) > 1 and t not in stopwords}


def titles_are_similar(title_a: str, title_b: str, threshold: float = 0.72) -> bool:
    """Return True if two headlines have high token overlap or exact normalized match."""
    if not title_a or not title_b:
        return False
    if title_a.strip().lower() == title_b.strip().lower():
        return True
    tokens_a = tokenize_title(title_a)
    tokens_b = tokenize_title(title_b)
    if not tokens_a or not tokens_b:
        return False
    # Require enough tokens to avoid false positives on very short titles
    if min(len(tokens_a), len(tokens_b)) < 3:
        return tokens_a == tokens_b
    intersection = len(tokens_a & tokens_b)
    union = len(tokens_a | tokens_b)
    return (intersection / union) >= threshold


class HistoryStore:
    """Manages rolling sent-article history to prevent consecutive-day duplicates."""

    def __init__(self, path: str | Path, retention_days: int = 14) -> None:
        self.path = Path(path)
        self.retention_days = retention_days
        self.sent_items: list[dict[str, Any]] = []
        self._normalized_urls: set[str] = set()
        self._titles: list[str] = []

    def load(self, now: datetime | None = None) -> None:
        """Load existing history from JSON and prune entries older than retention_days."""
        now_utc = now or datetime.now(timezone.utc)
        cutoff = now_utc - timedelta(days=self.retention_days)

        if not self.path.exists():
            self.sent_items = []
            self._rebuild_indexes()
            return

        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception as exc:
            logger.warning("Failed to load history file %s (%s); starting fresh.", self.path, exc)
            self.sent_items = []
            self._rebuild_indexes()
            return

        kept: list[dict[str, Any]] = []
        for item in data.get("sent_items", []):
            sent_at_str = item.get("sent_at")
            try:
                sent_dt = datetime.fromisoformat(sent_at_str.replace("Z", "+00:00"))
                if sent_dt.tzinfo is None:
                    sent_dt = sent_dt.replace(tzinfo=timezone.utc)
            except Exception:
                continue
            if sent_dt >= cutoff:
                kept.append(item)

        self.sent_items = kept
        self._rebuild_indexes()
        logger.info("Loaded %d recent history items (retention=%d days).", len(self.sent_items), self.retention_days)

    def _rebuild_indexes(self) -> None:
        self._normalized_urls = {
            item["normalized_url"] for item in self.sent_items if item.get("normalized_url")
        }
        self._titles = [item["title"] for item in self.sent_items if item.get("title")]

    def is_duplicate(self, url: str, title: str) -> bool:
        """Return True if an article URL or near-identical title was already sent recently."""
        norm_url = normalize_url(url)
        if norm_url and norm_url in self._normalized_urls:
            return True
        for prev_title in self._titles:
            if titles_are_similar(title, prev_title):
                return True
        return False

    def record_sent(self, items: list[tuple[str, str, str]], now: datetime | None = None) -> int:
        """Add newly sent (url, title, region) tuples into history. Returns count added."""
        now_utc = now or datetime.now(timezone.utc)
        now_iso = now_utc.isoformat()
        added = 0
        for url, title, region in items:
            norm_url = normalize_url(url)
            if norm_url and norm_url in self._normalized_urls:
                continue
            entry = {
                "url": url,
                "normalized_url": norm_url,
                "title": title,
                "region": region,
                "sent_at": now_iso,
            }
            self.sent_items.append(entry)
            if norm_url:
                self._normalized_urls.add(norm_url)
            if title:
                self._titles.append(title)
            added += 1
        return added

    def save(self, now: datetime | None = None) -> None:
        """Persist pruned history atomically to disk."""
        now_utc = now or datetime.now(timezone.utc)
        cutoff = now_utc - timedelta(days=self.retention_days)
        pruned: list[dict[str, Any]] = []
        for item in self.sent_items:
            try:
                sent_dt = datetime.fromisoformat(item["sent_at"].replace("Z", "+00:00"))
                if sent_dt.tzinfo is None:
                    sent_dt = sent_dt.replace(tzinfo=timezone.utc)
                if sent_dt >= cutoff:
                    pruned.append(item)
            except Exception:
                continue

        self.sent_items = pruned
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "updated_at": now_utc.isoformat(),
            "sent_items": self.sent_items,
        }
        tmp_path = self.path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        tmp_path.replace(self.path)
        logger.info("Saved %d items to %s.", len(self.sent_items), self.path)

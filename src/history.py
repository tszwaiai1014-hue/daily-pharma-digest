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
WS_RE = re.compile(r"\s+")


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


SOURCE_SUFFIX_RE = re.compile(r"\s+[-|—–]\s+[^-|—–]{2,50}$")


def strip_source_suffix(title: str) -> str:
    """Strip trailing publisher suffix like ' - Reuters' or ' | Fierce Pharma'."""
    if not title:
        return ""
    stripped = title.strip()
    if re.match(r"^[-|—–]\s+\S+", stripped):
        return ""
    return SOURCE_SUFFIX_RE.sub("", stripped).strip()


def tokenize_title(title: str) -> set[str]:
    """Tokenize title into normalized words/CJK sequences for similarity matching."""
    if not title:
        return set()
    cleaned = strip_source_suffix(title)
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


# Generic headline words that carry no story identity (verbs, agencies, regions, boilerplate)
GENERIC_HEADLINE_WORDS = {
    "the", "a", "an", "in", "on", "of", "to", "for", "and", "or", "with", "by", "at", "from", "as", "is",
    "its", "after", "amid", "over", "into", "new", "next", "generation", "first", "s",
    "approval", "approvals", "approves", "approved", "approve", "nod", "clearance", "clears", "cleared",
    "wins", "win", "won", "gains", "gain", "secures", "secure", "receives", "receive", "gets", "get",
    "grants", "granted", "lands", "announces", "announced", "reports", "reported", "says", "plans",
    "fda", "ema", "pmda", "nmpa", "mhra", "us", "u", "eu", "uk", "japan", "japanese", "china", "chinese",
    "europe", "european", "commission", "hong", "kong", "global",
    "drug", "drugs", "medicine", "therapy", "treatment", "patients", "pharma", "pharmaceutical",
    "pharmaceuticals", "company", "inc", "co", "ltd", "stock", "shares",
}
ENTITY_OVERLAP_MIN_SHARED = 3
ENTITY_OVERLAP_MIN_RATIO = 0.5


def distinctive_tokens(text: str) -> set[str]:
    """Identity-bearing tokens of a headline (companies, assets, indications, events)."""
    if not text:
        return set()
    cleaned = strip_source_suffix(text)
    return {t for t in TOKEN_RE.findall(cleaned.lower()) if len(t) > 1 and t not in GENERIC_HEADLINE_WORDS}


def headlines_match(title_a: str, title_b: str) -> bool:
    """Return True if two headlines very likely describe the same story.

    Matches either near-identical wording (Jaccard) or a strong overlap of distinctive
    entity tokens (e.g., company + drug + indication) despite different phrasing.
    """
    if titles_are_similar(title_a, title_b):
        return True
    tokens_a = distinctive_tokens(title_a)
    tokens_b = distinctive_tokens(title_b)
    if not tokens_a or not tokens_b:
        return False
    shared = len(tokens_a & tokens_b)
    return shared >= ENTITY_OVERLAP_MIN_SHARED and shared / min(len(tokens_a), len(tokens_b)) >= ENTITY_OVERLAP_MIN_RATIO


def share_any_entity(text_a: str, text_b: str) -> bool:
    """Weak relatedness check used to sanity-check LLM same-story merges."""
    return bool(distinctive_tokens(text_a) & distinctive_tokens(text_b))


def find_matching_item(texts: list[str], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Return the first history item whose title/original_title matches any of `texts`."""
    for item in items:
        for prev in (item.get("title"), item.get("original_title")):
            if not prev:
                continue
            if any(t and headlines_match(t, prev) for t in texts):
                return item
    return None


def normalize_story_key(key: str) -> str:
    """Normalize a 'Company | Asset | Event' story key for exact comparison."""
    if not key:
        return ""
    parts = [WS_RE.sub(" ", p).strip().lower() for p in key.split("|")]
    return " | ".join(p for p in parts if p)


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
        self._normalized_urls = set()
        self._titles = []
        for item in self.sent_items:
            self._index_item(item)

    def _index_item(self, item: dict[str, Any]) -> None:
        if item.get("normalized_url"):
            self._normalized_urls.add(item["normalized_url"])
        for merged in item.get("merged_urls") or []:
            norm = normalize_url(merged)
            if norm:
                self._normalized_urls.add(norm)
        for key in ("title", "original_title"):
            val = item.get(key)
            if val and val not in self._titles:
                self._titles.append(val)

    @staticmethod
    def _parse_sent_at(item: dict[str, Any]) -> datetime | None:
        try:
            dt = datetime.fromisoformat(str(item.get("sent_at", "")).replace("Z", "+00:00"))
        except Exception:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def get_recent_items(
        self,
        hours: int = 48,
        now: datetime | None = None,
        max_items: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return stories sent within the last `hours`, newest first (for same-story review)."""
        now_utc = now or datetime.now(timezone.utc)
        cutoff = now_utc - timedelta(hours=hours)
        recent: list[tuple[datetime, dict[str, Any]]] = []
        for item in self.sent_items:
            sent_dt = self._parse_sent_at(item)
            if sent_dt and sent_dt >= cutoff:
                recent.append((sent_dt, item))
        recent.sort(key=lambda pair: pair[0], reverse=True)
        items = [item for _, item in recent]
        return items[:max_items] if max_items else items

    def recent_story_keys(self, hours: int = 48, now: datetime | None = None) -> set[str]:
        """Normalized story_keys of stories sent within the last `hours`."""
        return {
            normalize_story_key(item.get("story_key", ""))
            for item in self.get_recent_items(hours=hours, now=now)
            if item.get("story_key")
        }

    def is_duplicate(self, url: str, title: str) -> bool:
        """Return True if an article URL or near-identical title was already sent recently."""
        norm_url = normalize_url(url)
        if norm_url and norm_url in self._normalized_urls:
            return True
        for prev_title in self._titles:
            if titles_are_similar(title, prev_title):
                return True
        return False

    def record_sent(
        self,
        items: list[tuple[str, str, str] | dict[str, Any]],
        now: datetime | None = None,
    ) -> int:
        """Add newly sent stories into history. Returns count added.

        Each item is either a legacy (url, title, region) tuple or a dict with keys
        url, title, region and optional original_title, summary, story_key, merged_urls.
        """
        now_utc = now or datetime.now(timezone.utc)
        now_iso = now_utc.isoformat()
        added = 0
        for raw in items:
            if isinstance(raw, dict):
                data = dict(raw)
            else:
                url_t, title_t, region_t = raw
                data = {"url": url_t, "title": title_t, "region": region_t}
            url = data.get("url", "")
            norm_url = normalize_url(url)
            if norm_url and norm_url in self._normalized_urls:
                continue
            entry: dict[str, Any] = {
                "url": url,
                "normalized_url": norm_url,
                "title": data.get("title", ""),
                "region": data.get("region", ""),
                "sent_at": now_iso,
            }
            for opt_key in ("original_title", "summary", "story_key"):
                if data.get(opt_key):
                    entry[opt_key] = data[opt_key]
            merged = [u for u in (data.get("merged_urls") or []) if u and normalize_url(u) != norm_url]
            if merged:
                entry["merged_urls"] = merged
            self.sent_items.append(entry)
            self._index_item(entry)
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

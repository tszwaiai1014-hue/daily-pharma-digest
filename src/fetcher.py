"""Concurrent RSS/Atom news fetcher with time-window filtering, watchlist tagging, and balancing."""

from __future__ import annotations

import calendar
import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable

import feedparser
import requests

from src.config import AppConfig, FeedConfig, WatchlistConfig
from src.history import HistoryStore, headlines_match, normalize_url, strip_source_suffix, titles_are_similar
from src.models import CandidateArticle

logger = logging.getLogger(__name__)

HTML_TAG_RE = re.compile(r"<[^>]+>")
WHITESPACE_RE = re.compile(r"\s+")
USER_AGENT = (
    "Mozilla/5.0 (compatible; DailyPharmaDigestBot/1.0; +https://github.com/pharma-digest)"
)


def clean_html_text(raw: str, max_len: int = 380) -> str:
    """Strip HTML markup and collapse whitespace."""
    if not raw:
        return ""
    text = HTML_TAG_RE.sub(" ", raw)
    text = html.unescape(text)
    text = WHITESPACE_RE.sub(" ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def parse_entry_datetime(entry: dict) -> datetime | None:
    """Parse published/updated timestamp from a feedparser entry as UTC datetime."""
    for key in ("published_parsed", "updated_parsed"):
        struct_time = entry.get(key)
        if struct_time:
            try:
                return datetime.fromtimestamp(calendar.timegm(struct_time), tz=timezone.utc)
            except Exception:
                pass
    for key in ("published", "updated"):
        raw_val = entry.get(key)
        if raw_val:
            try:
                dt = parsedate_to_datetime(raw_val)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
            except Exception:
                try:
                    dt = datetime.fromisoformat(raw_val.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return dt.astimezone(timezone.utc)
                except Exception:
                    pass
    return None


def match_watchlist(text: str, watchlist: WatchlistConfig) -> tuple[bool, list[str]]:
    """Return (is_primary_company, matched_tags) for an article's title + snippet."""
    haystack = text.lower()
    is_primary = False
    hits: list[str] = []

    for term in watchlist.primary_company:
        if term.lower() in haystack:
            is_primary = True
            if "Otsuka" not in hits:
                hits.append("Otsuka")

    for term in watchlist.japanese_pharma:
        if term.lower() in haystack and term not in hits:
            hits.append(term)
            if len(hits) >= 4:
                break

    for term in watchlist.global_big_pharma:
        if term.lower() in haystack and term not in hits:
            hits.append(term)
            if len(hits) >= 5:
                break

    for term in watchlist.therapeutic_areas:
        if term.lower() in haystack and term not in hits:
            hits.append(term)
            if len(hits) >= 6:
                break

    return is_primary, hits


def _extract_source_name(entry: dict, feed: FeedConfig) -> str:
    """Extract real publisher name (e.g., from Google News RSS <source> element)."""
    source_obj = entry.get("source")
    if isinstance(source_obj, dict) and source_obj.get("title"):
        return str(source_obj["title"]).strip()
    if feed.category == "aggregator":
        title = str(entry.get("title", ""))
        if " - " in title:
            return title.rsplit(" - ", 1)[-1].strip()
    return feed.name


def fetch_single_feed(
    feed: FeedConfig,
    now_utc: datetime,
    lookback_hours: int,
    extended_lookback_hours: int,
    watchlist: WatchlistConfig,
    timeout_seconds: int = 15,
) -> list[CandidateArticle]:
    """Fetch and parse one RSS/Atom feed, returning recent CandidateArticles."""
    window_hours = extended_lookback_hours if feed.extended_window else lookback_hours
    cutoff = now_utc - timedelta(hours=window_hours)

    try:
        resp = requests.get(
            feed.url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
            timeout=timeout_seconds,
        )
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("Feed fetch failed [%s]: %s", feed.name, exc)
        return []

    parsed = feedparser.parse(resp.content)
    articles: list[CandidateArticle] = []

    for entry in parsed.entries:
        raw_title = clean_html_text(str(entry.get("title", "")), max_len=240)
        title = strip_source_suffix(raw_title) if feed.category == "aggregator" else raw_title
        title = title.lstrip("-|—–: ").strip()
        url = str(entry.get("link", "")).strip()
        if not title or len(title) < 8 or not url:
            continue

        pub_dt = parse_entry_datetime(entry)
        if pub_dt is None:
            # Skip undated items to keep the 24h digest strictly fresh
            continue
        if pub_dt < cutoff or pub_dt > now_utc + timedelta(hours=2):
            continue

        snippet = clean_html_text(
            str(entry.get("summary") or entry.get("description") or ""),
            max_len=360,
        )
        source_name = _extract_source_name(entry, feed)
        is_primary, hits = match_watchlist(f"{title} {snippet}", watchlist)

        articles.append(
            CandidateArticle(
                title=title,
                url=url,
                source=source_name,
                region_hint=feed.region,
                published_at=pub_dt.isoformat(),
                snippet=snippet,
                feed_category=feed.category,
                watchlist_hits=hits,
                is_primary_company=is_primary,
            )
        )

    logger.info("Feed [%s] (%s): %d recent items.", feed.name, feed.region, len(articles))
    return articles


def deduplicate_candidates(
    candidates: Iterable[CandidateArticle],
    history: HistoryStore | None = None,
) -> list[CandidateArticle]:
    """Deduplicate candidates against history and against each other, keeping highest-priority copies."""
    # Prefer direct media/regulatory/press_release over aggregator when deduplicating
    category_rank = {
        "watchlist": 0,
        "regulatory": 1,
        "press_release": 2,
        "media": 3,
        "google_search": 4,
        "aggregator": 5,
    }
    ordered = sorted(
        candidates,
        key=lambda a: (
            0 if a.is_primary_company else 1,
            category_rank.get(a.feed_category, 9),
            -len(a.watchlist_hits),
            a.published_at,
        ),
    )

    seen_urls: set[str] = set()
    kept: list[CandidateArticle] = []

    for article in ordered:
        if history and history.is_duplicate(article.url, article.title):
            continue
        norm_url = normalize_url(article.url)
        if norm_url in seen_urls:
            continue
        if any(headlines_match(article.title, existing.title) for existing in kept):
            continue
        seen_urls.add(norm_url)
        kept.append(article)

    return kept


def balance_candidates_by_region(
    candidates: list[CandidateArticle],
    region_codes: list[str],
    max_total: int,
) -> list[CandidateArticle]:
    """Select up to max_total candidates with fair regional representation and Watchlist priority."""
    if len(candidates) <= max_total:
        return candidates

    buckets: dict[str, list[CandidateArticle]] = {code: [] for code in region_codes}
    other: list[CandidateArticle] = []
    for item in candidates:
        if item.region_hint in buckets:
            buckets[item.region_hint].append(item)
        else:
            other.append(item)

    for code in buckets:
        # Sort newest first within priority tiers
        buckets[code].sort(key=lambda a: a.published_at, reverse=True)
        buckets[code].sort(
            key=lambda a: (
                0 if a.is_primary_company else 1,
                0 if a.watchlist_hits else 1,
                0 if a.feed_category in ("regulatory", "press_release", "media", "watchlist") else 1,
            )
        )

    selected: list[CandidateArticle] = []
    per_region_quota = max(10, max_total // max(1, len(region_codes)))

    # First pass: guarantee balanced quota per region
    for code in region_codes:
        take = buckets[code][:per_region_quota]
        selected.extend(take)
        buckets[code] = buckets[code][per_region_quota:]

    # Second pass: fill remaining capacity with leftover high-priority items (newest first within tier)
    remaining = max_total - len(selected)
    if remaining > 0:
        leftovers = other + [item for code in region_codes for item in buckets[code]]
        leftovers.sort(key=lambda a: a.published_at, reverse=True)
        leftovers.sort(
            key=lambda a: (
                0 if a.is_primary_company else 1,
                0 if a.watchlist_hits else 1,
                0 if a.feed_category in ("regulatory", "press_release", "media", "watchlist") else 1,
            )
        )
        selected.extend(leftovers[:remaining])

    return selected[:max_total]


def fetch_all_rss_candidates(
    config: AppConfig,
    history: HistoryStore | None = None,
    now_utc: datetime | None = None,
) -> list[CandidateArticle]:
    """Concurrently fetch all configured RSS feeds, filter by time window, and deduplicate."""
    now = now_utc or datetime.now(timezone.utc)
    all_raw: list[CandidateArticle] = []

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            executor.submit(
                fetch_single_feed,
                feed,
                now,
                config.digest.lookback_hours,
                config.digest.extended_lookback_hours,
                config.watchlist,
            ): feed
            for feed in config.feeds
        }
        for future in as_completed(futures):
            try:
                all_raw.extend(future.result())
            except Exception as exc:
                logger.warning("Unexpected feed worker error [%s]: %s", futures[future].name, exc)

    deduped = deduplicate_candidates(all_raw, history=history)
    logger.info("Total RSS candidates: %d raw -> %d after dedup.", len(all_raw), len(deduped))
    return deduped

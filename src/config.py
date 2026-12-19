"""Configuration loading utilities for the Daily Pharma News Digest."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

EMAIL_SPLIT_RE = re.compile(r"[,;\n]+")


def parse_email_list(value: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Parse one or more email addresses from a list or comma/semicolon-separated string."""
    if not value:
        return []
    raw_items = [value] if isinstance(value, str) else list(value)
    parsed: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        for part in EMAIL_SPLIT_RE.split(str(item)):
            addr = part.strip()
            if not addr:
                continue
            key = addr.lower()
            if key not in seen:
                seen.add(key)
                parsed.append(addr)
    return parsed


@dataclass(frozen=True)
class RegionConfig:
    code: str
    name: str
    flag: str


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str
    region: str
    category: str = "media"
    extended_window: bool = False


@dataclass(frozen=True)
class WatchlistConfig:
    primary_company: list[str] = field(default_factory=list)
    japanese_pharma: list[str] = field(default_factory=list)
    global_big_pharma: list[str] = field(default_factory=list)
    therapeutic_areas: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class GeminiConfig:
    model: str = "gemini-4-hydrogen"
    fallback_model: str = "gemini-3.5-flash-lite"
    fallback_models: list[str] = field(default_factory=list)
    enable_search_grounding: bool = True
    max_candidates_for_llm: int = 90
    max_retries: int = 2
    retry_base_delay_seconds: int = 5
    fallback_rounds: int = 2
    round_cooldown_seconds: int = 25


@dataclass(frozen=True)
class DigestSettings:
    title: str = "Daily Global Pharma News Digest"
    timezone: str = "Asia/Hong_Kong"
    lookback_hours: int = 24
    extended_lookback_hours: int = 36
    max_executive_highlights: int = 5
    min_items_per_region: int = 0
    max_items_per_region: int = 5
    history_retention_days: int = 14
    history_file: str = "data/sent_history.json"
    # Cross-day semantic dedup: compare against stories sent within this window
    dedup_lookback_hours: int = 48
    dedup_prompt_max_items: int = 40


@dataclass(frozen=True)
class EmailSettings:
    recipient_default: str = "chris@otsuka.com.hk"
    recipients: list[str] = field(default_factory=list)
    sender_name_default: str = "Daily Pharma News Digest"
    send_error_alerts: bool = True


@dataclass(frozen=True)
class AppConfig:
    digest: DigestSettings
    gemini: GeminiConfig
    email: EmailSettings
    regions: list[RegionConfig]
    topics_included: list[str]
    topics_excluded: list[str]
    watchlist: WatchlistConfig
    feeds: list[FeedConfig]
    # Runtime secrets from environment
    gemini_api_key: str
    brevo_api_key: str
    sender_email: str
    sender_name: str
    recipient_email: str
    recipient_emails: list[str] = field(default_factory=list)


def _parse_config_dict(raw: dict[str, Any]) -> AppConfig:
    digest_raw = raw.get("digest", {})
    gemini_raw = raw.get("gemini", {})
    email_raw = raw.get("email", {})
    topics_raw = raw.get("topics", {})
    watchlist_raw = raw.get("watchlist", {})

    config_recipients = parse_email_list(email_raw.get("recipients"))
    email_settings = EmailSettings(
        recipient_default=email_raw.get("recipient_default", "chris@otsuka.com.hk"),
        recipients=config_recipients,
        sender_name_default=email_raw.get("sender_name_default", "Daily Pharma News Digest"),
        send_error_alerts=bool(email_raw.get("send_error_alerts", True)),
    )
    env_recipients = parse_email_list(os.getenv("RECIPIENT_EMAIL", ""))
    resolved_recipients = parse_email_list([*env_recipients, *config_recipients])
    if not resolved_recipients:
        resolved_recipients = parse_email_list(email_settings.recipient_default)

    return AppConfig(
        digest=DigestSettings(
            title=digest_raw.get("title", "Daily Global Pharma News Digest"),
            timezone=digest_raw.get("timezone", "Asia/Hong_Kong"),
            lookback_hours=int(digest_raw.get("lookback_hours", 24)),
            extended_lookback_hours=int(digest_raw.get("extended_lookback_hours", 36)),
            max_executive_highlights=int(digest_raw.get("max_executive_highlights", 5)),
            min_items_per_region=int(digest_raw.get("min_items_per_region", 0)),
            max_items_per_region=int(digest_raw.get("max_items_per_region", 5)),
            history_retention_days=int(digest_raw.get("history_retention_days", 14)),
            history_file=digest_raw.get("history_file", "data/sent_history.json"),
            dedup_lookback_hours=int(digest_raw.get("dedup_lookback_hours", 48)),
            dedup_prompt_max_items=int(digest_raw.get("dedup_prompt_max_items", 40)),
        ),
        gemini=GeminiConfig(
            model=gemini_raw.get("model", "gemini-4-hydrogen"),
            fallback_model=gemini_raw.get("fallback_model", "gemini-3.5-flash-lite"),
            fallback_models=list(gemini_raw.get("fallback_models", [])),
            enable_search_grounding=bool(gemini_raw.get("enable_search_grounding", True)),
            max_candidates_for_llm=int(gemini_raw.get("max_candidates_for_llm", 90)),
            max_retries=int(gemini_raw.get("max_retries", 2)),
            retry_base_delay_seconds=int(gemini_raw.get("retry_base_delay_seconds", 5)),
            fallback_rounds=int(gemini_raw.get("fallback_rounds", 2)),
            round_cooldown_seconds=int(gemini_raw.get("round_cooldown_seconds", 25)),
        ),
        email=email_settings,
        regions=[
            RegionConfig(
                code=r["code"].upper(),
                name=r["name"],
                flag=r.get("flag", ""),
            )
            for r in raw.get("regions", [])
        ],
        topics_included=list(topics_raw.get("included", [])),
        topics_excluded=list(topics_raw.get("excluded", [])),
        watchlist=WatchlistConfig(
            primary_company=list(watchlist_raw.get("primary_company", [])),
            japanese_pharma=list(watchlist_raw.get("japanese_pharma", [])),
            global_big_pharma=list(watchlist_raw.get("global_big_pharma", [])),
            therapeutic_areas=list(watchlist_raw.get("therapeutic_areas", [])),
        ),
        feeds=[
            FeedConfig(
                name=f["name"],
                url=f["url"],
                region=f["region"].upper(),
                category=f.get("category", "media"),
                extended_window=bool(f.get("extended_window", False)),
            )
            for f in raw.get("feeds", [])
        ],
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        brevo_api_key=os.getenv("BREVO_API_KEY", "").strip(),
        sender_email=os.getenv("SENDER_EMAIL", "").strip(),
        sender_name=os.getenv("SENDER_NAME", email_settings.sender_name_default).strip()
        or email_settings.sender_name_default,
        recipient_email=", ".join(resolved_recipients),
        recipient_emails=resolved_recipients,
    )


def load_config(config_path: str | Path = "config.yaml") -> AppConfig:
    """Load YAML configuration and environment variables (from .env if present)."""
    load_dotenv()
    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Configuration file not found: {path.resolve()}")
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return _parse_config_dict(raw)

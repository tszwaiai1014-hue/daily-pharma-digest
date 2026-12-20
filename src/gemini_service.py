"""Gemini Interactions API service for optional Search Grounding supplement & structured digest synthesis."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from google import genai

from src.config import AppConfig
from src.fetcher import balance_candidates_by_region, deduplicate_candidates, match_watchlist
from src.history import (
    HistoryStore,
    distinctive_tokens,
    find_matching_item,
    headlines_match,
    normalize_story_key,
    share_any_entity,
)
from src.models import (
    CandidateArticle,
    DigestLLMResponse,
    VerifiedDigest,
    VerifiedHighlight,
    VerifiedStory,
)

logger = logging.getLogger(__name__)


def _is_hard_quota_error(exc: Exception) -> bool:
    """Detect non-transient Free-Tier quota exhaustion that should fail fast without retrying."""
    msg = str(exc).lower()
    return "exceeded your current quota" in msg or ("quota" in msg and "429" in msg)


def _is_retryable_error(exc: Exception) -> bool:
    """Detect transient server / rate-limit errors suitable for short retry."""
    if _is_hard_quota_error(exc):
        return False
    msg = str(exc).lower()
    retry_signals = ("429", "503", "500", "unavailable", "timeout", "high demand")
    return any(sig in msg for sig in retry_signals)


def extract_grounding_citations(interaction: Any) -> list[tuple[str, str]]:
    """Extract verified (title, url) pairs from Gemini Interactions url_citation annotations."""
    citations: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    steps = getattr(interaction, "steps", None) or []
    for step in steps:
        if getattr(step, "type", None) != "model_output":
            continue
        content_blocks = getattr(step, "content", None) or []
        for block in content_blocks:
            if getattr(block, "type", None) != "text":
                continue
            annotations = getattr(block, "annotations", None) or []
            for ann in annotations:
                if getattr(ann, "type", None) != "url_citation":
                    continue
                url = (getattr(ann, "url", None) or "").strip()
                title = (getattr(ann, "title", None) or "").strip()
                if url and url.startswith(("http://", "https://")) and url not in seen_urls:
                    seen_urls.add(url)
                    citations.append((title or url, url))
    return citations


def _infer_region_from_text(text: str) -> str:
    """Best-effort region hint for grounding citations."""
    lower = text.lower()
    if any(k in lower for k in ("hong kong", "hk", "香港", "醫管局", "衛生署")):
        return "HK"
    if any(k in lower for k in ("japan", "pmda", "otsuka", "takeda", "daiichi sankyo", "astellas", "eisai", "chugai", "日本", "大塚", "武田")):
        return "JP"
    if any(k in lower for k in ("china", "nmpa", "beigene", "beone", "hengrui", "innovent", "中国", "藥監", "药监", "医保")):
        return "CN"
    if any(k in lower for k in ("ema", "europe", "european", "eu ", "uk ", "mhra", "novartis", "roche", "astrazeneca", "sanofi", "novo nordisk")):
        return "EU"
    return "US"


class GeminiDigestService:
    """Runs Free-Tier-friendly Gemini Interactions calls to supplement and synthesize the digest."""

    def __init__(self, config: AppConfig, client: Any | None = None) -> None:
        self.config = config
        if client is not None:
            self.client = client
        else:
            if not config.gemini_api_key:
                raise ValueError(
                    "GEMINI_API_KEY is missing. Set it in your environment or .env file."
                )
            self.client = genai.Client(
                api_key=config.gemini_api_key,
                # Disable long hidden SDK retry loops (5x30s) so we control fast failover cleanly
                http_options={"retry_options": {"attempts": 1}},
            )

    def _call_interaction_with_retry(
        self,
        *,
        primary_model: str,
        allow_fallback: bool = True,
        **kwargs: Any,
    ) -> tuple[Any, str]:
        """Execute client.interactions.create with multi-model failover and cooldown on 503 spikes."""
        models_to_try = [primary_model]
        if allow_fallback:
            for candidate_model in [
                self.config.gemini.fallback_model,
                *self.config.gemini.fallback_models,
            ]:
                if candidate_model and candidate_model not in models_to_try:
                    models_to_try.append(candidate_model)

        total_rounds = self.config.gemini.fallback_rounds if allow_fallback else 1
        hard_quota_models: set[str] = set()
        last_exc: Exception | None = None

        for round_idx in range(1, total_rounds + 1):
            active_models = [m for m in models_to_try if m not in hard_quota_models]
            if not active_models:
                break

            if round_idx > 1:
                cooldown = self.config.gemini.round_cooldown_seconds
                logger.warning(
                    "All models hit transient errors in round %d/%d; waiting %ds before round %d...",
                    round_idx - 1,
                    total_rounds,
                    cooldown,
                    round_idx,
                )
                time.sleep(cooldown)

            for model_name in active_models:
                for attempt in range(1, self.config.gemini.max_retries + 1):
                    try:
                        interaction = self.client.interactions.create(
                            model=model_name,
                            store=False,
                            **kwargs,
                        )
                        return interaction, model_name
                    except Exception as exc:
                        last_exc = exc
                        if _is_hard_quota_error(exc):
                            hard_quota_models.add(model_name)
                            logger.warning(
                                "Gemini hard quota reached on %s (failing fast): %s",
                                model_name,
                                exc,
                            )
                            break
                        if _is_retryable_error(exc) and attempt < self.config.gemini.max_retries:
                            delay = self.config.gemini.retry_base_delay_seconds * (2 ** (attempt - 1))
                            logger.warning(
                                "Gemini transient error on %s (round %d/%d, attempt %d/%d): %s. Retrying in %ds...",
                                model_name,
                                round_idx,
                                total_rounds,
                                attempt,
                                self.config.gemini.max_retries,
                                exc,
                                delay,
                            )
                            time.sleep(delay)
                            continue
                        logger.warning(
                            "Gemini call failed on %s (round %d/%d, attempt %d/%d): %s.",
                            model_name,
                            round_idx,
                            total_rounds,
                            attempt,
                            self.config.gemini.max_retries,
                            exc,
                        )
                        break

        assert last_exc is not None
        raise last_exc
    def supplement_with_google_search(
        self,
        rss_candidates: list[CandidateArticle],
        now_utc: datetime | None = None,
    ) -> tuple[list[CandidateArticle], bool]:
        """Run AT MOST ONE batched Google Search grounding call to fill regional & press release gaps.

        Gracefully returns ([], False) if disabled or if Free Tier quota/rate limits are hit.
        """
        if not self.config.gemini.enable_search_grounding:
            return [], False

        now = now_utc or datetime.now(timezone.utc)
        tz = ZoneInfo(self.config.digest.timezone)
        today_local = now.astimezone(tz).strftime("%Y-%m-%d")

        # Count current RSS coverage per region to focus grounding where it adds the most value
        counts = {r.code: 0 for r in self.config.regions}
        for c in rss_candidates:
            if c.region_hint in counts:
                counts[c.region_hint] += 1

        sparse_regions = [r.name for r in self.config.regions if counts.get(r.code, 0) < 6]
        focus_note = (
            f"Pay special attention to filling coverage gaps in: {', '.join(sparse_regions)}."
            if sparse_regions
            else "Focus on breaking official pharmaceutical press releases and regulatory approvals across all 5 regions."
        )

        prompt = (
            f"Today's date is {today_local} (Hong Kong Time). Search for major pharmaceutical "
            f"industry news and official pharma press releases published within the last 24 hours "
            f"across United States (FDA), Japan (PMDA, Otsuka Pharmaceutical, Takeda, Daiichi Sankyo, "
            f"Astellas, Eisai, Chugai), China (NMPA, NRDL), Europe (EMA), and Hong Kong "
            f"(Department of Health, Hospital Authority, 1+ drug registration mechanism).\n"
            f"{focus_note}\n"
            f"Focus strictly on: new drug approvals/regulatory decisions, Phase 2/3 clinical trial "
            f"readouts, M&A/licensing/BD deals, official pharma press releases, and pricing/reimbursement policy. "
            f"Prioritize Otsuka Pharmaceutical, CNS, Nephrology, Oncology, and Cardiovascular/Metabolic news.\n"
            f"List each verified news item concisely in English with region tag ([US], [JP], [CN], [EU], or [HK]) "
            f"and key facts."
        )

        try:
            interaction, used_model = self._call_interaction_with_retry(
                primary_model=self.config.gemini.model,
                allow_fallback=False,
                input=prompt,
                tools=[{"type": "google_search"}],
            )
        except Exception as exc:
            logger.warning(
                "Google Search Grounding supplement skipped (graceful Free-Tier fallback to RSS): %s",
                exc,
            )
            return [], False

        citations = extract_grounding_citations(interaction)
        summary_text = (getattr(interaction, "output_text", None) or "").strip()
        supplemental: list[CandidateArticle] = []

        for title, url in citations:
            region_hint = _infer_region_from_text(f"{title} {url}")
            is_primary, hits = match_watchlist(title, self.config.watchlist)
            supplemental.append(
                CandidateArticle(
                    title=title,
                    url=url,
                    source="Google Search Grounding",
                    region_hint=region_hint,
                    published_at=now.isoformat(),
                    snippet=summary_text[:340] if summary_text else title,
                    feed_category="google_search",
                    watchlist_hits=hits,
                    is_primary_company=is_primary,
                )
            )

        logger.info(
            "Google Search Grounding (%s) added %d verified citation candidates.",
            used_model,
            len(supplemental),
        )
        return supplemental, True

    def build_digest(
        self,
        rss_candidates: list[CandidateArticle],
        history: HistoryStore | None = None,
        skip_search: bool = False,
        now_utc: datetime | None = None,
    ) -> VerifiedDigest:
        """Merge RSS + optional Search Grounding candidates and synthesize a verified digest."""
        now = now_utc or datetime.now(timezone.utc)
        tz = ZoneInfo(self.config.digest.timezone)
        local_now = now.astimezone(tz)
        date_label = local_now.strftime("%A, %B %d, %Y")
        generated_label = local_now.strftime("%Y-%m-%d %H:%M HKT")

        grounding_candidates: list[CandidateArticle] = []
        grounding_used = False
        if not skip_search and self.config.gemini.enable_search_grounding:
            grounding_candidates, grounding_used = self.supplement_with_google_search(
                rss_candidates, now_utc=now
            )

        merged = deduplicate_candidates(
            [*rss_candidates, *grounding_candidates],
            history=history,
        )

        region_codes = [r.code for r in self.config.regions]
        balanced = balance_candidates_by_region(
            merged,
            region_codes=region_codes,
            max_total=self.config.gemini.max_candidates_for_llm,
        )

        if not balanced:
            logger.warning("No fresh candidate articles found in lookback window.")
            return VerifiedDigest(
                digest_date_label=date_label,
                generated_at_label=generated_label,
                overview_note="No major pharmaceutical updates were detected across the monitored regions in the past 24 hours.",
                executive_highlights=[],
                regions={code: [] for code in region_codes},
                model_used="none",
                search_grounding_used=grounding_used,
                total_candidates_reviewed=0,
            )

        # Assign sequential integer IDs strictly before prompt construction
        candidate_map: dict[int, CandidateArticle] = {}
        for idx, article in enumerate(balanced, start=1):
            numbered = article.model_copy(update={"id": idx})
            candidate_map[idx] = numbered

        # Stories already sent in the recent dedup window (for same-story review)
        lookback_h = self.config.digest.dedup_lookback_hours
        previously_reported: list[dict[str, Any]] = []
        recent_items_full: list[dict[str, Any]] = []
        recent_keys: set[str] = set()
        if history is not None:
            recent_items_full = history.get_recent_items(hours=lookback_h, now=now)
            previously_reported = recent_items_full[: self.config.digest.dedup_prompt_max_items]
            recent_keys = history.recent_story_keys(hours=lookback_h, now=now)
            logger.info(
                "Same-story review: %d stories sent in the last %dh passed to Gemini.",
                len(previously_reported),
                lookback_h,
            )

        system_instruction = self._build_system_instruction()
        user_prompt = self._build_synthesis_prompt(
            candidate_map, date_label, previously_reported=previously_reported, now_utc=now
        )

        interaction, model_used = self._call_interaction_with_retry(
            primary_model=self.config.gemini.model,
            input=user_prompt,
            system_instruction=system_instruction,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": DigestLLMResponse.model_json_schema(),
            },
        )

        raw_json = (getattr(interaction, "output_text", None) or "").strip()
        if not raw_json:
            raise RuntimeError("Gemini returned an empty response during digest synthesis.")

        llm_digest = DigestLLMResponse.model_validate_json(raw_json)
        return self._verify_and_enrich(
            llm_digest=llm_digest,
            candidate_map=candidate_map,
            date_label=date_label,
            generated_label=generated_label,
            model_used=model_used,
            grounding_used=grounding_used,
            recent_story_keys=recent_keys,
            recent_history_items=recent_items_full,
        )

    def _build_system_instruction(self) -> str:
        included = "\n".join(f"- {t}" for t in self.config.topics_included)
        excluded = "\n".join(f"- {t}" for t in self.config.topics_excluded)
        primary_co = ", ".join(self.config.watchlist.primary_company)
        jp_pharma = ", ".join(self.config.watchlist.japanese_pharma)
        big_pharma = ", ".join(self.config.watchlist.global_big_pharma)
        tas = ", ".join(self.config.watchlist.therapeutic_areas)

        return (
            "You are a senior pharmaceutical industry intelligence analyst preparing a daily "
            "executive news briefing in crisp, professional English.\n\n"
            "STRICT RULES:\n"
            "1. ONLY select articles from the numbered candidate list provided in the user prompt. "
            "Every story MUST reference its exact integer `article_id`. NEVER invent articles, facts, or URLs.\n"
            "2. Translate Japanese and Chinese news cleanly into natural, accurate professional English "
            "while preserving exact drug names, company names, and regulatory agencies (FDA, EMA, PMDA, NMPA, HK DoH).\n"
            "3. SAME-STORY MERGE: Multiple candidates often report the SAME real-world event from different "
            "sources or in different languages (English/Japanese/Chinese). Treat them as ONE story: pick the most "
            "authoritative source (official press release or regulatory notice > major pharma trade media > aggregator) "
            "as `article_id`, and list ONLY other candidate IDs covering that EXACT SAME event in `merged_article_ids` "
            "(NEVER put unrelated stories in `merged_article_ids`). "
            "Give every story a `story_key` in the form 'Company | Drug/Asset | Event' in English "
            "(e.g., 'Otsuka | sibeprenlimab | FDA priority review').\n"
            "3b. ONE APPEARANCE PER EMAIL: A story chosen for Executive Highlights MUST NOT appear again in any "
            "Regional Section, and no story may appear in two regions.\n"
            "3c. NO REPEATS FROM RECENT DIGESTS (CRITICAL): Carefully check every candidate against PREVIOUSLY "
            "REPORTED STORIES in the user prompt. Do NOT select any candidate about an event already listed there — "
            "even if the headline is reworded, from another outlet, in another language, or is follow-on analyst/market "
            "commentary on an already-reported approval/readout/CEO change. "
            "EXCEPTION: ONLY if a candidate reports a CONCRETE NEW MILESTONE (e.g., priority review -> full approval, "
            "topline -> full dataset at congress, deal announced -> deal closed, approval in a NEW country/indication), "
            "include it with `is_follow_up=true` and state clearly what changed. If quiet, return fewer stories (0-2 is fine) "
            "— NEVER pad with repeats, analyst Buy/Hold ratings, or generic market CAGR forecasts.\n"
            "4. INCLUDE topics:\n"
            f"{included}\n"
            "5. EXCLUDE noise:\n"
            f"{excluded}\n"
            "6. WATCHLIST PRIORITY:\n"
            f"   - Highest Priority Company (set `is_otsuka_priority=true`): {primary_co}\n"
            f"   - Major Japanese Pharma: {jp_pharma}\n"
            f"   - Global Big Pharma: {big_pharma}\n"
            f"   - Priority Therapeutic Areas: {tas}\n"
            "7. VOLUME & HONESTY:\n"
            f"   - Executive Highlights: top 3 to {self.config.digest.max_executive_highlights} most impactful global stories "
            "(always surface Otsuka news first if present).\n"
            f"   - Regional Sections (US, JP, CN, EU, HK): select 3 to {self.config.digest.max_items_per_region} "
            "high-signal stories per region. If a region has fewer qualifying stories (or zero, e.g., Hong Kong on a quiet day), "
            "return only genuine qualifying items or an empty list — NEVER pad with irrelevant or older items.\n"
            "8. STYLE: Concise, objective, factual. Each regional summary should be 2-3 sentences."
        )

    def _build_synthesis_prompt(
        self,
        candidate_map: dict[int, CandidateArticle],
        date_label: str,
        previously_reported: list[dict[str, Any]] | None = None,
        now_utc: datetime | None = None,
    ) -> str:
        lines = [
            f"Prepare the {self.config.digest.title} for {date_label}.",
            "Below are the verified candidate articles collected from the past 24-36 hours.",
            "Organize, filter, merge same-story duplicates, and summarize them strictly according to the schema.\n",
        ]
        if previously_reported:
            tz = ZoneInfo(self.config.digest.timezone)
            lines.append(
                f"PREVIOUSLY REPORTED STORIES (already sent in the last "
                f"{self.config.digest.dedup_lookback_hours}h — do NOT repeat unless materially new):"
            )
            for p_idx, item in enumerate(previously_reported, start=1):
                sent_label = ""
                try:
                    sent_dt = datetime.fromisoformat(str(item.get("sent_at", "")).replace("Z", "+00:00"))
                    if sent_dt.tzinfo is None:
                        sent_dt = sent_dt.replace(tzinfo=timezone.utc)
                    sent_label = sent_dt.astimezone(tz).strftime("%Y-%m-%d")
                except Exception:
                    pass
                parts = [f"[P{p_idx}] ({sent_label} | {item.get('region', '')}) {item.get('title', '')}"]
                if item.get("original_title") and item.get("original_title") != item.get("title"):
                    parts.append(f"Original title: {item['original_title']}")
                if item.get("story_key"):
                    parts.append(f"story_key: {item['story_key']}")
                if item.get("summary"):
                    parts.append(f"Summary: {str(item['summary'])[:220]}")
                lines.append("\n".join(parts))
            lines.append("")
        lines.append("CANDIDATE ARTICLES:")
        for idx, art in candidate_map.items():
            flags = []
            if art.is_primary_company:
                flags.append("OTSUKA_PRIORITY")
            if art.watchlist_hits:
                flags.append("WATCHLIST:" + ",".join(art.watchlist_hits))
            flag_str = f" [{' | '.join(flags)}]" if flags else ""
            lines.append(
                f"[{idx}] ({art.region_hint} | {art.feed_category} | {art.source} | {art.published_at[:16]}Z){flag_str}\n"
                f"Title: {art.title}\n"
                f"Snippet: {art.snippet or 'N/A'}\n"
            )
        return "\n".join(lines)

    def _verify_and_enrich(
        self,
        *,
        llm_digest: DigestLLMResponse,
        candidate_map: dict[int, CandidateArticle],
        date_label: str,
        generated_label: str,
        model_used: str,
        grounding_used: bool,
        recent_story_keys: set[str] | None = None,
        recent_history_items: list[dict[str, Any]] | None = None,
    ) -> VerifiedDigest:
        """Resolve every LLM-selected article_id strictly against real verified candidates.

        Also enforces same-story dedup deterministically:
        - each candidate (incl. merged duplicates), story_key, and headline appears at most once per email
          (Executive Highlights and Regional Sections share one seen-set);
        - non-follow-up stories matching recent 48h story_keys or recent English headlines are dropped;
        - LLM-reported merged_article_ids are sanity-checked so unrelated stories are not silently absorbed.
        """
        recent_keys = recent_story_keys or set()
        recent_items = recent_history_items or []
        used_ids: set[int] = set()
        used_keys: set[str] = set()
        used_headlines: list[str] = []

        def _is_related_merge(primary: CandidateArticle, draft_headline: str, other: CandidateArticle) -> bool:
            """Allow merge if titles share an entity/watchlist hit, or if one is non-ASCII (cross-language)."""
            if primary.watchlist_hits and other.watchlist_hits:
                if set(primary.watchlist_hits) & set(other.watchlist_hits):
                    return True
            if share_any_entity(primary.title, other.title) or share_any_entity(draft_headline, other.title):
                return True
            # Cross-language (e.g. Japanese/Chinese title merged into English primary) may share 0 Latin tokens
            other_ascii_tokens = {t for t in distinctive_tokens(other.title) if t.isascii()}
            if not other_ascii_tokens and any(ord(ch) > 127 for ch in other.title):
                return True
            return False

        def accept(
            article_id: int,
            draft_headline: str,
            story_key: str,
            merged_ids: list[int],
            is_follow_up: bool,
            label: str,
        ) -> tuple[CandidateArticle, list[str]] | None:
            cand = candidate_map.get(article_id)
            if not cand:
                logger.warning("Dropping unverified %s article_id=%s", label, article_id)
                return None

            valid_merged_ids: list[int] = []
            for m in merged_ids:
                if m == article_id:
                    continue
                mc = candidate_map.get(m)
                if not mc:
                    continue
                if _is_related_merge(cand, draft_headline, mc):
                    valid_merged_ids.append(m)
                else:
                    logger.warning(
                        "Ignoring unrelated LLM merge [%s] '%s' into [%s] '%s'",
                        m,
                        mc.title,
                        article_id,
                        cand.title,
                    )

            nkey = normalize_story_key(story_key)
            if article_id in used_ids or any(m in used_ids for m in valid_merged_ids):
                logger.info("Dedup drop (%s, same story already in this email): [%s] %s", label, article_id, cand.title)
                return None
            if nkey and nkey in used_keys:
                logger.info("Dedup drop (%s, duplicate story_key '%s'): [%s] %s", label, nkey, article_id, cand.title)
                return None
            if any(headlines_match(draft_headline, prev_h) or headlines_match(cand.title, prev_h) for prev_h in used_headlines):
                logger.info("Dedup drop (%s, duplicate headline in this email): [%s] %s", label, article_id, draft_headline)
                return None
            if not is_follow_up:
                if nkey and nkey in recent_keys:
                    logger.info(
                        "Dedup drop (%s, previously reported story_key '%s'): [%s] %s",
                        label,
                        nkey,
                        article_id,
                        cand.title,
                    )
                    return None
                matched_hist = find_matching_item([draft_headline, cand.title, story_key], recent_items)
                if matched_hist is not None:
                    logger.info(
                        "Dedup drop (%s, matches recent digest '%s'): [%s] %s",
                        label,
                        matched_hist.get("title", ""),
                        article_id,
                        draft_headline,
                    )
                    return None

            used_ids.add(article_id)
            merged_urls: list[str] = []
            for m in valid_merged_ids:
                merged_cand = candidate_map[m]
                used_ids.add(m)
                merged_urls.append(merged_cand.url)
                logger.info("Same-story merge: [%s] %s -> kept [%s]", m, merged_cand.title, article_id)
            if nkey:
                used_keys.add(nkey)
            if draft_headline:
                used_headlines.append(draft_headline)
            if cand.title:
                used_headlines.append(cand.title)
            return cand, merged_urls

        def otsuka_first(draft_article_id: int, draft_flag: bool) -> int:
            cand = candidate_map.get(draft_article_id)
            return 0 if (draft_flag or (cand is not None and cand.is_primary_company)) else 1

        # Highlights first (Otsuka first, stable LLM order otherwise), capped before regions consume ids
        verified_highlights: list[VerifiedHighlight] = []
        hl_drafts = sorted(
            llm_digest.executive_highlights,
            key=lambda d: otsuka_first(d.article_id, d.is_otsuka_priority),
        )
        for hl in hl_drafts:
            if len(verified_highlights) >= self.config.digest.max_executive_highlights:
                break
            accepted = accept(
                hl.article_id, hl.headline, hl.story_key, hl.merged_article_ids, hl.is_follow_up, "highlight"
            )
            if not accepted:
                continue
            cand, merged_urls = accepted
            tags = list(dict.fromkeys([*hl.watchlist_tags, *cand.watchlist_hits]))[:4]
            verified_highlights.append(
                VerifiedHighlight(
                    article_id=cand.id,
                    headline=hl.headline.strip(),
                    takeaway=hl.takeaway.strip(),
                    region=hl.region,
                    category=hl.category,
                    watchlist_tags=tags,
                    is_otsuka_priority=hl.is_otsuka_priority or cand.is_primary_company,
                    source_name=cand.source,
                    source_url=cand.url,
                    published_at=cand.published_at,
                    story_key=hl.story_key.strip(),
                    original_title=cand.title,
                    merged_urls=merged_urls,
                    is_follow_up=hl.is_follow_up,
                )
            )

        region_codes = [r.code for r in self.config.regions]
        verified_regions: dict[str, list[VerifiedStory]] = {code: [] for code in region_codes}

        for code in region_codes:
            draft_list = getattr(llm_digest.regions, code, []) or []
            draft_list = sorted(draft_list, key=lambda d: otsuka_first(d.article_id, d.is_otsuka_priority))
            stories: list[VerifiedStory] = []
            for st in draft_list:
                if len(stories) >= self.config.digest.max_items_per_region:
                    break
                accepted = accept(
                    st.article_id,
                    st.headline,
                    st.story_key,
                    st.merged_article_ids,
                    st.is_follow_up,
                    f"region {code}",
                )
                if not accepted:
                    continue
                cand, merged_urls = accepted
                tags = list(dict.fromkeys([*st.watchlist_tags, *cand.watchlist_hits]))[:4]
                stories.append(
                    VerifiedStory(
                        article_id=cand.id,
                        headline=st.headline.strip(),
                        summary=st.summary.strip(),
                        region=code,
                        category=st.category,
                        watchlist_tags=tags,
                        is_otsuka_priority=st.is_otsuka_priority or cand.is_primary_company,
                        source_name=cand.source,
                        source_url=cand.url,
                        published_at=cand.published_at,
                        story_key=st.story_key.strip(),
                        original_title=cand.title,
                        merged_urls=merged_urls,
                        is_follow_up=st.is_follow_up,
                    )
                )
            verified_regions[code] = stories

        return VerifiedDigest(
            digest_date_label=date_label,
            generated_at_label=generated_label,
            overview_note=llm_digest.overview_note.strip(),
            executive_highlights=verified_highlights,
            regions=verified_regions,
            model_used=model_used,
            search_grounding_used=grounding_used,
            total_candidates_reviewed=len(candidate_map),
        )

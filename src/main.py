"""CLI entry point for the Daily Global Pharma News Digest pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from src.config import load_config
from src.fetcher import fetch_all_rss_candidates
from src.gemini_service import GeminiDigestService
from src.history import HistoryStore
from src.mailer import BrevoMailer
from src.renderer import build_email_subject, render_digest_html, render_digest_text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("pharma_digest")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch, summarize, and email the Daily Global Pharma News Digest."
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to YAML configuration file (default: config.yaml).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate digest and save local HTML preview without sending email or updating history.",
    )
    parser.add_argument(
        "--output-html",
        default="output/digest_preview.html",
        help="Output path for HTML preview when --dry-run is enabled.",
    )
    parser.add_argument(
        "--skip-search",
        action="store_true",
        help="Skip Gemini Google Search Grounding supplement (use RSS feeds only).",
    )
    parser.add_argument(
        "--no-history-update",
        action="store_true",
        help="Do not write newly sent items back to data/sent_history.json.",
    )
    return parser.parse_args(argv)


def run_pipeline(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    mailer = BrevoMailer(config)

    try:
        # 1. Load cross-day deduplication history
        history = HistoryStore(
            path=config.digest.history_file,
            retention_days=config.digest.history_retention_days,
        )
        history.load()

        # 2. Fetch recent articles across all configured RSS feeds
        rss_candidates = fetch_all_rss_candidates(config, history=history)

        # 3. Run Gemini hybrid Search Grounding supplement + structured digest synthesis
        gemini = GeminiDigestService(config)
        digest = gemini.build_digest(
            rss_candidates=rss_candidates,
            history=history,
            skip_search=args.skip_search,
        )

        # 4. Render email subject, HTML, and plain-text versions
        subject = build_email_subject(digest, config)
        html_body = render_digest_html(digest, config)
        text_body = render_digest_text(digest, config)

        if args.dry_run:
            out_path = Path(args.output_html)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(html_body, encoding="utf-8")
            logger.info("DRY RUN complete. Subject: %s", subject)
            logger.info("Preview HTML written to: %s", out_path.resolve())
            return 0

        # 5. Send via Brevo Free API
        mailer.send_email(
            subject=subject,
            html_content=html_body,
            text_content=text_body,
        )

        # 6. Persist sent stories into rolling dedup history
        if not args.no_history_update:
            sent_records: list[dict[str, object]] = []
            for h in digest.executive_highlights:
                sent_records.append({
                    "url": h.source_url,
                    "title": h.headline,
                    "region": h.region,
                    "original_title": h.original_title,
                    "summary": h.takeaway,
                    "story_key": h.story_key,
                    "merged_urls": h.merged_urls,
                })
            for region_code, stories in digest.regions.items():
                for st in stories:
                    sent_records.append({
                        "url": st.source_url,
                        "title": st.headline,
                        "region": region_code,
                        "original_title": st.original_title,
                        "summary": st.summary,
                        "story_key": st.story_key,
                        "merged_urls": st.merged_urls,
                    })
            added = history.record_sent(sent_records)
            history.save()
            logger.info("History updated with %d newly sent stories.", added)

        logger.info("Daily Pharma News Digest completed successfully.")
        return 0

    except Exception as exc:
        logger.exception("Pipeline failed: %s", exc)
        if not args.dry_run:
            mailer.send_error_alert(str(exc))
        return 1


def main() -> None:
    args = parse_args()
    sys.exit(run_pipeline(args))


if __name__ == "__main__":
    main()

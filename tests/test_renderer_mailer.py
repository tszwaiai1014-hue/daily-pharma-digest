"""Unit tests for HTML/plain-text rendering and Brevo email payload construction."""

from src.config import load_config
from src.mailer import BrevoMailer
from src.models import VerifiedDigest, VerifiedHighlight, VerifiedStory
from src.renderer import build_email_subject, render_digest_html, render_digest_text


def _sample_digest() -> VerifiedDigest:
    return VerifiedDigest(
        digest_date_label="Monday, December 07, 2026",
        generated_at_label="2026-12-07 08:00 HKT",
        overview_note="Key regulatory milestones in Japan and the US.",
        executive_highlights=[
            VerifiedHighlight(
                article_id=1,
                headline="Otsuka receives PMDA approval for CNS therapy",
                takeaway="PMDA cleared Otsuka's new formulation for adult psychiatric care.",
                region="JP",
                category="Regulatory",
                watchlist_tags=["Otsuka", "CNS"],
                is_otsuka_priority=True,
                source_name="Otsuka Press Release",
                source_url="https://www.otsuka.co.jp/en/news/pmda",
                published_at="2026-12-06T22:00:00+00:00",
            )
        ],
        regions={
            "US": [],
            "JP": [
                VerifiedStory(
                    article_id=1,
                    headline="Otsuka receives PMDA approval for CNS therapy",
                    summary="Japan's PMDA approved Otsuka Pharmaceutical's new CNS formulation. Launch is expected in Q1.",
                    region="JP",
                    category="Regulatory",
                    watchlist_tags=["Otsuka", "CNS"],
                    is_otsuka_priority=True,
                    source_name="Otsuka Press Release",
                    source_url="https://www.otsuka.co.jp/en/news/pmda",
                    published_at="2026-12-06T22:00:00+00:00",
                )
            ],
            "CN": [],
            "EU": [],
            "HK": [],
        },
        model_used="gemini-4-hydrogen",
        search_grounding_used=True,
        total_candidates_reviewed=42,
    )


def test_renderer_outputs_html_and_text_with_otsuka_alert_and_quiet_regions():
    cfg = load_config("config.yaml")
    digest = _sample_digest()

    subject = build_email_subject(digest, cfg)
    html_out = render_digest_html(digest, cfg)
    text_out = render_digest_text(digest, cfg)

    assert subject.startswith("[Otsuka Alert] Daily Global Pharma News Digest")
    assert "OTSUKA PRIORITY" in html_out
    assert "https://www.otsuka.co.jp/en/news/pmda" in html_out
    assert "No major pharmaceutical updates reported in the past 24 hours." in html_out
    assert "Otsuka receives PMDA approval for CNS therapy" in text_out
    assert "https://www.otsuka.co.jp/en/news/pmda" in text_out


def test_brevo_mailer_builds_valid_payload():
    cfg = load_config("config.yaml")
    mailer = BrevoMailer(cfg)
    payload = mailer.build_payload(
        subject="Test Digest",
        html_content="<p>Hello</p>",
        text_content="Hello",
        recipient_email="chris@otsuka.com.hk",
    )
    assert payload["to"] == [{"email": "chris@otsuka.com.hk"}]
    assert payload["subject"] == "Test Digest"
    assert payload["htmlContent"] == "<p>Hello</p>"
    assert payload["textContent"] == "Hello"

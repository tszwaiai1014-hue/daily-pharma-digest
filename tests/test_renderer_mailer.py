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
    assert "bcc" not in payload
    assert payload["subject"] == "Test Digest"
    assert payload["htmlContent"] == "<p>Hello</p>"
    assert payload["textContent"] == "Hello"


def test_brevo_mailer_supports_multiple_recipients_from_config(monkeypatch, tmp_path):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(
        "email:\n"
        "  recipients:\n"
        '    - "chris@otsuka.com.hk"\n'
        '    - "wesley@otsuka.com.hk"\n'
        '    - "sara@otsuka.com.hk"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("RECIPIENT_EMAIL", "chris@otsuka.com.hk")
    cfg = load_config(cfg_file)
    mailer = BrevoMailer(cfg)
    payload = mailer.build_payload(
        subject="Test Digest",
        html_content="<p>Hello</p>",
        text_content="Hello",
    )
    assert payload["to"] == [{"email": "chris@otsuka.com.hk"}]
    assert payload["bcc"] == [
        {"email": "wesley@otsuka.com.hk"},
        {"email": "sara@otsuka.com.hk"},
    ]


def test_brevo_mailer_parses_comma_separated_recipients():
    cfg = load_config("config.yaml")
    mailer = BrevoMailer(cfg)
    payload = mailer.build_payload(
        subject="Test Digest",
        html_content="<p>Hello</p>",
        text_content="Hello",
        recipient_email="chris@otsuka.com.hk, wesley@otsuka.com.hk; alice@otsuka.com.hk, CHRIS@otsuka.com.hk",
    )
    assert payload["to"] == [{"email": "chris@otsuka.com.hk"}]
    assert payload["bcc"] == [
        {"email": "wesley@otsuka.com.hk"},
        {"email": "alice@otsuka.com.hk"},
    ]


def test_error_alert_only_notifies_primary_recipient(monkeypatch):
    monkeypatch.setenv("RECIPIENT_EMAIL", "chris@otsuka.com.hk")
    monkeypatch.setenv("BREVO_API_KEY", "test-key")
    monkeypatch.setenv("SENDER_EMAIL", "sender@example.com")
    cfg = load_config("config.yaml")
    mailer = BrevoMailer(cfg)
    captured: list[dict] = []

    def fake_send_email(**kwargs):
        captured.append(kwargs)
        return {"messageId": "mock-id"}

    monkeypatch.setattr(mailer, "send_email", fake_send_email)
    mailer.send_error_alert("Something failed")

    assert len(captured) == 1
    assert captured[0]["recipient_email"] == "chris@otsuka.com.hk"

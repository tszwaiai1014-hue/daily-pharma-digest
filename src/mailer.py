"""Brevo (formerly Sendinblue) Transactional Email v3 REST API client."""

from __future__ import annotations

import html
import logging
import time
from typing import Any

import requests

from src.config import AppConfig, parse_email_list

logger = logging.getLogger(__name__)

BREVO_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


class BrevoMailer:
    """Sends HTML + plain-text emails via Brevo Free Tier REST API (300 emails/day)."""

    def __init__(self, config: AppConfig, session: requests.Session | None = None) -> None:
        self.config = config
        self.session = session or requests.Session()

    def _get_target_recipients(
        self, recipient_email: str | list[str] | None = None
    ) -> list[str]:
        if recipient_email is not None:
            return parse_email_list(recipient_email)
        if self.config.recipient_emails:
            return list(self.config.recipient_emails)
        return parse_email_list(self.config.recipient_email)

    def _validate_credentials(self) -> None:
        if not self.config.brevo_api_key:
            raise ValueError(
                "BREVO_API_KEY is missing. Set it in GitHub Secrets or your local .env file."
            )
        if not self.config.sender_email:
            raise ValueError(
                "SENDER_EMAIL is missing. Set a verified sender email from your Brevo account."
            )
        if not self._get_target_recipients():
            raise ValueError("RECIPIENT_EMAIL is missing.")

    def build_payload(
        self,
        *,
        subject: str,
        html_content: str,
        text_content: str,
        recipient_email: str | list[str] | None = None,
    ) -> dict[str, Any]:
        targets = self._get_target_recipients(recipient_email)
        if not targets:
            raise ValueError("At least one valid recipient email is required.")
        payload: dict[str, Any] = {
            "sender": {
                "name": self.config.sender_name,
                "email": self.config.sender_email,
            },
            "to": [{"email": targets[0]}],
            "subject": subject,
            "htmlContent": html_content,
            "textContent": text_content,
        }
        if len(targets) > 1:
            payload["bcc"] = [{"email": addr} for addr in targets[1:]]
        return payload

    def send_email(
        self,
        *,
        subject: str,
        html_content: str,
        text_content: str,
        recipient_email: str | list[str] | None = None,
        max_retries: int = 3,
    ) -> dict[str, Any]:
        """Send an email via Brevo API with retry on transient 5xx / 429 failures."""
        self._validate_credentials()
        payload = self.build_payload(
            subject=subject,
            html_content=html_content,
            text_content=text_content,
            recipient_email=recipient_email,
        )
        headers = {
            "accept": "application/json",
            "api-key": self.config.brevo_api_key,
            "content-type": "application/json",
        }

        last_exc: Exception | None = None
        for attempt in range(1, max_retries + 1):
            try:
                resp = self.session.post(
                    BREVO_EMAIL_ENDPOINT,
                    json=payload,
                    headers=headers,
                    timeout=20,
                )
                if resp.status_code in (200, 201, 202):
                    data = resp.json() if resp.content else {}
                    to_list = ", ".join(item["email"] for item in payload["to"])
                    bcc_list = ", ".join(item["email"] for item in payload.get("bcc", []))
                    if bcc_list:
                        logger.info(
                            "Email sent via Brevo to %s (bcc: %s, messageId=%s).",
                            to_list,
                            bcc_list,
                            data.get("messageId", "unknown"),
                        )
                    else:
                        logger.info(
                            "Email sent via Brevo to %s (messageId=%s).",
                            to_list,
                            data.get("messageId", "unknown"),
                        )
                    return data

                if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    delay = 4 * attempt
                    logger.warning(
                        "Brevo temporary error %d (attempt %d/%d): %s. Retrying in %ds...",
                        resp.status_code,
                        attempt,
                        max_retries,
                        resp.text[:250],
                        delay,
                    )
                    time.sleep(delay)
                    continue

                raise RuntimeError(
                    f"Brevo API error {resp.status_code}: {resp.text[:400]}"
                )
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < max_retries:
                    delay = 4 * attempt
                    logger.warning(
                        "Brevo network error (attempt %d/%d): %s. Retrying in %ds...",
                        attempt,
                        max_retries,
                        exc,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                raise

        assert last_exc is not None
        raise last_exc

    def send_error_alert(self, error_message: str) -> None:
        """Best-effort failure notification email so broken runs are never silent."""
        if not self.config.email.send_error_alerts:
            return
        targets = self._get_target_recipients()
        if not (self.config.brevo_api_key and self.config.sender_email and targets):
            logger.warning("Skipping error alert email because Brevo credentials are incomplete.")
            return

        subject = f"[Action Needed] {self.config.digest.title} Failed"
        text_body = (
            f"The automated {self.config.digest.title} run encountered an error:\n\n"
            f"{error_message}\n\n"
            "Please check the GitHub Actions workflow logs for full details."
        )
        html_body = (
            f"<html><body style='font-family:Segoe UI,Arial,sans-serif;color:#0f172a;'>"
            f"<h3 style='color:#be123c;'>Daily Pharma Digest Run Failed</h3>"
            f"<p>The scheduled run encountered an unrecoverable error:</p>"
            f"<pre style='background:#f8fafc;border:1px solid #e2e8f0;padding:12px;border-radius:4px;"
            f"white-space:pre-wrap;'>{html.escape(error_message)}</pre>"
            f"<p style='font-size:12px;color:#64748b;'>Please check your GitHub Actions run logs for details.</p>"
            f"</body></html>"
        )
        try:
            self.send_email(
                subject=subject,
                html_content=html_body,
                text_content=text_body,
                recipient_email=targets[0],
                max_retries=2,
            )
        except Exception as exc:
            logger.error("Failed to send error alert email: %s", exc)

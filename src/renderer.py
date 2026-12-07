"""Outlook-compatible HTML and plain-text email renderer for the Daily Pharma News Digest."""

from __future__ import annotations

import html
from datetime import datetime
from zoneinfo import ZoneInfo

from src.config import AppConfig, RegionConfig
from src.models import VerifiedDigest, VerifiedHighlight, VerifiedStory

CATEGORY_STYLES: dict[str, tuple[str, str]] = {
    "Regulatory": ("#e0f2fe", "#0369a1"),
    "Clinical Trial": ("#dcfce7", "#15803d"),
    "M&A / BD": ("#f3e8ff", "#7e22ce"),
    "Press Release": ("#fef3c7", "#b45309"),
    "Pricing & Policy": ("#ffe4e6", "#be123c"),
    "Corporate": ("#f1f5f9", "#334155"),
}


def _esc(value: str) -> str:
    return html.escape(value or "", quote=True)


def _format_pub_time(iso_str: str, tz_name: str) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        local_dt = dt.astimezone(ZoneInfo(tz_name))
        return local_dt.strftime("%b %d, %H:%M HKT")
    except Exception:
        return iso_str[:16]


def _render_badge(label: str, bg: str, fg: str) -> str:
    return (
        f'<span style="display:inline-block;padding:2px 8px;margin-right:6px;margin-bottom:4px;'
        f'border-radius:3px;background-color:{bg};color:{fg};font-size:11px;font-weight:600;'
        f'font-family:Segoe UI,Arial,Helvetica,sans-serif;letter-spacing:0.2px;">{_esc(label)}</span>'
    )


def _render_tags_row(
    *,
    category: str,
    region: str | None,
    watchlist_tags: list[str],
    is_otsuka_priority: bool,
) -> str:
    badges: list[str] = []
    if is_otsuka_priority:
        badges.append(_render_badge("★ OTSUKA PRIORITY", "#004b93", "#ffffff"))
    if region:
        badges.append(_render_badge(region, "#1e293b", "#ffffff"))
    cat_bg, cat_fg = CATEGORY_STYLES.get(category, ("#f1f5f9", "#334155"))
    badges.append(_render_badge(category, cat_bg, cat_fg))
    for tag in watchlist_tags[:3]:
        if tag.lower() == "otsuka" and is_otsuka_priority:
            continue
        badges.append(_render_badge(tag, "#eff6ff", "#1d4ed8"))
    return "".join(badges)


def _render_highlight_card(item: VerifiedHighlight, tz_name: str) -> str:
    border_color = "#004b93" if item.is_otsuka_priority else "#cbd5e1"
    bg_color = "#f0f7ff" if item.is_otsuka_priority else "#f8fafc"
    badges = _render_tags_row(
        category=item.category,
        region=item.region,
        watchlist_tags=item.watchlist_tags,
        is_otsuka_priority=item.is_otsuka_priority,
    )
    pub_label = _format_pub_time(item.published_at, tz_name)
    meta_suffix = f" &middot; {_esc(pub_label)}" if pub_label else ""

    return f"""
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:12px;border-left:4px solid {border_color};background-color:{bg_color};border-radius:4px;">
      <tr>
        <td style="padding:12px 14px;">
          <div style="margin-bottom:6px;">{badges}</div>
          <div style="font-size:15px;font-weight:700;line-height:1.35;color:#0f172a;margin-bottom:6px;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            <a href="{_esc(item.source_url)}" target="_blank" rel="noopener noreferrer" style="color:#0f172a;text-decoration:none;">{_esc(item.headline)}</a>
          </div>
          <div style="font-size:13.5px;line-height:1.5;color:#334155;margin-bottom:8px;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            {_esc(item.takeaway)}
          </div>
          <div style="font-size:12px;color:#64748b;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            Source: <a href="{_esc(item.source_url)}" target="_blank" rel="noopener noreferrer" style="color:#0369a1;font-weight:600;text-decoration:underline;">{_esc(item.source_name)} &rarr;</a>{meta_suffix}
          </div>
        </td>
      </tr>
    </table>
    """


def _render_story_item(item: VerifiedStory, tz_name: str) -> str:
    border_left = "4px solid #004b93" if item.is_otsuka_priority else "1px solid #e2e8f0"
    bg_color = "#f0f7ff" if item.is_otsuka_priority else "#ffffff"
    badges = _render_tags_row(
        category=item.category,
        region=None,
        watchlist_tags=item.watchlist_tags,
        is_otsuka_priority=item.is_otsuka_priority,
    )
    pub_label = _format_pub_time(item.published_at, tz_name)
    meta_suffix = f" &middot; {_esc(pub_label)}" if pub_label else ""

    return f"""
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:12px;border:1px solid #e2e8f0;border-left:{border_left};background-color:{bg_color};border-radius:4px;">
      <tr>
        <td style="padding:12px 14px;">
          <div style="margin-bottom:6px;">{badges}</div>
          <div style="font-size:15px;font-weight:700;line-height:1.35;color:#0f172a;margin-bottom:6px;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            <a href="{_esc(item.source_url)}" target="_blank" rel="noopener noreferrer" style="color:#0f172a;text-decoration:none;">{_esc(item.headline)}</a>
          </div>
          <div style="font-size:13.5px;line-height:1.55;color:#334155;margin-bottom:8px;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            {_esc(item.summary)}
          </div>
          <div style="font-size:12px;color:#64748b;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            Source: <a href="{_esc(item.source_url)}" target="_blank" rel="noopener noreferrer" style="color:#0369a1;font-weight:600;text-decoration:underline;">{_esc(item.source_name)} &rarr;</a>{meta_suffix}
          </div>
        </td>
      </tr>
    </table>
    """


def _render_region_section(region: RegionConfig, stories: list[VerifiedStory], tz_name: str) -> str:
    if stories:
        body_html = "".join(_render_story_item(s, tz_name) for s in stories)
        count_badge = f"({len(stories)})"
    else:
        body_html = """
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f8fafc;border:1px dashed #cbd5e1;border-radius:4px;">
          <tr>
            <td style="padding:12px 14px;font-size:13px;color:#64748b;font-style:italic;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
              No major pharmaceutical updates reported in the past 24 hours.
            </td>
          </tr>
        </table>
        """
        count_badge = "(0)"

    return f"""
    <div id="region-{_esc(region.code)}" style="margin-top:24px;">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:12px;border-bottom:2px solid #0f2b46;">
        <tr>
          <td style="padding-bottom:6px;font-size:17px;font-weight:700;color:#0f2b46;font-family:Segoe UI,Arial,Helvetica,sans-serif;">
            {_esc(region.flag)} {_esc(region.name)} <span style="font-size:13px;font-weight:400;color:#64748b;">{count_badge}</span>
          </td>
        </tr>
      </table>
      {body_html}
    </div>
    """


def build_email_subject(digest: VerifiedDigest, config: AppConfig) -> str:
    """Create a concise, scannable email subject line."""
    has_otsuka = any(h.is_otsuka_priority for h in digest.executive_highlights) or any(
        s.is_otsuka_priority for stories in digest.regions.values() for s in stories
    )
    prefix = "[Otsuka Alert] " if has_otsuka else ""
    return f"{prefix}{config.digest.title} — {digest.digest_date_label}"


def render_digest_html(digest: VerifiedDigest, config: AppConfig) -> str:
    """Render an Outlook-friendly, responsive HTML newsletter."""
    tz_name = config.digest.timezone
    total_stories = sum(len(v) for v in digest.regions.values())

    jump_links = " &nbsp;&bull;&nbsp; ".join(
        f'<a href="#region-{_esc(r.code)}" style="color:#0369a1;text-decoration:none;font-weight:600;">{_esc(r.flag)} {_esc(r.name)} ({len(digest.regions.get(r.code, []))})</a>'
        for r in config.regions
    )

    if digest.executive_highlights:
        highlights_html = "".join(
            _render_highlight_card(h, tz_name) for h in digest.executive_highlights
        )
    else:
        highlights_html = (
            '<div style="padding:12px 14px;background-color:#f8fafc;border:1px dashed #cbd5e1;'
            'border-radius:4px;font-size:13px;color:#64748b;font-style:italic;'
            'font-family:Segoe UI,Arial,Helvetica,sans-serif;">'
            "No major global headline highlights detected in the past 24 hours.</div>"
        )

    regions_html = "".join(
        _render_region_section(r, digest.regions.get(r.code, []), tz_name)
        for r in config.regions
    )

    grounding_label = "RSS + Google Search Grounding" if digest.search_grounding_used else "Curated RSS Feeds"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{_esc(config.digest.title)}</title>
</head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:Segoe UI,Arial,Helvetica,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f1f5f9;padding:20px 10px;">
    <tr>
      <td align="center">
        <table role="presentation" width="680" cellpadding="0" cellspacing="0" border="0" style="max-width:680px;width:100%;background-color:#ffffff;border-radius:8px;overflow:hidden;border:1px solid #e2e8f0;">
          <!-- Header Banner -->
          <tr>
            <td style="background-color:#0f2b46;padding:24px 28px;color:#ffffff;">
              <div style="font-size:11px;text-transform:uppercase;letter-spacing:1.2px;color:#93c5fd;font-weight:700;margin-bottom:6px;">
                Global Pharmaceutical Intelligence
              </div>
              <div style="font-size:22px;font-weight:700;line-height:1.25;margin-bottom:6px;">
                {_esc(config.digest.title)}
              </div>
              <div style="font-size:13px;color:#cbd5e1;">
                {_esc(digest.digest_date_label)} &nbsp;|&nbsp; {total_stories} curated updates across 5 regions
              </div>
            </td>
          </tr>

          <!-- Overview & Quick Navigation -->
          <tr>
            <td style="padding:20px 28px 14px 28px;background-color:#f8fafc;border-bottom:1px solid #e2e8f0;">
              <div style="font-size:14px;line-height:1.55;color:#1e293b;margin-bottom:12px;">
                <strong>Daily Pulse:</strong> {_esc(digest.overview_note)}
              </div>
              <div style="font-size:12.5px;line-height:1.7;">
                {jump_links}
              </div>
            </td>
          </tr>

          <!-- Main Content -->
          <tr>
            <td style="padding:22px 28px;">
              <!-- Executive Summary & Watchlist Highlights -->
              <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-bottom:12px;border-bottom:2px solid #004b93;">
                <tr>
                  <td style="padding-bottom:6px;font-size:17px;font-weight:700;color:#004b93;">
                    Executive Summary &amp; Watchlist Highlights
                  </td>
                </tr>
              </table>
              {highlights_html}

              <!-- Regional Breakdown -->
              {regions_html}
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="background-color:#f8fafc;border-top:1px solid #e2e8f0;padding:16px 28px;font-size:11.5px;line-height:1.6;color:#64748b;">
              <div>
                Generated at {_esc(digest.generated_at_label)} &middot; Source mode: {_esc(grounding_label)} &middot; Model: {_esc(digest.model_used or "N/A")} &middot; Candidates reviewed: {digest.total_candidates_reviewed}
              </div>
              <div style="margin-top:4px;">
                Every link points directly to a verified publisher source from the past 24&ndash;36 hours. Edit <code>config.yaml</code> in your repository anytime to customize watchlist companies, therapeutic areas, or news feeds.
              </div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def render_digest_text(digest: VerifiedDigest, config: AppConfig) -> str:
    """Render a clean plain-text fallback version of the digest."""
    lines: list[str] = [
        f"{config.digest.title} — {digest.digest_date_label}",
        "=" * 72,
        f"Daily Pulse: {digest.overview_note}",
        "",
        "EXECUTIVE SUMMARY & WATCHLIST HIGHLIGHTS",
        "-" * 42,
    ]

    if digest.executive_highlights:
        for i, h in enumerate(digest.executive_highlights, start=1):
            star = "[OTSUKA PRIORITY] " if h.is_otsuka_priority else ""
            lines.append(f"{i}. {star}[{h.region} | {h.category}] {h.headline}")
            lines.append(f"   {h.takeaway}")
            lines.append(f"   Source ({h.source_name}): {h.source_url}")
            lines.append("")
    else:
        lines.append("No major global headline highlights detected in the past 24 hours.\n")

    for region in config.regions:
        stories = digest.regions.get(region.code, [])
        lines.append(f"{region.name.upper()} ({len(stories)})")
        lines.append("-" * 42)
        if not stories:
            lines.append("No major pharmaceutical updates reported in the past 24 hours.\n")
            continue
        for i, st in enumerate(stories, start=1):
            star = "[OTSUKA PRIORITY] " if st.is_otsuka_priority else ""
            tags = f" ({', '.join(st.watchlist_tags)})" if st.watchlist_tags else ""
            lines.append(f"{i}. {star}[{st.category}] {st.headline}{tags}")
            lines.append(f"   {st.summary}")
            lines.append(f"   Source ({st.source_name}): {st.source_url}")
            lines.append("")

    lines.append(
        f"Generated at {digest.generated_at_label} | Model: {digest.model_used} | "
        f"Candidates reviewed: {digest.total_candidates_reviewed}"
    )
    return "\n".join(lines)

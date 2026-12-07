#!/usr/bin/env python3
"""
Post outputs/weekly_slack_brief.md to a Slack channel via Incoming Webhook.

Reads SLACK_WEBHOOK_URL from environment or local .env file.
Converts Markdown sections into Slack Block Kit blocks for clean scannability.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HST_TZ = ZoneInfo("Pacific/Honolulu")

try:
    from scripts.common import (
        http_json_request,
        load_env_var,
        sanitize_slack_text,
        validate_slack_webhook_url,
    )
except ImportError:
    from common import (
        http_json_request,
        load_env_var,
        sanitize_slack_text,
        validate_slack_webhook_url,
    )


DEFAULT_GITHUB_REPO_URL = "https://github.com/rafaelcbmunoz-sudo/uhero-dod-intel"
MAX_SLACK_BLOCKS = 50


def load_webhook_url(repo_root: Path) -> str:
    """Load SLACK_WEBHOOK_URL from environment or .env file."""
    return load_env_var(repo_root, "SLACK_WEBHOOK_URL")


def _convert_inline_mrkdwn(text: str) -> str:
    """Convert inline Markdown formatting to Slack mrkdwn and neutralize mass mentions."""
    text = sanitize_slack_text(text)
    text = re.sub(r"\[\[([^\]]+)\]\((https?://[^\)]+)\)\]", r"(<\2|\1>)", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\)]+)\)", r"<\2|\1>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"«B»\1«/B»", text)
    text = re.sub(r"^\*\s+", "• ", text)
    text = re.sub(r"\*([^*\n]+)\*", r"_\1_", text)
    text = text.replace("«B»", "*").replace("«/B»", "*")
    return text


def build_slack_payload(md: str) -> dict:
    """Convert markdown brief into Slack Block Kit payload + text fallback."""
    lines = [line.rstrip() for line in md.splitlines()]
    blocks: list[dict] = []
    fallback_lines: list[str] = []

    current_lines: list[str] = []

    def flush_section():
        if not current_lines:
            return
        # Slack section text max length is 3000 chars; split cleanly on line boundaries
        chunk: list[str] = []
        chunk_len = 0
        for item in current_lines:
            item_len = len(item) + (1 if chunk else 0)
            if chunk and chunk_len + item_len > 2900:
                blocks.append({
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": "\n".join(chunk)},
                })
                chunk = [item[:2900]]
                chunk_len = len(chunk[0])
            else:
                chunk.append(item[:2900])
                chunk_len += item_len
        if chunk:
            blocks.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": "\n".join(chunk)},
            })
        current_lines.clear()

    for line in lines:
        stripped = line.strip()

        if not stripped:
            continue

        # Horizontal rule -> divider
        if stripped in {"---", "***", "___"}:
            flush_section()
            blocks.append({"type": "divider"})
            fallback_lines.append("")
            continue

        # Top H1 title -> Block Kit Header
        h1 = re.match(r"^#\s+(.*)$", stripped)
        if h1:
            flush_section()
            title_text = re.sub(r"[*_`]", "", h1.group(1)).strip()
            blocks.append({
                "type": "header",
                "text": {"type": "plain_text", "text": title_text[:150], "emoji": True},
            })
            fallback_lines.append(f"*{title_text}*")
            continue

        # Subheadings -> start new cleanly spaced section
        h_sub = re.match(r"^#{2,6}\s+(.*)$", stripped)
        if h_sub:
            flush_section()
            heading = _convert_inline_mrkdwn(h_sub.group(1).strip()).strip("*")
            current_lines.append(f"*{heading}*")
            fallback_lines.append(f"*{heading}*")
            continue

        # Italic footnote lines at end -> context block
        if stripped.startswith("*") and stripped.endswith("*") and not stripped.startswith("**"):
            flush_section()
            converted = _convert_inline_mrkdwn(stripped)
            blocks.append({
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": converted[:2900]}],
            })
            fallback_lines.append(converted)
            continue

        converted = _convert_inline_mrkdwn(stripped)
        current_lines.append(converted)
        fallback_lines.append(converted)

    flush_section()

    if len(blocks) > MAX_SLACK_BLOCKS:
        has_footer = blocks[-1].get("type") == "context"
        if has_footer:
            footer = blocks[-1]
            body = blocks[: MAX_SLACK_BLOCKS - 2]
            notice = {
                "type": "section",
                "text": {"type": "mrkdwn", "text": "_(Truncated to fit Slack 50-block limit; see Detailed Breakdown for full details.)_"},
            }
            blocks = body + [notice, footer]
        else:
            blocks = blocks[: MAX_SLACK_BLOCKS - 1] + [{
                "type": "section",
                "text": {"type": "mrkdwn", "text": "_(Truncated to fit Slack 50-block limit.)_"},
            }]

    return {
        "text": "\n".join(fallback_lines),
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
    }


def post_to_slack(webhook_url: str, payload_dict: dict) -> tuple[int, str]:
    """Validate Slack webhook URL and send Block Kit payload with retries."""
    validated_url = validate_slack_webhook_url(webhook_url)
    status, body = http_json_request(
        validated_url,
        method="POST",
        payload=payload_dict,
        timeout=20,
    )
    return status, body if isinstance(body, str) else json.dumps(body)


def main():
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Post UHERO DoD brief to Slack.")
    parser.add_argument(
        "--file",
        default=str(repo_root / "outputs" / "weekly_slack_brief.md"),
        help="Path to markdown brief (default: outputs/weekly_slack_brief.md)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print JSON payload without posting",
    )
    parser.add_argument(
        "--force-post",
        action="store_true",
        help="Allow live Slack posting on non-Monday days (HST)",
    )
    args = parser.parse_args()

    brief_path = Path(args.file)
    if not brief_path.exists():
        print(f"Error: Brief not found at {brief_path}", file=sys.stderr)
        sys.exit(1)

    payload = build_slack_payload(brief_path.read_text(encoding="utf-8"))

    if args.dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    now_hst = datetime.now(HST_TZ)
    if now_hst.weekday() != 0 and not args.force_post:
        print(
            f"Error: Refusing to post to Slack on {now_hst.strftime('%A')} (HST); "
            "scheduled live posts run Mondays only. Pass --force-post to override.",
            file=sys.stderr,
        )
        sys.exit(1)

    webhook_url = load_webhook_url(repo_root)
    if not webhook_url:
        print("Error: SLACK_WEBHOOK_URL not found in env or .env file.", file=sys.stderr)
        sys.exit(1)

    status, body = post_to_slack(webhook_url, payload)
    print(f"Slack POST status: {status} ({body})")


if __name__ == "__main__":
    main()

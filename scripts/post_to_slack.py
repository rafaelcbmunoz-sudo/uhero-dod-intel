#!/usr/bin/env python3
"""
Post outputs/weekly_slack_brief.md to a Slack channel via Incoming Webhook.

Reads SLACK_WEBHOOK_URL from environment or local .env file.
Converts Markdown sections into Slack Block Kit blocks for clean scannability.
"""

import argparse
import json
import os
import re
import ssl
import sys
from pathlib import Path
from urllib.request import Request, urlopen

try:
    import certifi
    SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL_CTX = ssl.create_default_context()


def load_webhook_url(repo_root: Path) -> str:
    """Load SLACK_WEBHOOK_URL from environment or .env file."""
    url = os.environ.get("SLACK_WEBHOOK_URL", "").strip()
    if url:
        return url
    env_path = repo_root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "SLACK_WEBHOOK_URL":
                return v.strip().strip('"').strip("'")
    return ""


def _convert_inline_mrkdwn(text: str) -> str:
    """Convert inline Markdown formatting to Slack mrkdwn."""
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
        body = "\n".join(current_lines).strip()
        if body:
            # Slack section text max length is 3000 chars
            blocks.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": body[:3000]},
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
                "elements": [{"type": "mrkdwn", "text": converted}],
            })
            fallback_lines.append(converted)
            continue

        converted = _convert_inline_mrkdwn(stripped)
        current_lines.append(converted)
        fallback_lines.append(converted)

    flush_section()

    return {
        "text": "\n".join(fallback_lines),
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
    }


def post_to_slack(webhook_url: str, payload_dict: dict) -> tuple[int, str]:
    """Send Block Kit payload to Slack Incoming Webhook."""
    payload = json.dumps(payload_dict).encode("utf-8")
    req = Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=20, context=SSL_CTX) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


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
    args = parser.parse_args()

    brief_path = Path(args.file)
    if not brief_path.exists():
        print(f"Error: Brief not found at {brief_path}", file=sys.stderr)
        sys.exit(1)

    payload = build_slack_payload(brief_path.read_text(encoding="utf-8"))

    if args.dry_run:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return

    webhook_url = load_webhook_url(repo_root)
    if not webhook_url:
        print("Error: SLACK_WEBHOOK_URL not found in env or .env file.", file=sys.stderr)
        sys.exit(1)

    status, body = post_to_slack(webhook_url, payload)
    print(f"Slack POST status: {status} ({body})")


if __name__ == "__main__":
    main()

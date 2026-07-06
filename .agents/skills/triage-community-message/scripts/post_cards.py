#!/usr/bin/env python3
"""Post prepared community mention cards to Slack."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SLACK_API = "https://slack.com/api"


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def slack_request(token: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload).encode()
    request = urllib.request.Request(
        f"{SLACK_API}/{method}",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    while True:
        try:
            with urllib.request.urlopen(request) as response:
                result = json.loads(response.read().decode())
                if not result.get("ok"):
                    raise RuntimeError(f"{method} failed: {result.get('error', result)}")
                return result
        except urllib.error.HTTPError as error:
            if error.code == 429:
                retry_after = int(error.headers.get("Retry-After", "5"))
                time.sleep(retry_after)
                continue
            body = error.read().decode(errors="replace")
            raise RuntimeError(f"{method} HTTP {error.code}: {body}") from error


def truncate(text: str, limit: int, max_lines: int | None = None) -> str:
    lines = text.splitlines()
    if max_lines is not None and len(lines) > max_lines:
        text = "\n".join(lines[:max_lines]) + "…"
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


def quote(text: str) -> str:
    body = truncate(text or "_No text content_", 600, 6)
    return "\n".join(f">{line}" for line in body.splitlines())


def format_time(ts: str | None) -> str:
    try:
        dt = datetime.fromtimestamp(float(ts or "0"), tz=timezone.utc)
    except ValueError:
        return "source message →"
    return dt.strftime("%b %-d, %-I:%M %p UTC →")


def issue_text(issues: Any) -> str:
    # The agent may supply a list of issue links, or the literal string
    # "none found". Guard against the string case so we never iterate over it
    # character by character.
    if isinstance(issues, str):
        text = issues.strip()
        if not text or text.lower() == "none found":
            return "none found"
        return f"• {text}"
    if not issues:
        return "none found"
    return "\n".join(f"• {issue}" for issue in issues)


def build_blocks(card: dict[str, Any]) -> list[dict[str, Any]]:
    permalink = card.get("canonical_permalink") or card.get("source_permalink") or ""
    channel_name = card.get("channel_name") or card.get("source_channel") or "unknown-channel"
    author = card.get("author_display_name") or card.get("author_username") or card.get("author_user_id") or "unknown author"
    timestamp = format_time(card.get("canonical_ts") or card.get("first_ts"))
    draft = card.get("suggested_reply") or ""
    best_people = card.get("display_name") or "unknown"

    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*#{channel_name}* · *{author}* · <{permalink}|{timestamp}>",
            },
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": quote(card.get("text", ""))}},
        {"type": "section", "text": {"type": "mrkdwn", "text": "*Suggested reply* ✅"}},
        {
            "type": "rich_text",
            "elements": [
                {
                    "type": "rich_text_preformatted",
                    "elements": [{"type": "text", "text": draft}],
                }
            ],
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*GitHub issues*\n{issue_text(card.get('github_issues', []))}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Best people to answer*\n{best_people}"}},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Source: {permalink}",
                }
            ],
        },
    ]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cards", type=Path, help="JSON file with a cards array or items already enriched as cards")
    parser.add_argument("--channel", required=True, help="Destination Slack channel ID")
    parser.add_argument("--overflow-count", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    token = os.environ.get("BUZZ_SLACK_TOKEN")
    if not token and not args.dry_run:
        print("BUZZ_SLACK_TOKEN is not set", file=sys.stderr)
        return 2

    data = load_json(args.cards)
    cards = data.get("cards") or data.get("items") or []
    posted = 0
    for card in cards:
        blocks = build_blocks(card)
        payload = {
            "channel": args.channel,
            "text": f"Community mention: #{card.get('channel_name', 'unknown-channel')} {card.get('canonical_permalink', '')}",
            "blocks": blocks,
            "username": "Community mention • Buzz",
            "unfurl_links": False,
            "unfurl_media": False,
        }
        if args.dry_run:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            slack_request(token or "", "chat.postMessage", payload)
        posted += 1

    overflow_count = args.overflow_count or int(data.get("overflow_count", 0) or 0)
    if overflow_count > 0:
        payload = {
            "channel": args.channel,
            "text": f"+{overflow_count} more unanswered community messages were eligible this run but were capped. They may appear in a later run if still unanswered and inside the lookback window.",
            "username": "Community mention • Buzz",
            "unfurl_links": False,
            "unfurl_media": False,
        }
        if args.dry_run:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            slack_request(token or "", "chat.postMessage", payload)

    print(f"posted={posted} overflow={overflow_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

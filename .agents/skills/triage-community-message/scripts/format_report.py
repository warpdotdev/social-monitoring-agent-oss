#!/usr/bin/env python3
"""Format unanswered community Slack messages as a Markdown review report."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    with path.open() as f:
        return json.load(f)


def slack_ts_to_datetime(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromtimestamp(float(ts), tz=timezone.utc)
    except ValueError:
        return None


def truncate(text: str, limit: int = 700) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def quote(text: str) -> str:
    if not text:
        return "> _No text content_"
    return "\n".join(f"> {line}" for line in truncate(text).splitlines())


def summarize(text: str, limit: int = 80) -> str:
    text = truncate(text, limit)
    return text or "Untitled message"


def format_item(index: int, item: dict[str, Any]) -> str:
    message = item.get("message", {})
    posted_at = slack_ts_to_datetime(message.get("ts"))
    posted = posted_at.strftime("%Y-%m-%d %H:%M UTC") if posted_at else message.get("ts", "unknown")
    channel_name = item.get("channel_name") or item.get("channel_id")
    title = summarize(message.get("text", ""))
    link = item.get("permalink") or "_No permalink available_"
    reply_count = len(item.get("replies", []))

    return "\n".join(
        [
            f"## {index}. #{channel_name} — {title}",
            "",
            f"Author: `{message.get('user', 'unknown')}`",
            f"Posted: {posted}",
            f"Thread replies: {reply_count}",
            f"Link: {link}",
            "",
            "Message:",
            quote(message.get("text", "")),
            "",
            "Suggested reply:",
            "_Draft this using draft-brand-reply guidance._",
            "",
            "Codeowner:",
            "_Look up the code owner from your repository's CODEOWNERS file._",
            "",
        ]
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    data = load_json(args.input)
    hours = data.get("hours", 24)

    lines = [
        f"# Community Slack Reply Review — last {hours:g} hours",
        "",
        f"Scanned {data.get('channel_count', 0)} channels and {data.get('message_count', 0)} top-level messages.",
        f"Found {data.get('unanswered_count', 0)} messages without maintainer replies.",
        "",
    ]

    messages = data.get("messages", [])
    if not messages:
        lines.append("No unanswered messages found.")
    else:
        for index, item in enumerate(messages, start=1):
            lines.append(format_item(index, item))

    output = "\n".join(lines).rstrip() + "\n"
    if args.output:
        args.output.write_text(output)
    else:
        print(output, end="")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

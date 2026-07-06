#!/usr/bin/env python3
"""Prepare unanswered community Slack messages for the scheduled feed."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def message_ts(item: dict[str, Any]) -> float:
    try:
        return float(item.get("message", {}).get("ts") or 0)
    except (TypeError, ValueError):
        return 0.0


def compact_text(text: str) -> str:
    return " ".join((text or "").split())


def build_group(items: list[dict[str, Any]]) -> dict[str, Any]:
    first = items[0]
    message = first.get("message", {})
    texts = [compact_text(item.get("message", {}).get("text", "")) for item in items]
    texts = [text for text in texts if text]
    canonical = first
    for item in items:
        if item.get("replies"):
            canonical = item
            break

    return {
        "channel_id": first.get("channel_id"),
        "channel_name": first.get("channel_name"),
        "channel_description": first.get("channel_description", ""),
        "author_user_id": message.get("user"),
        "author_username": message.get("username"),
        "first_ts": message.get("ts"),
        "latest_ts": items[-1].get("message", {}).get("ts"),
        "canonical_permalink": canonical.get("permalink"),
        "canonical_ts": canonical.get("message", {}).get("ts"),
        "message_count": len(items),
        "text": "\n\n".join(texts),
        "items": items,
    }


def group_messages(items: list[dict[str, Any]], burst_minutes: float) -> list[dict[str, Any]]:
    sorted_items = sorted(items, key=message_ts)
    groups: list[list[dict[str, Any]]] = []

    for item in sorted_items:
        if not groups:
            groups.append([item])
            continue

        previous = groups[-1][-1]
        same_channel = item.get("channel_id") == previous.get("channel_id")
        same_author = item.get("message", {}).get("user") == previous.get("message", {}).get("user")
        close_enough = message_ts(item) - message_ts(previous) <= burst_minutes * 60
        if same_channel and same_author and close_enough:
            groups[-1].append(item)
        else:
            groups.append([item])

    return [build_group(group) for group in groups]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--min-age-minutes", type=float, default=20)
    parser.add_argument("--burst-minutes", type=float, default=10)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    data = load_json(args.input)
    now = time.time()
    max_ts = now - (args.min_age_minutes * 60)
    eligible = [item for item in data.get("messages", []) if message_ts(item) <= max_ts]
    groups = group_messages(eligible, args.burst_minutes)
    limited = groups[: args.limit]

    result = {
        "generated_at": data.get("generated_at"),
        "oldest": data.get("oldest"),
        "latest": data.get("latest"),
        "hours": data.get("hours"),
        "source_message_count": data.get("message_count", 0),
        "unanswered_count": data.get("unanswered_count", 0),
        "eligible_group_count": len(groups),
        "overflow_count": max(0, len(groups) - len(limited)),
        "items": limited,
    }

    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)

    print(f"prepare: eligible={len(groups)} capped={len(limited)} overflow={max(0, len(groups) - len(limited))}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

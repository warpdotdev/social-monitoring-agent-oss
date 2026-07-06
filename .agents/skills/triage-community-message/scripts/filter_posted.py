#!/usr/bin/env python3
"""Remove community feed items that were already posted to the destination Slack channel."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


SLACK_API = "https://slack.com/api"

# A Slack permalink uniquely identifies a message by its
# `/archives/<channel>/p<timestamp>` path. We match on this path rather than the
# full URL because Slack HTML-escapes `&` (and `<`/`>`) in stored message text
# (e.g. `&cid=` becomes `&amp;cid=`), which breaks naive substring matching on
# permalinks that carry query parameters.
PERMALINK_KEY_RE = re.compile(r"/archives/[A-Za-z0-9]+/p\d+")


def permalink_key(text: str) -> str | None:
    match = PERMALINK_KEY_RE.search(text or "")
    return match.group(0) if match else None


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def slack_request(token: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = urllib.parse.urlencode(payload).encode()
    request = urllib.request.Request(
        f"{SLACK_API}/{method}",
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-www-form-urlencoded",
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


def fetch_history_text(token: str, channel_id: str, hours: float) -> str:
    oldest = time.time() - (hours * 60 * 60)
    messages: list[str] = []
    cursor = ""
    while True:
        payload: dict[str, Any] = {
            "channel": channel_id,
            "oldest": f"{oldest:.6f}",
            "limit": 200,
            "inclusive": True,
        }
        if cursor:
            payload["cursor"] = cursor
        result = slack_request(token, "conversations.history", payload)
        for message in result.get("messages", []):
            messages.append(message.get("text", ""))
            for block in message.get("blocks", []):
                text = block.get("text", {}) if isinstance(block, dict) else {}
                if isinstance(text, dict):
                    messages.append(text.get("text", ""))
        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return "\n".join(messages)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--channel", required=True, help="Destination Slack channel ID")
    parser.add_argument("--history-hours", type=float, default=72)
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    token = os.environ.get("BUZZ_SLACK_TOKEN")
    if not token:
        print("BUZZ_SLACK_TOKEN is not set", file=sys.stderr)
        return 2

    data = load_json(args.input)
    history_text = fetch_history_text(token, args.channel, args.history_hours)
    history_keys = set(PERMALINK_KEY_RE.findall(history_text))
    new_items = []
    skipped = 0
    for item in data.get("items", []):
        permalink = item.get("canonical_permalink") or ""
        key = permalink_key(permalink)
        already_posted = (key is not None and key in history_keys) or (
            permalink and permalink in history_text
        )
        if already_posted:
            skipped += 1
            continue
        new_items.append(item)

    result = dict(data)
    result["items"] = new_items
    result["dedup_skipped_count"] = skipped
    result["post_count"] = len(new_items)

    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n", encoding="utf-8")
    else:
        print(output)

    print(f"filter_posted: input={len(data.get('items', []))} new={len(new_items)} dedup_skipped={skipped}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

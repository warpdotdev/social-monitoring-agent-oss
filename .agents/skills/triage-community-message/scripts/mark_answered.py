#!/usr/bin/env python3
"""Add a ✅ reaction to destination cards whose source message got a maintainer reply."""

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
from typing import Any


SLACK_API = "https://slack.com/api"

# Matches the canonical `/archives/<channel>/p<timestamp>` permalink path (see
# filter_posted.py for why we match the path rather than the full URL).
PERMALINK_KEY_RE = re.compile(r"/archives/([A-Za-z0-9]+)/p(\d+)")
THREAD_TS_RE = re.compile(r"thread_ts=(\d+\.\d+)")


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


def fetch_history(token: str, channel_id: str, hours: float) -> list[dict[str, Any]]:
    oldest = time.time() - (hours * 60 * 60)
    messages: list[dict[str, Any]] = []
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
        messages.extend(result.get("messages", []))
        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return messages


def message_text(message: dict[str, Any]) -> str:
    parts = [message.get("text", "")]
    for block in message.get("blocks", []):
        text = block.get("text", {}) if isinstance(block, dict) else {}
        if isinstance(text, dict):
            parts.append(text.get("text", ""))
    return "\n".join(parts)


def source_location(text: str) -> tuple[str, str] | None:
    """Return (source_channel, thread_ts) for the card's canonical permalink."""
    match = PERMALINK_KEY_RE.search(text)
    if not match:
        return None
    channel, raw_ts = match.groups()
    ts = f"{raw_ts[:-6]}.{raw_ts[-6:]}"
    thread = THREAD_TS_RE.search(text)
    return channel, thread.group(1) if thread else ts


def maintainer_ids(token: str, domains: set[str]) -> set[str]:
    maintainers: set[str] = set()
    cursor = ""
    while True:
        payload: dict[str, Any] = {"limit": 200}
        if cursor:
            payload["cursor"] = cursor
        result = slack_request(token, "users.list", payload)
        for user in result.get("members", []):
            if user.get("deleted") or not user.get("id"):
                continue
            email = user.get("profile", {}).get("email", "").lower()
            if email and any(email.endswith(f"@{domain}") for domain in domains):
                maintainers.add(user["id"])
        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return maintainers


def has_maintainer_reply(token: str, channel: str, ts: str, maintainers: set[str]) -> bool:
    try:
        result = slack_request(token, "conversations.replies", {"channel": channel, "ts": ts, "limit": 200})
    except RuntimeError as error:
        print(f"mark_answered: skipping {channel}/{ts}: {error}", file=sys.stderr)
        return False
    return any(reply.get("ts") != ts and reply.get("user") in maintainers for reply in result.get("messages", []))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", required=True, help="Destination Slack channel ID")
    parser.add_argument("--history-hours", type=float, default=24)
    parser.add_argument("--emoji", default="white_check_mark")
    parser.add_argument("--maintainer-domain", action="append", default=None, help="Email domain that counts as a maintainer. Defaults to $MAINTAINER_DOMAIN or example.com.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    buzz_token = os.environ.get("BUZZ_SLACK_TOKEN")
    community_token = os.environ.get("COMMUNITY_SLACK_TOKEN")
    if not buzz_token or not community_token:
        print("BUZZ_SLACK_TOKEN and COMMUNITY_SLACK_TOKEN must be set", file=sys.stderr)
        return 2

    candidates: list[tuple[str, str, str]] = []  # (card_ts, source_channel, thread_ts)
    already_marked = 0
    for message in fetch_history(buzz_token, args.channel, args.history_hours):
        text = message_text(message)
        location = source_location(text)
        if not location or not message.get("ts"):
            continue
        if any(reaction.get("name") == args.emoji for reaction in message.get("reactions", [])):
            already_marked += 1
            continue
        candidates.append((message["ts"], *location))

    marked = 0
    if candidates:
        domains = {domain.lower().lstrip("@") for domain in (args.maintainer_domain or [os.environ.get("MAINTAINER_DOMAIN", "example.com")])}
        maintainers = maintainer_ids(community_token, domains)
        for card_ts, source_channel, thread_ts in candidates:
            if not has_maintainer_reply(community_token, source_channel, thread_ts, maintainers):
                continue
            try:
                slack_request(buzz_token, "reactions.add", {"channel": args.channel, "timestamp": card_ts, "name": args.emoji})
            except RuntimeError as error:
                if "already_reacted" not in str(error):
                    raise
            marked += 1

    print(f"mark_answered: cards={len(candidates) + already_marked} marked={marked} already_marked={already_marked}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

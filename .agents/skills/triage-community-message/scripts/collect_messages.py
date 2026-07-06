#!/usr/bin/env python3
"""Collect recent top-level messages and thread replies from configured Slack channels."""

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


def fetch_history(
    token: str,
    channel_id: str,
    oldest: float,
    latest: float,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    cursor = ""

    while True:
        payload: dict[str, Any] = {
            "channel": channel_id,
            "oldest": f"{oldest:.6f}",
            "latest": f"{latest:.6f}",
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


def fetch_joined_channels(token: str) -> list[dict[str, Any]]:
    channels: list[dict[str, Any]] = []
    cursor = ""

    while True:
        payload: dict[str, Any] = {
            "exclude_archived": True,
            "limit": 200,
            "types": "public_channel,private_channel",
        }
        if cursor:
            payload["cursor"] = cursor

        result = slack_request(token, "conversations.list", payload)
        for channel in result.get("channels", []):
            if channel.get("is_member"):
                channels.append(
                    {
                        "id": channel.get("id"),
                        "name": channel.get("name") or channel.get("id"),
                        "description": channel.get("purpose", {}).get("value", ""),
                    }
                )

        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return channels


def fetch_replies(token: str, channel_id: str, thread_ts: str) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = []
    cursor = ""

    while True:
        payload: dict[str, Any] = {
            "channel": channel_id,
            "ts": thread_ts,
            "limit": 200,
        }
        if cursor:
            payload["cursor"] = cursor

        result = slack_request(token, "conversations.replies", payload)
        replies.extend(result.get("messages", []))
        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return replies


def fetch_permalink(token: str, channel_id: str, message_ts: str) -> str | None:
    try:
        result = slack_request(token, "chat.getPermalink", {"channel": channel_id, "message_ts": message_ts})
        return result.get("permalink")
    except Exception:
        return None


def is_top_level_user_message(message: dict[str, Any]) -> bool:
    if "user" not in message:
        return False
    if message.get("subtype") not in (None, ""):
        return False
    thread_ts = message.get("thread_ts")
    return thread_ts in (None, message.get("ts"))


def compact_message(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "ts": message.get("ts"),
        "user": message.get("user"),
        "username": message.get("username"),
        "text": message.get("text", ""),
        "reply_count": message.get("reply_count", 0),
        "reactions": message.get("reactions", []),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=float, default=24)
    parser.add_argument("--channel", action="append", default=[], help="Limit to a configured channel id or name.")
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    token = os.environ.get("COMMUNITY_SLACK_TOKEN")
    if not token:
        print("COMMUNITY_SLACK_TOKEN is not set", file=sys.stderr)
        return 2

    channels = fetch_joined_channels(token)
    if args.channel:
        requested = set(args.channel)
        channels = [channel for channel in channels if channel.get("id") in requested or channel.get("name") in requested]

    channels = [channel for channel in channels if channel.get("id")]
    if not channels:
        print("No joined Slack channels found", file=sys.stderr)
        return 2

    latest = time.time()
    oldest = latest - (args.hours * 60 * 60)
    collected: list[dict[str, Any]] = []

    for channel in channels:
        channel_id = channel["id"]
        history = fetch_history(token, channel_id, oldest, latest)
        for message in history:
            if not is_top_level_user_message(message):
                continue

            ts = message["ts"]
            replies = []
            if message.get("reply_count", 0) > 0:
                replies = [compact_message(reply) for reply in fetch_replies(token, channel_id, ts) if reply.get("ts") != ts]

            collected.append(
                {
                    "channel_id": channel_id,
                    "channel_name": channel.get("name", channel_id),
                    "channel_description": channel.get("description", ""),
                    "permalink": fetch_permalink(token, channel_id, ts),
                    "message": compact_message(message),
                    "replies": replies,
                }
            )

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "oldest": oldest,
        "latest": latest,
        "hours": args.hours,
        "channel_count": len(channels),
        "message_count": len(collected),
        "messages": sorted(collected, key=lambda item: float(item["message"]["ts"])),
    }

    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n")
    else:
        print(output)

    print(f"collect: channels={len(channels)} messages={len(collected)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

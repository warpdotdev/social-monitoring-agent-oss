#!/usr/bin/env python3
"""Post customer-channel share recommendations to a Slack channel as a thread.

The destination is configured via the SHARE_RECOMMENDATIONS_CHANNEL_ID env var.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


BUZZ_ROOT = Path(__file__).resolve().parents[4]
CUSTOMER_CHANNELS_PATH = BUZZ_ROOT / ".agents/skills/customer-channel-analysis/references/customer-channels.json"
SLACK_HELPERS = BUZZ_ROOT / ".agents/skills/customer-channel-analysis/scripts"
SLACK_API = "https://slack.com/api"

sys.path.insert(0, str(SLACK_HELPERS))
from slack_api import get_token, load_env_file  # noqa: E402

# Load .env so the destination channel can be configured without code changes.
for _env_path in (Path(".env"), BUZZ_ROOT / ".env"):
    load_env_file(_env_path)

# Destination channel for the internal recommendation summary. Configure via env.
SHARE_CHANNEL_ID = os.environ.get("SHARE_RECOMMENDATIONS_CHANNEL_ID", "")
SHARE_CHANNEL_NAME = os.environ.get("SHARE_RECOMMENDATIONS_CHANNEL_NAME", "share-recommendations")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="JSON payload with parent_message and thread_replies.")
    parser.add_argument("--dry-run", action="store_true", help="Validate payload without posting to Slack.")
    return parser.parse_args()


def load_customer_channel_ids() -> set[str]:
    data = json.loads(CUSTOMER_CHANNELS_PATH.read_text())
    return {str(channel.get("channel_id")) for channel in data.get("channels", []) if channel.get("channel_id")}


def validate_payload(payload: dict[str, Any]) -> None:
    if not isinstance(payload.get("parent_message"), str) or not payload["parent_message"].strip():
        raise ValueError("payload.parent_message must be a non-empty string")
    replies = payload.get("thread_replies")
    if not isinstance(replies, list):
        raise ValueError("payload.thread_replies must be a list")
    if not replies:
        raise ValueError("payload.thread_replies must contain at least one reply")

    customer_channel_ids = load_customer_channel_ids()
    forbidden_destinations = customer_channel_ids - {SHARE_CHANNEL_ID}
    destination_fields = ["channel", "channel_id", "target_channel", "target_channel_id", "post_channel_id"]
    for field in destination_fields:
        value = payload.get(field)
        if value and value != SHARE_CHANNEL_ID:
            raise ValueError(f"payload.{field} is not allowed; this script only posts to #{SHARE_CHANNEL_NAME}")
        if value in forbidden_destinations:
            raise ValueError("payload attempts to target a customer channel")

    for idx, reply in enumerate(replies):
        if not isinstance(reply, dict):
            raise ValueError(f"thread_replies[{idx}] must be an object")
        text = reply.get("reply_text") or reply.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"thread_replies[{idx}] must include non-empty reply_text")
        for field in destination_fields:
            value = reply.get(field)
            if value and value != SHARE_CHANNEL_ID:
                raise ValueError(f"thread_replies[{idx}].{field} is not allowed; this script only posts to #{SHARE_CHANNEL_NAME}")
            if value in forbidden_destinations:
                raise ValueError(f"thread_replies[{idx}] attempts to target a customer channel")


def slack_post(token: str, text: str, thread_ts: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "channel": SHARE_CHANNEL_ID,
        "text": text,
        "unfurl_links": False,
        "unfurl_media": False,
    }
    if thread_ts:
        payload["thread_ts"] = thread_ts

    request = urllib.request.Request(
        f"{SLACK_API}/chat.postMessage",
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )

    while True:
        try:
            with urllib.request.urlopen(request) as response:
                result = json.loads(response.read().decode())
            if not result.get("ok"):
                raise RuntimeError(f"chat.postMessage failed: {result.get('error', result)}")
            return result
        except urllib.error.HTTPError as error:
            if error.code == 429:
                retry_after = int(error.headers.get("Retry-After", "5"))
                time.sleep(retry_after)
                continue
            body = error.read().decode(errors="replace")
            raise RuntimeError(f"chat.postMessage HTTP {error.code}: {body}") from error


def main() -> int:
    args = parse_args()
    if not SHARE_CHANNEL_ID:
        raise SystemExit("SHARE_RECOMMENDATIONS_CHANNEL_ID is not set (see .env.example)")
    payload = json.loads(args.input.read_text())
    validate_payload(payload)

    replies = payload["thread_replies"]
    if args.dry_run:
        print(json.dumps({"ok": True, "dry_run": True, "channel": SHARE_CHANNEL_ID, "thread_replies": len(replies)}, indent=2))
        return 0

    token = get_token()
    parent = slack_post(token, payload["parent_message"])
    thread_ts = parent["ts"]
    for reply in replies:
        slack_post(token, reply.get("reply_text") or reply.get("text"), thread_ts=thread_ts)

    print(json.dumps({"ok": True, "channel": SHARE_CHANNEL_ID, "parent_ts": thread_ts, "thread_replies": len(replies)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

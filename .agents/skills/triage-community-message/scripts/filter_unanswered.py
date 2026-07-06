#!/usr/bin/env python3
"""Filter collected Slack messages to those without maintainer replies."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


SLACK_API = "https://slack.com/api"


def load_json(path: Path) -> dict[str, Any]:
    with path.open() as f:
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


def fetch_users(token: str) -> list[dict[str, Any]]:
    users: list[dict[str, Any]] = []
    cursor = ""

    while True:
        payload: dict[str, Any] = {"limit": 200}
        if cursor:
            payload["cursor"] = cursor

        result = slack_request(token, "users.list", payload)
        users.extend(result.get("members", []))
        cursor = result.get("response_metadata", {}).get("next_cursor", "")
        if not cursor:
            return users


def maintainer_ids_from_email_domains(users: list[dict[str, Any]], domains: set[str]) -> set[str]:
    maintainers: set[str] = set()
    for user in users:
        if user.get("deleted") or not user.get("id"):
            continue
        email = user.get("profile", {}).get("email", "").lower()
        if not email:
            continue
        if any(email.endswith(f"@{domain}") for domain in domains):
            maintainers.add(user["id"])
    return maintainers


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--maintainer-domain", action="append", default=None, help="Email domain that counts as a maintainer. Defaults to $MAINTAINER_DOMAIN or example.com.")
    parser.add_argument("--output", type=Path, default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    raw = load_json(args.input)
    token = os.environ.get("COMMUNITY_SLACK_TOKEN")
    if not token:
        print("COMMUNITY_SLACK_TOKEN is not set", file=sys.stderr)
        return 2

    domains = {domain.lower().lstrip("@") for domain in (args.maintainer_domain or [os.environ.get("MAINTAINER_DOMAIN", "example.com")])}
    maintainers = maintainer_ids_from_email_domains(fetch_users(token), domains)

    unanswered: list[dict[str, Any]] = []
    skipped_by_author = 0
    skipped_by_reply = 0

    for item in raw.get("messages", []):
        message_user = item.get("message", {}).get("user")
        if message_user in maintainers:
            skipped_by_author += 1
            continue

        maintainer_replies = [reply for reply in item.get("replies", []) if reply.get("user") in maintainers]
        if maintainer_replies:
            skipped_by_reply += 1
            continue

        unanswered.append(item)

    result = {
        "generated_at": raw.get("generated_at"),
        "oldest": raw.get("oldest"),
        "latest": raw.get("latest"),
        "hours": raw.get("hours"),
        "channel_count": raw.get("channel_count"),
        "message_count": raw.get("message_count", 0),
        "unanswered_count": len(unanswered),
        "skipped_by_maintainer_author": skipped_by_author,
        "skipped_by_maintainer_reply": skipped_by_reply,
        "maintainer_domain_count": len(domains),
        "maintainer_count": len(maintainers),
        "messages": unanswered,
    }

    output = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(output + "\n")
    else:
        print(output)

    print(f"filter_unanswered: input={raw.get('message_count', 0)} unanswered={len(unanswered)} skipped_author={skipped_by_author} skipped_reply={skipped_by_reply}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

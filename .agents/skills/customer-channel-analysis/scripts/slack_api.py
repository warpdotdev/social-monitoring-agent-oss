#!/usr/bin/env python3
"""Small Slack API helpers for customer channel analysis scripts."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


SLACK_API = "https://slack.com/api"


def load_env_file(path: Path) -> None:
    """Load simple KEY=VALUE lines into the environment without printing values."""
    if not path.exists():
        return

    for raw_line in path.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def get_token() -> str:
    for path in (Path(".env"), Path(__file__).resolve().parents[4] / ".env"):
        load_env_file(path)
    token = os.environ.get("BUZZ_SLACK_TOKEN")
    if not token:
        raise RuntimeError("BUZZ_SLACK_TOKEN is not set")
    return token


def slack_request(token: str, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = payload or {}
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
            return result
        except urllib.error.HTTPError as error:
            if error.code == 429:
                retry_after = int(error.headers.get("Retry-After", "5"))
                time.sleep(retry_after)
                continue
            body = error.read().decode(errors="replace")
            return {"ok": False, "error": f"HTTP {error.code}: {body}"}


def require_ok(result: dict[str, Any], method: str) -> dict[str, Any]:
    if not result.get("ok"):
        raise RuntimeError(f"{method} failed: {result.get('error', result)}")
    return result


def auth_context(token: str) -> dict[str, Any]:
    result = require_ok(slack_request(token, "auth.test"), "auth.test")
    return {
        "team_id": result.get("team_id"),
        "team": result.get("team"),
        "user_id": result.get("user_id"),
        "user": result.get("user"),
    }


def paginated_request(
    token: str,
    method: str,
    payload: dict[str, Any],
    collection_key: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor = ""

    while True:
        page_payload = dict(payload)
        if cursor:
            page_payload["cursor"] = cursor
        result = require_ok(slack_request(token, method, page_payload), method)
        items.extend(result.get(collection_key, []))
        cursor = result.get("response_metadata", {}).get("next_cursor") or ""
        if not cursor:
            return items


def load_channel_config(path: Path) -> list[dict[str, str]]:
    data = json.loads(path.read_text())
    channels = data.get("channels", [])
    if not isinstance(channels, list):
        raise RuntimeError(f"{path} must contain a 'channels' list")

    normalized: list[dict[str, str]] = []
    for channel in channels:
        normalized.append(
            {
                "channel_name": str(channel.get("channel_name", "")).lstrip("#"),
                "channel_id": str(channel.get("channel_id", "")),
                "notes": str(channel.get("notes", "")),
            }
        )
    return normalized


def user_info(token: str, user_id: str, cache: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not user_id:
        return {}
    if user_id in cache:
        return cache[user_id]

    result = slack_request(token, "users.info", {"user": user_id})
    if result.get("ok"):
        user = result.get("user", {})
        profile = user.get("profile", {})
        cache[user_id] = {
            "label": profile.get("real_name")
            or profile.get("display_name")
            or user.get("real_name")
            or user.get("name")
            or user_id,
            "team_id": user.get("team_id") or profile.get("team"),
            "is_bot": bool(user.get("is_bot")),
            "is_app_user": bool(user.get("is_app_user")),
        }
    else:
        cache[user_id] = {"label": user_id, "team_id": None, "is_bot": False, "is_app_user": False}
    return cache[user_id]


def team_label(token: str, team_id: str | None, cache: dict[str, str]) -> str | None:
    if not team_id:
        return None
    if team_id in cache:
        return cache[team_id]

    result = slack_request(token, "team.info", {"team": team_id})
    if result.get("ok"):
        team = result.get("team", {})
        cache[team_id] = team.get("name") or team.get("domain") or team_id
    else:
        cache[team_id] = team_id
    return cache[team_id]

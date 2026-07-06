#!/usr/bin/env python3
"""Collect main messages and thread replies from configured customer Slack channels."""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from slack_api import auth_context, get_token, load_channel_config, paginated_request, slack_request, team_label, user_info


DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "references" / "customer-channels.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--channel", action="append", default=[], help="Limit to channel name or ID.")
    parser.add_argument("--days", type=float, default=180)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--max-output-top-level",
        type=int,
        default=0,
        help="Optional cap on saved top-level messages after fetching. 0 means no cap.",
        dest="max_output_top_level",
    )
    parser.add_argument(
        "--max-top-level",
        type=int,
        default=None,
        help=argparse.SUPPRESS,
        dest="max_top_level_alias",
    )
    return parser.parse_args()


def compact_message(
    message: dict[str, Any],
    token: str,
    users: dict[str, dict[str, Any]],
    teams: dict[str, str],
    home_team_id: str | None,
    home_team_label: str | None,
    channel_id: str,
    parent_thread_ts: str | None = None,
) -> dict[str, Any]:
    user_id = message.get("user") or ""
    info = user_info(token, user_id, users) if user_id else {}
    user_team_id = message.get("user_team") or info.get("team_id")
    workspace_label = team_label(token, user_team_id, teams)
    is_home_team = user_team_id == home_team_id if user_team_id and home_team_id else None
    is_customer_side = not is_home_team if is_home_team is not None else None
    return {
        "ts": message.get("ts"),
        "datetime": datetime.fromtimestamp(float(message["ts"]), tz=timezone.utc).isoformat()
        if message.get("ts")
        else None,
        "channel_id": channel_id,
        "user_id": user_id,
        "user_label": info.get("label", user_id),
        "user_team_id": user_team_id,
        "workspace_label": workspace_label,
        "is_home_team": is_home_team,
        "is_customer_side": is_customer_side,
        "home_team_id": home_team_id,
        "home_team_label": home_team_label,
        "source_team_id": message.get("source_team"),
        "source_workspace_label": team_label(token, message.get("source_team"), teams),
        "message_team_id": message.get("team"),
        "text": message.get("text", ""),
        "subtype": message.get("subtype"),
        "thread_ts": message.get("thread_ts") or parent_thread_ts,
        "reply_count": message.get("reply_count", 0),
        "reactions": [
            {"name": reaction.get("name"), "count": reaction.get("count", 0)}
            for reaction in message.get("reactions", [])
        ],
    }


def is_top_level(message: dict[str, Any]) -> bool:
    if not message.get("ts"):
        return False
    thread_ts = message.get("thread_ts")
    return thread_ts in (None, "", message.get("ts"))


def is_user_message(message: dict[str, Any]) -> bool:
    if not message.get("user"):
        return False
    if message.get("bot_id"):
        return False
    if message.get("subtype") not in (None, ""):
        return False
    if not str(message.get("text", "")).strip():
        return False
    return True


def collect_channel(
    token: str,
    channel: dict[str, str],
    oldest: float,
    latest: float,
    max_output_top_level: int,
    users: dict[str, dict[str, Any]],
    teams: dict[str, str],
    home_team_id: str | None,
    home_team_label: str | None,
) -> dict[str, Any]:
    channel_id = channel["channel_id"]
    if not channel_id:
        raise RuntimeError(f"Missing channel_id for {channel['channel_name']}")

    info = slack_request(token, "conversations.info", {"channel": channel_id})
    if not info.get("ok"):
        raise RuntimeError(f"conversations.info failed for {channel['channel_name']}: {info.get('error')}")

    history = paginated_request(
        token,
        "conversations.history",
        {
            "channel": channel_id,
            "oldest": f"{oldest:.6f}",
            "latest": f"{latest:.6f}",
            "inclusive": True,
            "limit": 200,
        },
        "messages",
    )
    top_level_messages = [message for message in history if is_top_level(message) and is_user_message(message)]
    top_level_messages.sort(key=lambda message: float(message["ts"]))
    if max_output_top_level > 0:
        top_level_messages = top_level_messages[-max_output_top_level:]

    collected_messages: list[dict[str, Any]] = []
    thread_reply_count = 0
    for message in top_level_messages:
        compact = compact_message(message, token, users, teams, home_team_id, home_team_label, channel_id)
        replies: list[dict[str, Any]] = []
        if int(message.get("reply_count") or 0) > 0:
            raw_replies = paginated_request(
                token,
                "conversations.replies",
                {"channel": channel_id, "ts": message["ts"], "limit": 200},
                "messages",
            )
            for reply in raw_replies:
                if reply.get("ts") == message.get("ts"):
                    continue
                if not is_user_message(reply):
                    continue
                reply_compact = compact_message(reply, token, users, teams, home_team_id, home_team_label, channel_id, message["ts"])
                replies.append(reply_compact)
            thread_reply_count += len(replies)
        compact["replies"] = replies
        collected_messages.append(compact)

    slack_channel = info.get("channel", {})
    shared_team_ids = slack_channel.get("shared_team_ids") or []
    return {
        "channel_name": channel["channel_name"] or slack_channel.get("name"),
        "channel_id": channel_id,
        "notes": channel.get("notes", ""),
        "is_private": bool(slack_channel.get("is_private")),
        "is_ext_shared": bool(slack_channel.get("is_ext_shared")),
        "shared_team_ids": shared_team_ids,
        "shared_workspace_labels": [
            team_label(token, team_id, teams) for team_id in shared_team_ids
        ],
        "oldest": oldest,
        "latest": latest,
        "oldest_datetime": datetime.fromtimestamp(oldest, tz=timezone.utc).isoformat(),
        "latest_datetime": datetime.fromtimestamp(latest, tz=timezone.utc).isoformat(),
        "top_level_count": len(collected_messages),
        "thread_reply_count": thread_reply_count,
        "messages": collected_messages,
    }


def main() -> int:
    args = parse_args()
    token = get_token()
    auth = auth_context(token)
    home_team_id = auth.get("team_id")
    teams: dict[str, str] = {}
    home_team_label = auth.get("team") or team_label(token, home_team_id, teams)
    if home_team_id and home_team_label:
        teams[home_team_id] = home_team_label
    channels = load_channel_config(args.config)
    if args.channel:
        requested = {value.lstrip("#") for value in args.channel}
        channels = [
            channel
            for channel in channels
            if channel["channel_name"] in requested or channel["channel_id"] in requested
        ]
    if not channels:
        raise RuntimeError("No configured channels matched the request")
    max_output_top_level = (
        args.max_top_level_alias
        if args.max_top_level_alias is not None
        else args.max_output_top_level
    )

    latest = time.time()
    oldest = latest - (args.days * 24 * 60 * 60)
    users: dict[str, dict[str, Any]] = {}
    collected = [
        collect_channel(
            token,
            channel,
            oldest,
            latest,
            max_output_top_level,
            users,
            teams,
            home_team_id,
            home_team_label,
        )
        for channel in channels
    ]

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "days": args.days,
        "home_team_id": home_team_id,
        "home_team_label": home_team_label,
        "channel_count": len(collected),
        "channels": collected,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(
        json.dumps(
            {
                "output": str(args.output),
                "channel_count": len(collected),
                "top_level_count": sum(channel["top_level_count"] for channel in collected),
                "thread_reply_count": sum(channel["thread_reply_count"] for channel in collected),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

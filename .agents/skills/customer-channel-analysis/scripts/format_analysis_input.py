#!/usr/bin/env python3
"""Format collected Slack JSON into compact Markdown for channel-brief analysis."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

# Slack workspace subdomain used to build archive permalinks (e.g. "acme" for
# acme.slack.com). Configure via the SLACK_WORKSPACE env var.
SLACK_WORKSPACE = os.environ.get("SLACK_WORKSPACE", "your-workspace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-message-chars", type=int, default=1200)
    return parser.parse_args()


def clean_text(text: str, max_chars: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def reaction_summary(message: dict[str, Any]) -> str:
    reactions = message.get("reactions", [])
    if not reactions:
        return ""
    return " reactions=" + ", ".join(
        f":{reaction.get('name')}:×{reaction.get('count')}" for reaction in reactions
    )


def slack_link(message: dict[str, Any]) -> str:
    channel_id = message.get("channel_id")
    ts = message.get("ts")
    if not channel_id or not ts:
        return ""
    ts_path = "p" + str(ts).replace(".", "")
    thread_ts = message.get("thread_ts")
    if thread_ts and thread_ts != ts:
        return f"https://{SLACK_WORKSPACE}.slack.com/archives/{channel_id}/{ts_path}?thread_ts={thread_ts}&cid={channel_id}"
    return f"https://{SLACK_WORKSPACE}.slack.com/archives/{channel_id}/{ts_path}"


def team_hint(message: dict[str, Any]) -> str:
    hints = []
    workspace = message.get("workspace_label") or message.get("user_team_id")
    if workspace:
        if message.get("is_customer_side") is True:
            side = "customer"
        elif message.get("is_home_team") is True:
            side = "home"
        else:
            side = "unknown"
        hints.append(f"workspace={workspace} ({side})")
    source_workspace = message.get("source_workspace_label") or message.get("source_team_id")
    if source_workspace and source_workspace != workspace:
        hints.append(f"source_workspace={source_workspace}")
    if not hints:
        return ""
    return " [" + ", ".join(hints) + "]"


def format_message(message: dict[str, Any], max_chars: int, indent: str = "") -> list[str]:
    user = message.get("user_label") or message.get("user_id") or "unknown"
    timestamp = message.get("datetime") or message.get("ts")
    permalink = message.get("permalink") or slack_link(message)
    text = clean_text(message.get("text", ""), max_chars)
    suffix = reaction_summary(message)
    lines = [f"{indent}- {timestamp} — {user}{team_hint(message)}{suffix}"]
    if permalink:
        lines.append(f"{indent}  Link: {permalink}")
    if text:
        lines.append(f"{indent}  Text: {text}")
    return lines


def format_channel(channel: dict[str, Any], max_chars: int) -> str:
    lines = [
        f"# Channel: #{channel.get('channel_name')}",
        "",
        f"Channel ID: {channel.get('channel_id')}",
        f"Notes: {channel.get('notes') or ''}",
        f"Slack Connect: {channel.get('is_ext_shared')}",
        f"Shared workspaces: {', '.join(channel.get('shared_workspace_labels') or [])}",
        f"Window: {channel.get('oldest_datetime')} to {channel.get('latest_datetime')}",
        f"Counts: {channel.get('top_level_count', 0)} top-level messages, {channel.get('thread_reply_count', 0)} thread replies",
        "",
        "## Messages and threads",
    ]

    for message in channel.get("messages", []):
        lines.extend(format_message(message, max_chars))
        replies = message.get("replies", [])
        if replies:
            lines.append("  Thread replies:")
            for reply in replies:
                lines.extend(format_message(reply, max_chars, indent="  "))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    args = parse_args()
    data = json.loads(args.input.read_text())
    sections = [
        f"Generated: {data.get('generated_at')}",
        f"Days: {data.get('days')}",
        f"Channels: {data.get('channel_count')}",
        "",
    ]
    sections.extend(format_channel(channel, args.max_message_chars) for channel in data.get("channels", []))
    output = "\n".join(sections).rstrip() + "\n"

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output)
        print(str(args.output))
    else:
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

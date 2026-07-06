#!/usr/bin/env python3
"""Prepare a concise context packet for agent-curated share recommendations."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis", type=Path, required=True)
    parser.add_argument("--content", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-content-items", type=int, default=40)
    return parser.parse_args()


def compact(value: str | None, limit: int = 240) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def content_rank(item: dict[str, Any]) -> tuple[int, str]:
    postability = item.get("postability") or "medium"
    score = {"high": 3, "medium": 2, "low": 1}.get(postability, 2)
    if item.get("customer_safe") is False:
        score = 0
    return score, item.get("published_at") or ""


def main() -> int:
    args = parse_args()
    analysis = json.loads(args.analysis.read_text())
    content = json.loads(args.content.read_text())
    lines = ["# Customer Channel Share Recommendation Context", "", "## Channels and signals"]
    for channel in analysis.get("channels", []):
        lines.append(f"\n### #{channel.get('channel_name')} — {channel.get('account') or channel.get('channel_name')}")
        for signal in channel.get("signals", []):
            tags = ", ".join(signal.get("topic_tags", []) + signal.get("product_tags", []))
            links = [ev.get("slack_url") for ev in signal.get("evidence", []) if ev.get("slack_url")]
            lines.append(f"- {signal.get('type')}: {compact(signal.get('summary'))}")
            if signal.get("customer_need"):
                lines.append(f"  - Need: {compact(signal.get('customer_need'))}")
            if tags:
                lines.append(f"  - Tags: {tags}")
            if links:
                lines.append(f"  - Evidence: {', '.join(links[:3])}")
            if signal.get("sensitivity"):
                lines.append(f"  - Sensitivity: {compact(signal.get('sensitivity'))}")
    lines.append("\n## Recent content")
    items = [item for item in content.get("items", []) if item.get("customer_safe", True)]
    items.sort(key=content_rank, reverse=True)
    for item in items[: args.max_content_items]:
        tags = ", ".join(item.get("topic_tags", []) + item.get("product_tags", []))
        lines.append(f"- [{item.get('title')}]({item.get('primary_asset_url') or item.get('url')})")
        lines.append(f"  - Source: {item.get('source')} / {item.get('content_format')} / {item.get('published_at')}")
        lines.append(f"  - Purpose: {item.get('content_purpose', 'unknown')}")
        lines.append(f"  - Postability: {item.get('postability', 'unknown')}")
        if tags:
            lines.append(f"  - Tags: {tags}")
        if item.get("suggested_angle"):
            lines.append(f"  - Angle: {compact(item.get('suggested_angle'))}")
        if item.get("do_not_surface_reason"):
            lines.append(f"  - Caution: {compact(item.get('do_not_surface_reason'))}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines).rstrip() + "\n")
    print(json.dumps({"output": str(args.output), "channels": len(analysis.get("channels", [])), "content_items": min(len(items), args.max_content_items)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

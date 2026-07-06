#!/usr/bin/env python3
"""Collect recent brand content into a normalized inventory.

Content sources are configured via environment variables (see .env.example):
YOUTUBE_FEED_URL, BLOG_FEED_URL, CHANGELOG_URL, DOCS_REPO, BRAND_X_USERNAME,
DOCS_CHANGELOG_BASE_URL.
"""

from __future__ import annotations

import argparse
import email.utils
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

YOUTUBE_FEED = os.environ.get("YOUTUBE_FEED_URL", "")
BLOG_FEED = os.environ.get("BLOG_FEED_URL", "")
CHANGELOG_URL = os.environ.get("CHANGELOG_URL", "")
DOCS_REPO = os.environ.get("DOCS_REPO", "your-org/docs")
X_USERNAME = os.environ.get("BRAND_X_USERNAME", "your-brand")
DOCS_CHANGELOG_BASE = os.environ.get("DOCS_CHANGELOG_BASE_URL", "")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown-output", type=Path)
    parser.add_argument("--skip-x", action="store_true")
    return parser.parse_args()


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def parse_any_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parse_iso(value)
    except Exception:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z").astimezone(timezone.utc)
    except Exception:
        return None


def in_window(dt: datetime | None, start: datetime, end: datetime) -> bool:
    return dt is not None and start <= dt <= end


def fetch_text(url: str, headers: dict[str, str] | None = None) -> str:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=20) as response:
        return response.read().decode("utf-8", errors="replace")


def fetch_json(url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    return json.loads(fetch_text(url, headers=headers))


def clean(value: str | None, limit: int = 700) -> str:
    text = " ".join((value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def tags_for(text: str) -> tuple[list[str], list[str], list[str], str]:
    lower = text.lower()
    topic: list[str] = []
    product: list[str] = []
    audience: list[str] = []
    depth = "intermediate"
    # Customize these topic rules for your product. Each tuple maps a topic tag
    # to keywords that signal it in content text.
    rules = [
        ("getting started", ["get started", "quickstart", "install", "setup", "onboarding"]),
        ("integrations", ["integration", "integrations", "plugin", "api", "webhook", "connector"]),
        ("security", ["security", "privacy", "token", "permission", "sso", "compliance"]),
        ("admin", ["admin", "billing", "usage", "seat", "team", "pricing"]),
        ("performance", ["performance", "speed", "latency", "faster", "memory", "startup"]),
        ("collaboration", ["collaborat", "share", "workspace", "team workflow"]),
        ("docs", ["docs", "documentation", "guide"]),
        ("open source", ["open source", "open-source", "contribut"]),
    ]
    for tag, needles in rules:
        if any(needle in lower for needle in needles):
            topic.append(tag)
    if any(tag in topic for tag in ["collaboration", "admin"]):
        product.append("<CLOUD_PRODUCT>")
    if "integrations" in topic:
        product.append("integrations")
    if "security" in topic or "admin" in topic:
        audience.append("enterprise admins")
    if any(tag in topic for tag in ["integrations", "performance", "collaboration"]):
        audience.append("advanced users")
        depth = "advanced"
    if not audience:
        audience.append("developers")
    if not topic:
        topic.append("<BRAND> product update")
    return sorted(set(topic)), sorted(set(product or ["<BRAND>"])), sorted(set(audience)), depth


def content_purpose_for(source: str, fmt: str, text: str) -> str:
    lower = text.lower()
    if any(needle in lower for needle in ["how to", "walkthrough", "tutorial", "setup", "configure", "deep dive"]):
        return "how_to"
    if any(needle in lower for needle in ["workflow", "use case", "example", "automation"]):
        return "workflow_example"
    if any(needle in lower for needle in ["architecture", "source code", "under the hood", "technical", "debug", "runtime"]):
        return "technical_explainer"
    if any(needle in lower for needle in ["integration", "integrations", "api", "plugin", "ecosystem", "github"]):
        return "ecosystem"
    if source in {"docs", "changelog"}:
        return "reference"
    if source == "blog" and any(needle in lower for needle in ["customer", "team", "case study"]):
        return "case_study"
    return "launch_update"


def item(source: str, fmt: str, title: str, url: str, published_at: str | None, summary: str, raw: str, metadata: dict[str, Any]) -> dict[str, Any]:
    combined_text = " ".join([title, summary, raw])
    topic, product, audience, depth = tags_for(combined_text)
    safe = not any(word in (title + summary + raw).lower() for word in ["internal only", "do not share"])
    postability = infer_postability(source, fmt, url, safe)
    return {
        "content_id": f"{source}-{re.sub(r'[^a-zA-Z0-9]+', '-', url).strip('-')[-80:]}",
        "source": source,
        "content_format": fmt,
        "title": clean(title, 180),
        "url": url,
        "published_at": published_at,
        "summary": clean(summary, 500),
        "raw_text_excerpt": clean(raw, 700),
        "topic_tags": topic,
        "product_tags": product,
        "audience_tags": audience,
        "audience": audience,
        "customer_safe": safe,
        "postability": postability,
        "depth": depth,
        "content_purpose": content_purpose_for(source, fmt, combined_text),
        "primary_asset_url": url,
        "supporting_asset_urls": supporting_urls(raw),
        "best_for": best_for(topic),
        "avoid_for": avoid_for(topic),
        "suggested_angle": suggested_angle(topic),
        "do_not_surface_reason": do_not_surface_reason(source, fmt, url, safe, postability),
        "source_metadata": metadata,
    }


def infer_postability(source: str, fmt: str, url: str, safe: bool) -> str:
    if not safe:
        return "low"
    if source in {"youtube", "blog", "x", "changelog"}:
        return "high"
    if source == "docs" and f"github.com/{DOCS_REPO.lower()}/pull" in url.lower():
        return "low"
    if fmt == "docs_pr":
        return "medium"
    return "medium"


def supporting_urls(text: str) -> list[str]:
    return sorted(set(re.findall(r"https?://[^\s>)]+", text or "")))[:10]


def do_not_surface_reason(source: str, fmt: str, url: str, safe: bool, postability: str) -> str | None:
    if not safe:
        return "Marked not customer-safe by source text."
    if source == "docs" and f"github.com/{DOCS_REPO.lower()}/pull" in url.lower():
        return "Docs PR metadata is analyst context; prefer the merged public docs page as the customer-facing asset."
    if postability == "low":
        return "Low postability; use only as supporting context."
    return None


def best_for(topic: list[str]) -> list[str]:
    out = []
    if "getting started" in topic:
        out.append("Customers onboarding or evaluating <BRAND> for the first time")
    if "collaboration" in topic or "integrations" in topic:
        out.append("Customers asking how to connect, integrate, or collaborate with <BRAND>")
    if "performance" in topic:
        out.append("Customers who care about speed, reliability, or resource usage")
    if "security" in topic or "admin" in topic:
        out.append("Enterprise admins evaluating security, permissions, billing, or controls")
    if not out:
        out.append("Customers asking about recent <BRAND> product updates")
    return out


def avoid_for(topic: list[str]) -> list[str]:
    if "security" in topic or "admin" in topic:
        return ["Avoid casual promotional framing; pair with precise docs or account-context"]
    return ["Avoid sharing if the customer has not raised a related workflow or question"]


def suggested_angle(topic: list[str]) -> str:
    if "getting started" in topic:
        return "Useful if the customer is onboarding or evaluating <BRAND> and wants a concrete starting point."
    if "collaboration" in topic or "integrations" in topic:
        return "Useful if the customer is connecting <BRAND> to other tools or collaborating across a team."
    if "performance" in topic:
        return "Useful if the customer cares about speed, reliability, or resource usage."
    if "security" in topic or "admin" in topic:
        return "Useful as a precise follow-up for admin, security, permissions, or billing questions."
    return "Useful as a recent <BRAND> update when it directly maps to the customer's workflow."


def collect_youtube(start: datetime, end: datetime, status: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        raw = fetch_text(YOUTUBE_FEED)
        root = ET.fromstring(raw)
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}
        items = []
        for entry in root.findall("a:entry", ns):
            title = entry.findtext("a:title", namespaces=ns) or ""
            vid = entry.findtext("yt:videoId", namespaces=ns) or ""
            published = parse_any_date(entry.findtext("a:published", namespaces=ns))
            if not in_window(published, start, end):
                continue
            link_el = entry.find("a:link", ns)
            url = link_el.attrib.get("href") if link_el is not None else f"https://www.youtube.com/watch?v={vid}"
            desc = entry.findtext("media:group/media:description", namespaces=ns) or ""
            items.append(item("youtube", "video", title, url, published.isoformat() if published else None, desc, desc, {"video_id": vid}))
        status["youtube"] = {"status": "ok", "count": len(items), "url": YOUTUBE_FEED}
        return items
    except Exception as exc:
        status["youtube"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        return []


def collect_blog(start: datetime, end: datetime, status: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        raw = fetch_text(BLOG_FEED)
        root = ET.fromstring(raw)
        channel = root.find("channel")
        items = []
        for node in channel.findall("item") if channel is not None else []:
            title = node.findtext("title") or ""
            url = node.findtext("link") or ""
            published = parse_any_date(node.findtext("pubDate"))
            if not in_window(published, start, end):
                continue
            desc = node.findtext("description") or ""
            author = node.findtext("{http://purl.org/dc/elements/1.1/}creator")
            items.append(item("blog", "article", title, url, published.isoformat() if published else None, desc, desc, {"author": author}))
        status["blog"] = {"status": "ok", "count": len(items), "url": BLOG_FEED}
        return items
    except Exception as exc:
        status["blog"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        return []


def collect_changelog(start: datetime, end: datetime, status: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        data = fetch_json(CHANGELOG_URL)
        items = []
        for channel in ["stable", "preview"]:
            version = data.get(channel, {}).get("version")
            entry = (data.get("changelogs", {}).get(channel, {}) or {}).get(version)
            if not isinstance(entry, dict):
                continue
            published = parse_any_date(entry.get("date"))
            if not in_window(published, start, end):
                continue
            for section in entry.get("markdown_sections", [])[:6]:
                title = section.get("title") or "Changelog"
                markdown = section.get("markdown") or ""
                bullets = [line.strip("* ") for line in markdown.splitlines() if line.strip().startswith("*")]
                for idx, bullet in enumerate(bullets[:12]):
                    anchor = f"{version.lower().replace('.', '').replace('_', '')}-{idx}"
                    url = f"{DOCS_CHANGELOG_BASE}#{anchor}" if DOCS_CHANGELOG_BASE else CHANGELOG_URL
                    items.append(item("changelog", "changelog_item", f"{title}: {clean(bullet, 120)}", url, published.isoformat() if published else None, bullet, bullet, {"channel": channel, "version": version, "section": title}))
        status["changelog"] = {"status": "ok", "count": len(items), "url": CHANGELOG_URL}
        return items
    except Exception as exc:
        status["changelog"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        return []


def collect_docs(start: datetime, end: datetime, status: dict[str, Any]) -> list[dict[str, Any]]:
    try:
        cmd = ["gh", "search", "prs", "--repo", DOCS_REPO, "--merged", "--sort", "updated", "--order", "desc", "--limit", "40", "--json", "number,title,author,url,closedAt,body"]
        rows = json.loads(subprocess.check_output(cmd, text=True))
        items = []
        for row in rows:
            closed = parse_any_date(row.get("closedAt"))
            if not in_window(closed, start, end):
                continue
            number = row.get("number")
            files: list[str] = []
            try:
                detail = json.loads(subprocess.check_output(["gh", "pr", "view", str(number), "--repo", DOCS_REPO, "--json", "files", "--jq", "{files:[.files[].path]}"], text=True))
                files = detail.get("files") or []
            except Exception:
                pass
            title = row.get("title") or f"Docs PR #{number}"
            body = row.get("body") or ""
            raw = f"{title}\n{body}\nChanged files: {', '.join(files[:12])}"
            items.append(item("docs", "docs_pr", title, row.get("url") or "", closed.isoformat() if closed else None, clean(body, 500), raw, {"pr_number": number, "author": (row.get("author") or {}).get("login"), "files": files}))
        status["docs"] = {"status": "ok", "count": len(items), "repo": DOCS_REPO}
        return items
    except Exception as exc:
        status["docs"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
        return []


def collect_x(start: datetime, end: datetime, status: dict[str, Any]) -> list[dict[str, Any]]:
    token = os.environ.get("X_API_KEY") or os.environ.get("X_AI_BEARER_TOKEN")
    env_name = "X_API_KEY" if os.environ.get("X_API_KEY") else "X_AI_BEARER_TOKEN" if os.environ.get("X_AI_BEARER_TOKEN") else None
    if not token:
        status["x"] = {"status": "unavailable", "reason": "No X_API_KEY or X_AI_BEARER_TOKEN in environment"}
        return []
    headers = {"Authorization": f"Bearer {token}"}
    try:
        user_url = "https://api.x.com/2/users/by/username/" + X_USERNAME + "?" + urllib.parse.urlencode({"user.fields": "id,name,username,verified,public_metrics"})
        user = fetch_json(user_url, headers=headers)["data"]
        tweets_url = f"https://api.x.com/2/users/{user['id']}/tweets?" + urllib.parse.urlencode({
            "max_results": "100",
            "tweet.fields": "created_at,text,note_tweet,public_metrics,conversation_id,referenced_tweets,entities,attachments",
            "expansions": "attachments.media_keys",
            "media.fields": "url,preview_image_url,type,duration_ms,alt_text",
        })
        data = fetch_json(tweets_url, headers=headers)
        items = []
        for tweet in data.get("data", []):
            published = parse_any_date(tweet.get("created_at"))
            if not in_window(published, start, end):
                continue
            text = (tweet.get("note_tweet") or {}).get("text") or tweet.get("text") or ""
            url = f"https://x.com/{X_USERNAME}/status/{tweet.get('id')}"
            title = clean(text, 120)
            references = tweet.get("referenced_tweets") or []
            reference_types = {ref.get("type") for ref in references if isinstance(ref, dict)}
            if "retweeted" in reference_types:
                fmt = "repost"
            elif "quoted" in reference_types:
                fmt = "quote_post"
            else:
                fmt = "post"
            items.append(item("x", fmt, title, url, published.isoformat() if published else None, text, text, {"tweet_id": tweet.get("id"), "public_metrics": tweet.get("public_metrics"), "referenced_tweets": references, "reference_types": sorted(reference_types)}))
        status["x"] = {"status": "ok", "count": len(items), "credential_env": env_name}
        return items
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")
        reason = body[:500]
        try:
            parsed = json.loads(body)
            reason = parsed.get("title") or parsed.get("detail") or body[:500]
        except Exception:
            pass
        status["x"] = {"status": "error", "http_status": exc.code, "reason": reason, "credential_env": env_name}
        return []
    except Exception as exc:
        status["x"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}", "credential_env": env_name}
        return []


def write_markdown(path: Path, data: dict[str, Any]) -> None:
    lines = [f"# Content Inventory — {data['window']['end'][:10]}", "", "## Metadata"]
    lines.append(f"- Window: {data['window']['start']} to {data['window']['end']}")
    lines.append(f"- Items: {len(data['items'])}")
    lines.append("- Sources: " + ", ".join(f"{k}={v.get('status')} ({v.get('count', 0)})" for k, v in data["source_status"].items()))
    lines.append("")
    by_source: dict[str, list[dict[str, Any]]] = {}
    for content_item in data["items"]:
        by_source.setdefault(content_item["source"], []).append(content_item)
    for source, items in sorted(by_source.items()):
        lines.append(f"## {source.title()}")
        for content_item in items[:20]:
            lines.append(f"- [{content_item['title']}]({content_item['url']}) — {content_item.get('published_at', '')}")
            lines.append(f"  - Tags: {', '.join(content_item.get('topic_tags', []))}")
            lines.append(f"  - Postability: {content_item.get('postability', 'unknown')}")
            lines.append(f"  - Purpose: {content_item.get('content_purpose', 'unknown')}")
            if content_item.get("summary"):
                lines.append(f"  - Summary: {content_item['summary']}")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n")


def main() -> int:
    args = parse_args()
    end = parse_iso(args.end) if args.end else datetime.now(timezone.utc)
    start = parse_iso(args.start) if args.start else end - timedelta(days=args.days)
    if args.output is None:
        start_date = start.date().isoformat()
        end_date = end.date().isoformat()
        args.output = Path(f"/tmp/customer-channel-share-recommendations/content-inventory-{start_date}-to-{end_date}.json")
    if args.markdown_output is None:
        args.markdown_output = args.output.with_suffix(".md")
    status: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    items.extend(collect_youtube(start, end, status))
    items.extend(collect_blog(start, end, status))
    items.extend(collect_changelog(start, end, status))
    items.extend(collect_docs(start, end, status))
    if args.skip_x:
        status["x"] = {"status": "skipped"}
    else:
        items.extend(collect_x(start, end, status))
    items.sort(key=lambda row: row.get("published_at") or "", reverse=True)
    data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": (end - start).days},
        "source_status": status,
        "items": items,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    if args.markdown_output:
        write_markdown(args.markdown_output, data)
    print(json.dumps({"output": str(args.output), "markdown_output": str(args.markdown_output) if args.markdown_output else None, "items": len(items), "source_status": status}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

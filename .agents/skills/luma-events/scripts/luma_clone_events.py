#!/usr/bin/env python3
"""Clone a reference Luma event into a scheduled batch of new events.

Reads LUMA_API_KEY (and an optional default LUMA_REFERENCE_URL) from the
environment or from a .env file in the current directory or one of its
parents. The key is never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

API_BASE = "https://public-api.luma.com"
WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


@dataclass(frozen=True)
class ScheduledEvent:
    start: datetime
    end: datetime


def load_dotenv() -> None:
    """Load simple KEY=VALUE lines from the nearest .env if not already set."""
    current = Path.cwd()
    for directory in [current, *current.parents]:
        dotenv = directory / ".env"
        if not dotenv.exists():
            continue
        for line in dotenv.read_text().splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            key = key.strip().removeprefix("export ").strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)
        return


def request_json(path: str, api_key: str, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    headers = {
        "User-Agent": "Mozilla/5.0",
        "x-luma-api-key": api_key,
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(API_BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Luma API error {exc.code}: {body}") from None


def slug_from_luma_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    slug = parsed.path.strip("/").split("/")[0]
    if not slug:
        raise ValueError(f"Could not determine Luma slug from URL: {url}")
    return slug


def parse_clock(value: str) -> time:
    try:
        hour, minute = value.split(":", 1)
        return time(int(hour), int(minute))
    except Exception as exc:
        raise argparse.ArgumentTypeError("Time must be HH:MM, e.g. 14:00") from exc


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Date must be YYYY-MM-DD") from exc


def next_weekday(base: date, weekday: int) -> date:
    days_ahead = (weekday - base.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return base + timedelta(days=days_ahead)


def dates_from_range(value: str, weekday: int) -> list[date]:
    if ".." not in value:
        raise argparse.ArgumentTypeError("Range must be START..END, e.g. 2026-05-07..2026-05-21")
    start_raw, end_raw = value.split("..", 1)
    start = parse_date(start_raw)
    end = parse_date(end_raw)
    if end < start:
        raise argparse.ArgumentTypeError("Range end must be on or after range start")
    current = start
    while current.weekday() != weekday:
        current += timedelta(days=1)
    dates: list[date] = []
    while current <= end:
        dates.append(current)
        current += timedelta(days=7)
    return dates


def build_schedule(args: argparse.Namespace, duration: timedelta) -> list[ScheduledEvent]:
    tz = ZoneInfo(args.timezone)
    clock = args.time
    weekday = WEEKDAYS[args.weekday.lower()]

    if args.dates:
        dates = [parse_date(part.strip()) for part in args.dates.split(",") if part.strip()]
    elif args.range:
        dates = dates_from_range(args.range, weekday)
    else:
        first = next_weekday(date.today(), weekday)
        dates = [first + timedelta(days=7 * index) for index in range(args.weeks)]

    if not dates:
        raise ValueError("No dates matched the requested schedule")

    events: list[ScheduledEvent] = []
    for event_date in dates:
        start = datetime.combine(event_date, clock, tzinfo=tz)
        events.append(ScheduledEvent(start=start, end=start + duration))
    return events


def event_duration(reference_event: dict[str, Any]) -> timedelta:
    start = datetime.fromisoformat(reference_event["start_at"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(reference_event["end_at"].replace("Z", "+00:00"))
    return end - start


def public_urls(api_key: str, ids: set[str], after: datetime, before: datetime) -> dict[str, str]:
    params = urllib.parse.urlencode(
        {
            "after": after.isoformat(),
            "before": before.isoformat(),
            "pagination_limit": "100",
            "sort_column": "start_at",
            "sort_direction": "asc",
        }
    )
    data = request_json(f"/v1/calendar/list-events?{params}", api_key)
    urls: dict[str, str] = {}
    for entry in data.get("entries", []):
        event = entry.get("event") if isinstance(entry.get("event"), dict) else entry
        event_id = event.get("id") or event.get("api_id") or entry.get("id")
        if event_id in ids and event.get("url"):
            urls[event_id] = event["url"]
    return urls


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-url", default=None, help="Reference Luma event URL to clone (defaults to $LUMA_REFERENCE_URL)")
    parser.add_argument("--title", help="Override event title; defaults to reference event title")
    parser.add_argument("--timezone", default="America/New_York", help="IANA timezone for scheduled events")
    parser.add_argument("--time", type=parse_clock, default=time(14, 0), help="Local start time, HH:MM")
    parser.add_argument("--weekday", choices=sorted(WEEKDAYS), default="thursday", help="Weekday for generated schedules")
    parser.add_argument("--weeks", type=int, default=3, help="Number of weekly events when --dates/--range are omitted")
    parser.add_argument("--dates", help="Comma-separated YYYY-MM-DD dates")
    parser.add_argument("--range", help="Inclusive date range START..END; weekly matching --weekday dates are used")
    parser.add_argument("--visibility", default=None, help="Override visibility; defaults to reference event visibility")
    parser.add_argument("--meeting-url", help="Optional livestream/meeting URL; omitted unless explicitly provided")
    parser.add_argument("--execute", action="store_true", help="Actually create events; omit for dry run")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.environ.get("LUMA_API_KEY")
    if not api_key:
        print("Missing LUMA_API_KEY in environment or .env", file=sys.stderr)
        return 2

    reference_url = args.reference_url or os.environ.get("LUMA_REFERENCE_URL")
    if not reference_url:
        print(
            "Missing reference event URL. Pass --reference-url or set LUMA_REFERENCE_URL.",
            file=sys.stderr,
        )
        return 2

    slug = slug_from_luma_url(reference_url)
    entity = request_json(f"/v1/entity/lookup?{urllib.parse.urlencode({'slug': slug})}", api_key)
    reference_id = ((entity.get("entity") or {}).get("event") or {}).get("id")
    if not reference_id:
        print(f"Could not resolve reference event: {reference_url}", file=sys.stderr)
        return 1

    reference_event = request_json(f"/v1/event/get?{urllib.parse.urlencode({'id': reference_id})}", api_key)["event"]
    duration = event_duration(reference_event)
    schedule = build_schedule(args, duration)
    title = args.title or reference_event["name"]
    visibility = args.visibility or reference_event.get("visibility") or "public"

    planned_payloads = []
    for item in schedule:
        payload = {
            "name": title,
            "description_md": reference_event.get("description_md") or reference_event.get("description") or "",
            "cover_url": reference_event.get("cover_url"),
            "start_at": item.start.isoformat(),
            "end_at": item.end.isoformat(),
            "timezone": args.timezone,
            "visibility": visibility,
        }
        if args.meeting_url:
            payload["meeting_url"] = args.meeting_url
        planned_payloads.append(payload)

    if not args.execute:
        print(json.dumps({"dry_run": True, "would_create": planned_payloads}, indent=2, ensure_ascii=False))
        return 0

    created = []
    for payload in planned_payloads:
        response = request_json("/v1/event/create", api_key, method="POST", payload=payload)
        event = response.get("event", response)
        event_id = event.get("id") or event.get("api_id")
        created.append(
            {
                "id": event_id,
                "name": payload["name"],
                "start_at": payload["start_at"],
                "end_at": payload["end_at"],
                "timezone": payload["timezone"],
                "url": event.get("url"),
                "meeting_url_empty": not bool(payload.get("meeting_url")),
            }
        )

    ids = {event["id"] for event in created if event.get("id")}
    if ids:
        after = min(item.start for item in schedule) - timedelta(days=1)
        before = max(item.end for item in schedule) + timedelta(days=1)
        urls = public_urls(api_key, ids, after, before)
        for event in created:
            event["url"] = event["url"] or urls.get(event["id"])

    print(json.dumps({"created": created}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


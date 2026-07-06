#!/usr/bin/env python3
"""Append traffic + star data from fetch_metrics JSON to CSV files for historical tracking.

Usage:
    python store_traffic.py /tmp/repo_metrics.json

Writes to:
    reports/github-traffic/daily_traffic.csv
    reports/github-traffic/stars.csv

Deduplicates by date so it's safe to run repeatedly.
"""

import csv
import json
import os
import sys
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
)))))
TRAFFIC_DIR = os.path.join(REPO_ROOT, "reports", "github-traffic")

DAILY_CSV = os.path.join(TRAFFIC_DIR, "daily_traffic.csv")
DAILY_HEADERS = ["date", "views", "unique_views", "clones", "unique_clones"]

STARS_CSV = os.path.join(TRAFFIC_DIR, "stars.csv")
STARS_HEADERS = ["date", "stars"]

REFERRERS_CSV = os.path.join(TRAFFIC_DIR, "referrers.csv")
REFERRERS_HEADERS = ["snapshot_date", "referrer", "views", "unique_views"]

PATHS_CSV = os.path.join(TRAFFIC_DIR, "popular_paths.csv")
PATHS_HEADERS = ["snapshot_date", "path", "title", "views", "unique_views"]


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def read_existing_csv(path: str) -> list[dict]:
    """Read existing CSV rows as dicts. Returns empty list if file doesn't exist."""
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: str, headers: list[str], rows: list[dict]) -> None:
    """Write rows to CSV, creating parent directories if needed."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def store_daily_traffic(data: dict) -> int:
    """Append daily view/clone data. Returns count of new rows added."""
    # Support both old format (nested under traffic.views.daily) and new format (daily_traffic dict)
    daily_traffic = data.get("daily_traffic", {})
    if daily_traffic:
        # New format: {date: {views, unique_views, clones, unique_clones}}
        views_daily = [{"date": d, "count": v["views"], "uniques": v["unique_views"]} for d, v in daily_traffic.items()]
        clones_daily = [{"date": d, "count": v["clones"], "uniques": v["unique_clones"]} for d, v in daily_traffic.items()]
    else:
        # Old format
        traffic = data.get("traffic", {})
        views_daily = traffic.get("views", {}).get("daily", []) if traffic.get("views") else []
        clones_daily = traffic.get("clones", {}).get("daily", []) if traffic.get("clones") else []

    # Build a map of date -> {views, unique_views, clones, unique_clones}
    daily_map = {}
    for v in views_daily:
        d = v["date"]
        daily_map.setdefault(d, {"date": d, "views": 0, "unique_views": 0, "clones": 0, "unique_clones": 0})
        daily_map[d]["views"] = v["count"]
        daily_map[d]["unique_views"] = v["uniques"]

    for c in clones_daily:
        d = c["date"]
        daily_map.setdefault(d, {"date": d, "views": 0, "unique_views": 0, "clones": 0, "unique_clones": 0})
        daily_map[d]["clones"] = c["count"]
        daily_map[d]["unique_clones"] = c["uniques"]

    if not daily_map:
        log("No daily traffic data to store.")
        return 0

    # Read existing and merge
    existing = read_existing_csv(DAILY_CSV)
    existing_dates = {row["date"] for row in existing}

    new_rows = []
    for date_str in sorted(daily_map.keys()):
        if date_str not in existing_dates:
            new_rows.append(daily_map[date_str])

    if not new_rows:
        log(f"Daily traffic: all {len(daily_map)} dates already recorded.")
        return 0

    all_rows = existing + new_rows
    all_rows.sort(key=lambda r: r["date"])
    write_csv(DAILY_CSV, DAILY_HEADERS, all_rows)
    log(f"Daily traffic: added {len(new_rows)} new rows ({new_rows[0]['date']} to {new_rows[-1]['date']})")
    return len(new_rows)


def store_stars(data: dict) -> int:
    """Append star count snapshot. Returns 1 if added, 0 if already recorded."""
    stars = data.get("stars", 0)
    if not stars:
        log("No star count to store.")
        return 0

    snapshot_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    existing = read_existing_csv(STARS_CSV)
    existing_dates = {row["date"] for row in existing}

    if snapshot_date in existing_dates:
        log(f"Stars: snapshot for {snapshot_date} already recorded.")
        return 0

    new_row = {"date": snapshot_date, "stars": stars}
    all_rows = existing + [new_row]
    all_rows.sort(key=lambda r: r["date"])
    write_csv(STARS_CSV, STARS_HEADERS, all_rows)
    log(f"Stars: recorded {stars} for {snapshot_date}")
    return 1


def store_referrers(data: dict) -> int:
    """Append referrer snapshot. One snapshot per day."""
    referrers = data.get("referrers", [])
    if not referrers:
        log("No referrer data to store.")
        return 0

    snapshot_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    existing = read_existing_csv(REFERRERS_CSV)
    if snapshot_date in {row["snapshot_date"] for row in existing}:
        log(f"Referrers: snapshot for {snapshot_date} already recorded.")
        return 0

    new_rows = [
        {"snapshot_date": snapshot_date, "referrer": r["referrer"], "views": r["count"], "unique_views": r["uniques"]}
        for r in referrers
    ]
    all_rows = existing + new_rows
    all_rows.sort(key=lambda r: (r["snapshot_date"], r["referrer"]))
    write_csv(REFERRERS_CSV, REFERRERS_HEADERS, all_rows)
    log(f"Referrers: added {len(new_rows)} rows for {snapshot_date}")
    return len(new_rows)


def store_paths(data: dict) -> int:
    """Append popular paths snapshot. One snapshot per day."""
    paths = data.get("paths", [])
    if not paths:
        log("No popular paths data to store.")
        return 0

    snapshot_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    existing = read_existing_csv(PATHS_CSV)
    if snapshot_date in {row["snapshot_date"] for row in existing}:
        log(f"Paths: snapshot for {snapshot_date} already recorded.")
        return 0

    new_rows = [
        {"snapshot_date": snapshot_date, "path": p["path"], "title": p["title"], "views": p["count"], "unique_views": p["uniques"]}
        for p in paths
    ]
    all_rows = existing + new_rows
    all_rows.sort(key=lambda r: (r["snapshot_date"], r["path"]))
    write_csv(PATHS_CSV, PATHS_HEADERS, all_rows)
    log(f"Paths: added {len(new_rows)} rows for {snapshot_date}")
    return len(new_rows)


def main():
    if len(sys.argv) < 2:
        log("Usage: store_traffic.py <metrics_json_path>")
        sys.exit(1)

    json_path = sys.argv[1]
    with open(json_path) as f:
        data = json.load(f)

    daily_added = store_daily_traffic(data)
    stars_added = store_stars(data)
    referrer_added = store_referrers(data)
    paths_added = store_paths(data)

    log(f"Storage complete: {daily_added} daily, {stars_added} star, {referrer_added} referrer, {paths_added} path rows added.")


if __name__ == "__main__":
    main()

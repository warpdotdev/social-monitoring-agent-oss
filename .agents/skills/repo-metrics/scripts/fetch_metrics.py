#!/usr/bin/env python3
"""Fetch GitHub metrics for a repository. Outputs JSON to stdout."""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

GITHUB_API = "https://api.github.com"
INTERNAL_ASSOCIATIONS = {"MEMBER", "OWNER", "COLLABORATOR"}
FIRST_TIMER_ASSOCIATIONS = {"FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER"}

# Set during main() — True if using `gh` CLI, False if using a token
USE_GH_CLI = False


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def _gh_cli_request(path: str, accept: str | None = None) -> tuple:
    """Make a GitHub API request via `gh api`. Returns (status_code, parsed_json | None)."""
    import subprocess

    api_path = path if not path.startswith("https://") else path.replace(GITHUB_API, "")
    cmd = ["gh", "api", api_path]
    if accept:
        cmd.extend(["-H", f"Accept: {accept}"])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode == 0 and result.stdout.strip():
            return 200, json.loads(result.stdout)
        # gh api returns exit code 1 for HTTP errors, parse stderr for status
        stderr = result.stderr.strip()
        if "HTTP 403" in stderr or "403" in stderr:
            log(f"  403 Forbidden via gh cli for {api_path}")
            return 403, None
        if "HTTP 404" in stderr or "404" in stderr:
            return 404, None
        if "HTTP 202" in stderr or "202" in stderr:
            return 202, None
        if result.returncode != 0:
            log(f"  gh api error for {api_path}: {stderr[:200]}")
            return 500, None
        return 204, None
    except subprocess.TimeoutExpired:
        log(f"  gh api timed out for {api_path}")
        return 500, None


def _token_request(path: str, token: str, accept: str | None = None) -> tuple:
    """Make a GitHub API request via urllib. Returns (status_code, parsed_json | None)."""
    url = path if path.startswith("https://") else f"{GITHUB_API}{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": accept or "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "repo-metrics/1.0",
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req) as resp:
            body = resp.read()
            return resp.status, json.loads(body) if body else None
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        log(f"  HTTP {e.code} for {url}: {body[:200]}")
        return e.code, None


def gh_request(path: str, token: str, accept: str | None = None) -> tuple:
    """Route to gh CLI or token-based request."""
    if USE_GH_CLI:
        return _gh_cli_request(path, accept)
    return _token_request(path, token, accept)


def gh_get(path: str, token: str, accept: str | None = None):
    """GET with retry for 202 (stats computing) responses."""
    for attempt in range(4):
        status, data = gh_request(path, token, accept)
        if status == 200:
            return data
        if status == 202:
            wait = 5 * (attempt + 1)
            log(f"  Stats computing (202), retrying in {wait}s... (attempt {attempt + 1}/3)")
            time.sleep(wait)
            continue
        if status == 403:
            log(f"  403 Forbidden — token may lack required permissions for {path}")
            return None
        if status == 204:
            return None
        return None
    log(f"  Gave up after retries for {path}")
    return None


def gh_search(query: str, token: str) -> list:
    """Search issues/PRs, paginating up to 1000 results."""
    items = []
    page = 1
    while True:
        encoded = urllib.parse.quote(query, safe="")
        path = f"/search/issues?q={encoded}&per_page=100&page={page}"
        status, data = gh_request(path, token)
        if status != 200 or not data:
            break
        items.extend(data.get("items", []))
        if len(items) >= data.get("total_count", 0) or len(data.get("items", [])) < 100:
            break
        page += 1
        time.sleep(2)  # respect search rate limit
    return items


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _monday_of(d: datetime) -> str:
    """Return the Monday (ISO) of the week containing date d."""
    return (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")


def _week_ranges(start: str, end: str) -> list[tuple[str, str, str]]:
    """Split a date range into Mon–Sun weeks. Returns [(label, mon, sun), ...]."""
    s = datetime.strptime(start, "%Y-%m-%d")
    e = datetime.strptime(end, "%Y-%m-%d")
    # Align to Monday
    s = s - timedelta(days=s.weekday())
    weeks = []
    while s < e:
        sun = s + timedelta(days=6)
        label = f"{s.strftime('%b %d')}–{sun.strftime('%b %d')}"
        weeks.append((label, s.strftime("%Y-%m-%d"), sun.strftime("%Y-%m-%d")))
        s += timedelta(days=7)
    return weeks


def _is_human(user_login: str, user_type: str) -> bool:
    return user_type != "Bot" and not user_login.endswith("[bot]")


def _search_count(owner: str, repo: str, token: str, kind: str, verb: str, start: str, end: str) -> int:
    """Run a search query and return total_count. kind=pr|issue, verb=created|updated."""
    query = f"repo:{owner}/{repo} is:{kind} {verb}:{start}..{end}"
    encoded = urllib.parse.quote(query, safe="")
    path = f"/search/issues?q={encoded}&per_page=1"
    status, data = gh_request(path, token)
    if status == 200 and data:
        return data.get("total_count", 0)
    return 0


# ---------------------------------------------------------------------------
# Data fetchers
# ---------------------------------------------------------------------------

def fetch_stars(owner: str, repo: str, token: str) -> int:
    log("Fetching star count...")
    data = gh_get(f"/repos/{owner}/{repo}", token)
    return data.get("stargazers_count", 0) if data else 0


def fetch_daily_traffic(owner: str, repo: str, token: str) -> dict:
    """Fetch daily views/clones + referrers/paths (all expire after 14 days)."""
    log("Fetching traffic data...")
    views = gh_get(f"/repos/{owner}/{repo}/traffic/views?per=day", token)
    clones = gh_get(f"/repos/{owner}/{repo}/traffic/clones?per=day", token)
    referrers = gh_get(f"/repos/{owner}/{repo}/traffic/popular/referrers", token)
    paths = gh_get(f"/repos/{owner}/{repo}/traffic/popular/paths", token)

    daily = {}  # date -> {views, unique_views, clones, unique_clones}

    if views:
        for v in views.get("views", []):
            d = v["timestamp"][:10]
            daily.setdefault(d, {"views": 0, "unique_views": 0, "clones": 0, "unique_clones": 0})
            daily[d]["views"] = v["count"]
            daily[d]["unique_views"] = v["uniques"]

    if clones:
        for c in clones.get("clones", []):
            d = c["timestamp"][:10]
            daily.setdefault(d, {"views": 0, "unique_views": 0, "clones": 0, "unique_clones": 0})
            daily[d]["clones"] = c["count"]
            daily[d]["unique_clones"] = c["uniques"]

    return {
        "daily": daily,
        "referrers": referrers or [],
        "paths": paths or [],
    }


def fetch_weekly_search_counts(owner: str, repo: str, token: str, weeks: list) -> dict:
    """For each week, fetch new/active PRs and issues via search API."""
    results = {}
    for label, mon, sun in weeks:
        log(f"Fetching search counts for {label}...")
        results[mon] = {
            "new_prs": _search_count(owner, repo, token, "pr", "created", mon, sun),
            "active_prs": _search_count(owner, repo, token, "pr", "updated", mon, sun),
            "new_issues": _search_count(owner, repo, token, "issue", "created", mon, sun),
            "active_issues": _search_count(owner, repo, token, "issue", "updated", mon, sun),
        }
        time.sleep(1)  # respect search rate limit
    return results


def fetch_weekly_contributors(owner: str, repo: str, token: str, start: str, weeks: list) -> dict:
    """Count unique human contributors per week from issue/PR authors + commenters."""
    log("Fetching contributors (issue/PR authors + commenters)...")

    # Collect issue and PR authors per week via search
    week_users = {mon: set() for _, mon, _ in weeks}

    for label, mon, sun in weeks:
        for kind in ("issue", "pr"):
            query = f"repo:{owner}/{repo} is:{kind} created:{mon}..{sun}"
            items = gh_search(query, token)
            for item in items:
                user = item.get("user", {})
                if _is_human(user.get("login", ""), user.get("type", "")):
                    week_users[mon].add(user["login"])

    # Fetch comments since the start of the period
    log("Fetching issue/PR comments...")
    page = 1
    while True:
        path = f"/repos/{owner}/{repo}/issues/comments?since={start}T00:00:00Z&per_page=100&sort=created&direction=asc&page={page}"
        status, data = gh_request(path, token)
        if status != 200 or not data or len(data) == 0:
            break
        for comment in data:
            user = comment.get("user", {})
            if not _is_human(user.get("login", ""), user.get("type", "")):
                continue
            created = comment.get("created_at", "")[:10]
            for _, mon, sun in weeks:
                if mon <= created <= sun:
                    week_users[mon].add(user["login"])
                    break
        if len(data) < 100:
            break
        page += 1
        time.sleep(0.5)

    return {mon: len(users) for mon, users in week_users.items()}


def main():
    parser = argparse.ArgumentParser(description="Fetch GitHub repo metrics")
    parser.add_argument("--owner", default=os.environ.get("GITHUB_REPO_OWNER", "your-org"), help="Repo owner (defaults to $GITHUB_REPO_OWNER)")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPO_NAME", "your-repo"), help="Repo name (defaults to $GITHUB_REPO_NAME)")
    parser.add_argument("--days", type=int, default=14, help="Lookback period in days")
    args = parser.parse_args()

    global USE_GH_CLI

    # Priority: explicit token env var > gh CLI > error
    token = os.environ.get("GITHUB_TOKEN_FOR_REPO_STATS_IN_BUZZ") or os.environ.get("GITHUB_TOKEN")
    if token:
        log("Using token-based authentication")
    else:
        # Check if gh CLI is available and authenticated
        import subprocess
        try:
            result = subprocess.run(
                ["gh", "auth", "status"], capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                USE_GH_CLI = True
                token = "unused"  # placeholder, gh CLI handles auth
                log("Using gh CLI for authentication")
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

    if not token:
        log("ERROR: No auth available. Set GITHUB_TOKEN_FOR_REPO_STATS_IN_BUZZ or install/auth gh CLI.")
        sys.exit(1)

    now = datetime.now(timezone.utc)
    end_date = now.strftime("%Y-%m-%d")
    start_date = (now - timedelta(days=args.days)).strftime("%Y-%m-%d")

    log(f"Fetching metrics for {args.owner}/{args.repo} ({start_date} to {end_date})")

    weeks = _week_ranges(start_date, end_date)
    log(f"Weeks: {[label for label, _, _ in weeks]}")

    stars = fetch_stars(args.owner, args.repo, token)
    traffic = fetch_daily_traffic(args.owner, args.repo, token)
    daily_traffic = traffic["daily"]
    search_counts = fetch_weekly_search_counts(args.owner, args.repo, token, weeks)
    contributor_counts = fetch_weekly_contributors(args.owner, args.repo, token, start_date, weeks)

    # Aggregate traffic into weeks
    week_data = []
    for label, mon, sun in weeks:
        # Sum daily traffic for this week
        pageviews = 0
        unique_visitors = 0
        unique_clones = 0
        for date_str in sorted(daily_traffic.keys()):
            if mon <= date_str <= sun:
                d = daily_traffic[date_str]
                pageviews += d["views"]
                unique_visitors += d["unique_views"]
                unique_clones += d["unique_clones"]

        sc = search_counts.get(mon, {})
        week_data.append({
            "label": label,
            "week_start": mon,
            "week_end": sun,
            "pageviews": pageviews,
            "unique_visitors": unique_visitors,
            "unique_clones": unique_clones,
            "contributors": contributor_counts.get(mon, 0),
            "new_prs": sc.get("new_prs", 0),
            "active_prs": sc.get("active_prs", 0),
            "new_issues": sc.get("new_issues", 0),
            "active_issues": sc.get("active_issues", 0),
        })

    result = {
        "repo": f"{args.owner}/{args.repo}",
        "period_start": start_date,
        "period_end": end_date,
        "period_days": args.days,
        "fetched_at": now.isoformat(),
        "stars": stars,
        "daily_traffic": daily_traffic,
        "referrers": traffic["referrers"],
        "paths": traffic["paths"],
        "weeks": week_data,
    }

    json.dump(result, sys.stdout, indent=2)
    print(file=sys.stdout)  # trailing newline
    log("Done.")


if __name__ == "__main__":
    main()

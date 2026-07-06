#!/usr/bin/env python3
"""Find external GitHub contributors worth relationship-building attention.

The script produces compact candidate data for an agent or human to review. It
is intentionally a decision-support tool, not an automatic ranking authority.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


LOW_SUBSTANCE_RE = re.compile(
    r"\b(typo|typos|spelling|grammar|grammatical|comment|comments|doc comment|"
    r"readme|markdown formatting|bullet style|formatting|whitespace|broken link|"
    r"attribute|attribution)\b",
    re.IGNORECASE,
)

# Keywords that suggest a PR is substantive. Customize for your product.
STRONG_SUBSTANCE_RE = re.compile(
    r"\b(feature|integration|api|sdk|plugin|auth|oauth|security|privacy|secret|"
    r"permission|i18n|localization|platform|performance|crash|panic|memory|"
    r"latency|reliability|workflow|settings|config|migration|schema|"
    r"accessibility|error handling)\b",
    re.IGNORECASE,
)

GENERAL_ACTION_RE = re.compile(
    r"\b(fix|feat|feature|add|support|enable|preserve|prevent|avoid|surface|"
    r"recognize|detect|escape|persist|refresh|coerce|query|forward|remember)\b",
    re.IGNORECASE,
)

NORMAL_OPEN_STATES = {
    "review required",
    "waiting for final review / merge",
    "manual testing proof or visual evidence requested",
}

CONTRIBUTOR_ACTIONABLE_OPEN_CONCERNS = {
    "draft",
    "merge conflicts",
    "changes requested",
    "non-success checks",
    "issue-state enforcement / not ready-to-implement",
    "issue-state enforcement / not ready-to-spec",
    "CLA identity issue",
}

# Contribution themes and their keyword patterns. Customize for your product's areas.
THEME_PATTERNS = [
    ("core features", re.compile(r"\b(feature|add|support|capability|enable|new)\b", re.IGNORECASE)),
    ("integrations", re.compile(r"\b(integration|api|sdk|plugin|webhook|connector|import|export)\b", re.IGNORECASE)),
    ("platform support", re.compile(r"\b(windows|linux|macos|mobile|browser|cross-platform|i18n|localization)\b", re.IGNORECASE)),
    ("settings / config", re.compile(r"\b(settings|config|preference|profile|option)\b", re.IGNORECASE)),
    ("security / privacy", re.compile(r"\b(security|privacy|secret|redact|token|permission|auth)\b", re.IGNORECASE)),
    ("performance / reliability", re.compile(r"\b(crash|panic|performance|memory|latency|reconnect|render|reliability|preserve|persist)\b", re.IGNORECASE)),
    ("docs / tooling", re.compile(r"\b(readme|docs|documentation|ci|build|tooling|script)\b", re.IGNORECASE)),
    ("UI polish", re.compile(r"\b(ui|ux|button|menu|dialog|tooltip|icon|panel|view|color|layout)\b", re.IGNORECASE)),
]
PROGRESS_ENABLED = True
DEFAULT_MIN_MEANINGFUL_MERGED = 2
DEFAULT_MIN_MEANINGFUL_OPEN = 2
DEFAULT_ISSUE_ACTIVITY_TOP_N = 25


def progress(message: str) -> None:
    if not PROGRESS_ENABLED:
        return
    timestamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    print(f"[{timestamp}] {message}", file=sys.stderr, flush=True)


@dataclass
class SearchNote:
    query: str
    total_count: int
    fetched_count: int
    note: str | None = None


@dataclass
class SearchResult:
    items: list[dict[str, Any]] = field(default_factory=list)
    notes: list[SearchNote] = field(default_factory=list)


@dataclass
class GitHub:
    repo: str
    rate_limit_wait: bool = True
    max_rate_limit_wait_seconds: int = 3600

    def run(self, args: list[str], *, allow_failure: bool = False) -> str:
        for attempt in range(2):
            result = subprocess.run(["gh", *args], capture_output=True, text=True)
            if result.returncode == 0:
                return result.stdout
            detail = result.stderr.strip() or result.stdout.strip()
            if self.rate_limit_wait and "rate limit" in detail.lower() and attempt == 0:
                wait_seconds = self.rate_limit_wait_seconds()
                if wait_seconds <= self.max_rate_limit_wait_seconds:
                    progress(f"GitHub rate limit reached; waiting {wait_seconds}s before retrying")
                    time.sleep(wait_seconds)
                    continue
                progress(
                    "GitHub rate limit reached, but reset is beyond "
                    f"--max-rate-limit-wait-seconds ({wait_seconds}s > {self.max_rate_limit_wait_seconds}s)"
                )
            if allow_failure:
                return ""
            command = " ".join(["gh", *args])
            raise RuntimeError(f"{command}: {detail}")
        return ""

    def rate_limit_wait_seconds(self) -> int:
        result = subprocess.run(["gh", "api", "/rate_limit"], capture_output=True, text=True)
        if result.returncode != 0 or not result.stdout.strip():
            return 60
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            return 60
        now = int(time.time())
        waits: list[int] = []
        for resource_name in ("search", "core", "graphql"):
            resource = ((data.get("resources") or {}).get(resource_name) or {})
            if resource.get("remaining") == 0 and resource.get("reset"):
                waits.append(max(1, int(resource["reset"]) - now + 5))
        return max(waits) if waits else 60

    def api(self, path: str, *, allow_failure: bool = False) -> Any:
        out = self.run(["api", path], allow_failure=allow_failure)
        if not out.strip():
            return None
        return json.loads(out)

    def graphql(self, query: str, fields: dict[str, str], *, allow_failure: bool = False) -> Any:
        args = ["api", "graphql", "-f", f"query={query}"]
        for key, value in fields.items():
            args.extend(["-F", f"{key}={value}"])
        out = self.run(args, allow_failure=allow_failure)
        if not out.strip():
            return None
        return json.loads(out)

    def search_page(self, query: str, *, page: int = 1, sort: str = "updated") -> dict[str, Any]:
        path = "/search/issues?" + urllib.parse.urlencode(
            {
                "q": query,
                "per_page": 100,
                "page": page,
                "sort": sort,
                "order": "desc",
            }
        )
        return self.api(path)


    def search_windowed(
        self,
        base_query: str,
        qualifier: str,
        start: date,
        end: date,
        *,
        sort: str,
    ) -> SearchResult:
        """Search all results by recursively splitting date windows that hit caps."""
        query = f"{base_query} {qualifier}:{start.isoformat()}..{end.isoformat()}"
        first = self.search_page(query, page=1, sort=sort)
        total = int(first.get("total_count", 0))
        window_days = (end - start).days
        progress(f"Search `{base_query}` {qualifier}:{start.isoformat()}..{end.isoformat()} returned {total} results")

        if total > 950 and window_days > 0:
            midpoint = start + timedelta(days=window_days // 2)
            progress(f"Splitting capped search window at {midpoint.isoformat()}")
            left = self.search_windowed(base_query, qualifier, start, midpoint, sort=sort)
            right = self.search_windowed(base_query, qualifier, midpoint + timedelta(days=1), end, sort=sort)
            return SearchResult(items=[*left.items, *right.items], notes=[*left.notes, *right.notes])

        items = list(first.get("items", []))
        pages = min(math.ceil(total / 100), 10)
        for page in range(2, pages + 1):
            items.extend(self.search_page(query, page=page, sort=sort).get("items", []))

        note = None
        if total > 1000:
            note = "One-day query still exceeded GitHub Search's 1,000-result cap; results may be incomplete."
        progress(f"Fetched {len(items)} items for `{base_query}` {qualifier}:{start.isoformat()}..{end.isoformat()}")
        return SearchResult(items=items, notes=[SearchNote(query, total, len(items), note)])

    def pr_view(self, number: int) -> dict[str, Any] | None:
        fields = ",".join(
            [
                "number",
                "title",
                "url",
                "author",
                "state",
                "isDraft",
                "mergeable",
                "reviewDecision",
                "statusCheckRollup",
                "createdAt",
                "updatedAt",
                "mergedAt",
                "closedAt",
                "additions",
                "deletions",
                "changedFiles",
                "labels",
                "comments",
                "reviews",
                "closingIssuesReferences",
            ]
        )
        out = self.run(
            ["pr", "view", str(number), "--repo", self.repo, "--json", fields],
            allow_failure=True,
        )
        if not out.strip():
            return None
        return json.loads(out)


def parse_date(value: str) -> date:
    return datetime.strptime(value, "%Y-%m-%d").date()


def is_bot(login: str, item: dict[str, Any] | None = None) -> bool:
    user_type = ((item or {}).get("user") or {}).get("type")
    return user_type == "Bot" or login.endswith("[bot]") or "bot" in login.lower()


def repo_owner(repo: str) -> str:
    return repo.split("/", 1)[0]


def repo_slug(repo: str) -> str:
    return repo.replace("/", "__")


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def default_output_path(output_dir: Path, repo: str, since: str, until: str, generated_at: datetime) -> Path:
    timestamp = generated_at.strftime("%Y%m%dT%H%M%SZ")
    return output_dir / repo_slug(repo) / f"{timestamp}__{since}_to_{until}.json"


def issue_url(repo: str, number: int) -> str:
    return f"https://github.com/{repo}/issues/{number}"


def check_org_membership(owner: str, login: str) -> bool:
    result = subprocess.run(
        ["gh", "api", f"/orgs/{owner}/members/{login}"],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def fetch_repo_collaborators(repo: str) -> set[str]:
    """Fetch all repo collaborators (write/admin/maintain) via the collaborators API.

    This requires the authenticated token to have repo admin or at least read
    access to the collaborator list. Returns a set of login names. Falls back
    to an empty set if the API call fails (e.g. insufficient permissions).
    """
    logins: set[str] = set()
    page = 1
    while True:
        result = subprocess.run(
            ["gh", "api", f"/repos/{repo}/collaborators?per_page=100&page={page}",
             "--jq", '.[].login'],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            if page == 1:
                progress(
                    f"Could not fetch repo collaborators for {repo} "
                    f"(may lack admin/read permissions): {result.stderr.strip()}"
                )
            break
        page_logins = [line.strip() for line in result.stdout.strip().splitlines() if line.strip()]
        if not page_logins:
            break
        logins.update(page_logins)
        if len(page_logins) < 100:
            break
        page += 1
    progress(f"Fetched {len(logins)} repo collaborators for {repo}")
    return logins


def profile_for(login: str, *, rate_limit_wait: bool = True, max_rate_limit_wait_seconds: int = 3600) -> dict[str, Any]:
    query = """
query($login:String!){
  user(login:$login){
    login name bio company location websiteUrl twitterUsername
    organizations(first:10){nodes{login}}
    repositories(first:8, ownerAffiliations:OWNER, orderBy:{field:STARGAZERS,direction:DESC}){
      nodes{nameWithOwner stargazerCount description isFork primaryLanguage{name}}
    }
    repositoriesContributedTo(first:8, contributionTypes:[COMMIT,PULL_REQUEST,ISSUE,REPOSITORY], includeUserRepositories:false, orderBy:{field:UPDATED_AT,direction:DESC}){
      nodes{nameWithOwner stargazerCount description primaryLanguage{name}}
    }
  }
}
"""
    gh = GitHub(
        repo="",
        rate_limit_wait=rate_limit_wait,
        max_rate_limit_wait_seconds=max_rate_limit_wait_seconds,
    )
    data = gh.graphql(query, {"login": login}, allow_failure=True)
    user = (((data or {}).get("data") or {}).get("user") or {})
    owned = []
    for repo in ((user.get("repositories") or {}).get("nodes") or []):
        if not repo.get("isFork"):
            owned.append(repo)
    user["repositories"] = {"nodes": owned}
    return user


def compact_profile(profile: dict[str, Any]) -> dict[str, Any]:
    def compact_repo(repo: dict[str, Any]) -> dict[str, Any]:
        return {
            "nameWithOwner": repo.get("nameWithOwner"),
            "stargazerCount": repo.get("stargazerCount"),
            "description": repo.get("description"),
            "primaryLanguage": ((repo.get("primaryLanguage") or {}).get("name")),
        }

    return {
        "login": profile.get("login"),
        "name": profile.get("name"),
        "bio": profile.get("bio"),
        "company": profile.get("company"),
        "location": profile.get("location"),
        "websiteUrl": profile.get("websiteUrl"),
        "twitterUsername": profile.get("twitterUsername"),
        "organizations": [
            org.get("login") for org in ((profile.get("organizations") or {}).get("nodes") or [])
        ],
        "owned_repositories": [
            compact_repo(repo) for repo in ((profile.get("repositories") or {}).get("nodes") or [])
        ],
        "recent_contributed_repositories": [
            compact_repo(repo)
            for repo in ((profile.get("repositoriesContributedTo") or {}).get("nodes") or [])
        ],
    }


def check_summary(checks: list[dict[str, Any]]) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    notable: list[str] = []
    for check in checks or []:
        state = check.get("state") or check.get("conclusion") or check.get("status") or "unknown"
        counts[state] += 1
        if state not in {"SUCCESS", "COMPLETED", "NEUTRAL", "SKIPPED"} and len(notable) < 5:
            notable.append(check.get("name") or check.get("workflowName") or "?")
    return {"counts": dict(counts), "notable_non_success": notable}


def text_snippets(items: list[dict[str, Any]], *, limit: int = 4) -> list[str]:
    snippets: list[str] = []
    for item in items[-limit:]:
        author_value = item.get("author")
        author = author_value.get("login") if isinstance(author_value, dict) else None
        if not author:
            author = ((item.get("user") or {}).get("login")) or "unknown"
        body = (item.get("body") or "").strip()
        if body:
            compact_body = re.sub(r"\s+", " ", body)
            snippets.append(f"{author}: {compact_body[:240]}")
    return snippets


def inferred_blockers(pr: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    if pr.get("isDraft"):
        blockers.append("draft")
    if pr.get("mergeable") == "CONFLICTING":
        blockers.append("merge conflicts")
    if pr.get("reviewDecision") == "CHANGES_REQUESTED":
        blockers.append("changes requested")
    elif pr.get("reviewDecision") == "REVIEW_REQUIRED":
        blockers.append("review required")
    elif pr.get("reviewDecision") == "APPROVED":
        blockers.append("waiting for final review / merge")

    checks = check_summary(pr.get("statusCheckRollup") or [])
    if checks["notable_non_success"]:
        blockers.append("non-success checks")

    visible_text_parts: list[str] = []
    visible_text_parts.extend(comment.get("body") or "" for comment in (pr.get("comments") or [])[-8:])
    visible_text_parts.extend(review.get("body") or "" for review in (pr.get("reviews") or [])[-8:])
    recent_text = " ".join(visible_text_parts).lower()

    if "not linked to an issue" in recent_text or "ready-to-implement" in recent_text:
        blockers.append("issue-state enforcement / not ready-to-implement")
    if "ready-to-spec" in recent_text:
        blockers.append("issue-state enforcement / not ready-to-spec")
    if "screen recording" in recent_text or "screenshot" in recent_text or "manual testing" in recent_text:
        blockers.append("manual testing proof or visual evidence requested")
    if "cla" in recent_text and "could not parse" in recent_text:
        blockers.append("CLA identity issue")

    # Preserve order while de-duping.
    return list(dict.fromkeys(blockers))


def substance_bucket(title: str) -> str:
    low = bool(LOW_SUBSTANCE_RE.search(title))
    strong = bool(STRONG_SUBSTANCE_RE.search(title))
    action = bool(GENERAL_ACTION_RE.search(title))
    if low and not strong:
        return "low"
    if strong and action:
        return "meaningful"
    if strong:
        return "meaningful"
    if action:
        return "unknown"
    return "unknown"


def compact_issue(repo: str, issue: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": issue.get("number"),
        "title": issue.get("title"),
        "url": issue.get("url") or issue_url(repo, issue["number"]),
    }

def compact_search_issue(repo: str, issue: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": issue.get("number"),
        "title": issue.get("title"),
        "url": issue.get("html_url") or issue_url(repo, issue["number"]),
        "state": issue.get("state"),
        "updated_at": issue.get("updated_at"),
        "labels": [label.get("name") for label in (issue.get("labels") or [])],
    }


def blank_issue_activity(reason: str | None = None) -> dict[str, Any]:
    activity = {
        "authored_issue_count": 0,
        "commented_issue_count": 0,
        "authored_issues": [],
        "recent_commented_issues": [],
    }
    if reason:
        activity["enrichment_note"] = reason
    return activity


def collect_issue_activity(gh: GitHub, repo: str, login: str, since: date, until: date) -> tuple[dict[str, Any], list[SearchNote]]:
    authored_query = f"repo:{repo} is:issue -is:pr author:{login}"
    commented_query = f"repo:{repo} is:issue -is:pr commenter:{login}"
    try:
        authored = gh.search_windowed(
            authored_query,
            "created",
            since,
            until,
            sort="created",
        )
    except RuntimeError as exc:
        progress(f"Issue author search failed for {login}; continuing without authored issue activity: {exc}")
        authored = SearchResult(
            notes=[
                SearchNote(
                    f"{authored_query} created:{since.isoformat()}..{until.isoformat()}",
                    0,
                    0,
                    f"Search failed: {exc}",
                )
            ]
        )
    try:
        commented = gh.search_windowed(
            commented_query,
            "updated",
            since,
            until,
            sort="updated",
        )
    except RuntimeError as exc:
        progress(f"Issue commenter search failed for {login}; continuing without commented issue activity: {exc}")
        commented = SearchResult(
            notes=[
                SearchNote(
                    f"{commented_query} updated:{since.isoformat()}..{until.isoformat()}",
                    0,
                    0,
                    f"Search failed: {exc}",
                )
            ]
        )
    authored_by_number = {item["number"]: item for item in authored.items}
    commented_by_number = {item["number"]: item for item in commented.items}
    return (
        {
            "authored_issue_count": len(authored_by_number),
            "commented_issue_count": len(commented_by_number),
            "authored_issues": [
                compact_search_issue(repo, item)
                for item in sorted(authored_by_number.values(), key=lambda issue: issue.get("updated_at") or "", reverse=True)[:10]
            ],
            "recent_commented_issues": [
                compact_search_issue(repo, item)
                for item in sorted(commented_by_number.values(), key=lambda issue: issue.get("updated_at") or "", reverse=True)[:10]
            ],
        },
        [*authored.notes, *commented.notes],
    )


def compact_pr(repo: str, pr: dict[str, Any]) -> dict[str, Any]:
    blockers = inferred_blockers(pr)
    return {
        "number": pr.get("number"),
        "title": pr.get("title"),
        "url": pr.get("url"),
        "state": pr.get("state"),
        "createdAt": pr.get("createdAt"),
        "updatedAt": pr.get("updatedAt"),
        "mergedAt": pr.get("mergedAt"),
        "closedAt": pr.get("closedAt"),
        "isDraft": pr.get("isDraft"),
        "mergeable": pr.get("mergeable"),
        "reviewDecision": pr.get("reviewDecision"),
        "additions": pr.get("additions"),
        "deletions": pr.get("deletions"),
        "changedFiles": pr.get("changedFiles"),
        "labels": [label.get("name") for label in (pr.get("labels") or [])],
        "substance_bucket": substance_bucket(pr.get("title") or ""),
        "check_summary": check_summary(pr.get("statusCheckRollup") or []),
        "inferred_blockers": blockers,
        "linked_issues": [compact_issue(repo, issue) for issue in (pr.get("closingIssuesReferences") or [])],
        "recent_comment_snippets": text_snippets(pr.get("comments") or [], limit=3),
        "recent_review_snippets": text_snippets(pr.get("reviews") or [], limit=3),
    }


def blocker_summary(open_prs: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for pr in open_prs:
        for blocker in pr.get("inferred_blockers", []):
            if blocker.startswith("non-success checks"):
                counts["non-success checks"] += 1
            else:
                counts[blocker] += 1
    return dict(counts)

def open_pr_concern_summary(open_prs: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for pr in open_prs:
        for blocker in pr.get("inferred_blockers", []):
            normalized = "non-success checks" if blocker.startswith("non-success checks") else blocker
            if normalized in CONTRIBUTOR_ACTIONABLE_OPEN_CONCERNS:
                counts[normalized] += 1
    return dict(counts)

def open_pr_normal_state_summary(open_prs: list[dict[str, Any]]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for pr in open_prs:
        for blocker in pr.get("inferred_blockers", []):
            if blocker in NORMAL_OPEN_STATES:
                counts[blocker] += 1
    return dict(counts)

def search_sources(item: dict[str, Any]) -> set[str]:
    return set(item.get("_search_sources") or [])


def is_search_item_merged(item: dict[str, Any]) -> bool:
    pull_request = item.get("pull_request") or {}
    return bool(pull_request.get("merged_at")) or "merged PRs in window" in search_sources(item)


def is_search_item_open(item: dict[str, Any]) -> bool:
    return item.get("state") == "open" or "open PRs updated in window" in search_sources(item)


def cheap_signal_counts(items: list[dict[str, Any]]) -> dict[str, int]:
    counts = {
        "total_search_hits": len(items),
        "likely_merged": 0,
        "likely_open": 0,
        "likely_meaningful_merged": 0,
        "likely_low_substance_merged": 0,
        "likely_meaningful_open": 0,
    }
    for item in items:
        bucket = substance_bucket(item.get("title") or "")
        if is_search_item_merged(item):
            counts["likely_merged"] += 1
            if bucket == "low":
                counts["likely_low_substance_merged"] += 1
            else:
                counts["likely_meaningful_merged"] += 1
        if is_search_item_open(item):
            counts["likely_open"] += 1
            if bucket != "low":
                counts["likely_meaningful_open"] += 1
    return counts


def qualifies_for_expensive_enrichment(
    cheap_counts: dict[str, int],
    *,
    min_meaningful_merged: int,
    min_meaningful_open: int,
) -> bool:
    return (
        cheap_counts.get("likely_meaningful_merged", 0) >= min_meaningful_merged
        or cheap_counts.get("likely_meaningful_open", 0) >= min_meaningful_open
    )


def pr_numbers(prs: list[dict[str, Any]]) -> list[int]:
    return [pr["number"] for pr in prs if pr.get("number") is not None]


def first_created_at(prs: list[dict[str, Any]]) -> str | None:
    values = sorted(pr.get("createdAt") for pr in prs if pr.get("createdAt"))
    return values[0] if values else None


def last_updated_at(prs: list[dict[str, Any]]) -> str | None:
    values = sorted(pr.get("updatedAt") for pr in prs if pr.get("updatedAt"))
    return values[-1] if values else None

def theme_matches(prs: list[dict[str, Any]], issue_activity: dict[str, Any]) -> list[str]:
    text_parts: list[str] = []
    for pr in prs:
        text_parts.append(pr.get("title") or "")
        text_parts.extend(pr.get("labels") or [])
        text_parts.extend(issue.get("title") or "" for issue in (pr.get("linked_issues") or []))
    for issue in (issue_activity.get("authored_issues") or []) + (issue_activity.get("recent_commented_issues") or []):
        text_parts.append(issue.get("title") or "")
        text_parts.extend(issue.get("labels") or [])
    text = " ".join(text_parts)
    themes = [name for name, pattern in THEME_PATTERNS if pattern.search(text)]
    return themes or ["needs human review"]


def contribution_style(counts: dict[str, int], issue_activity: dict[str, Any]) -> list[str]:
    styles: list[str] = []
    if counts.get("merged", 0) > 0:
        styles.append("has merged PRs")
    if counts.get("open", 0) > counts.get("merged", 0):
        styles.append("currently open-PR heavy")
    if counts.get("meaningful_open", 0) >= 2:
        styles.append("multiple meaningful open PRs")
    if issue_activity.get("authored_issue_count", 0) + issue_activity.get("commented_issue_count", 0) > counts.get("total_prs_seen", 0):
        styles.append("issue-discussion heavy relative to PR count")
    if counts.get("low_substance_merged", 0) and counts.get("meaningful_merged", 0) == 0:
        styles.append("mostly low-substance merged work so far")
    return styles or ["PR contributor with limited visible issue activity in this window"]


def collaboration_signals(open_prs: list[dict[str, Any]], issue_activity: dict[str, Any]) -> list[str]:
    blockers = Counter(
        "non-success checks" if blocker.startswith("non-success checks") else blocker
        for pr in open_prs
        for blocker in (pr.get("inferred_blockers") or [])
    )
    signals: list[str] = []
    if blockers.get("changes requested"):
        signals.append("has visible requested changes to address")
    if blockers.get("issue-state enforcement / not ready-to-implement") or blockers.get("issue-state enforcement / not ready-to-spec"):
        signals.append("may need guidance on <BRAND>'s issue/spec readiness process")
    if blockers.get("merge conflicts"):
        signals.append("has PRs needing rebase or conflict resolution")
    if blockers.get("non-success checks"):
        signals.append("has PRs with failing or incomplete checks")
    if blockers.get("CLA identity issue"):
        signals.append("has a CLA identity issue to resolve")
    if issue_activity.get("commented_issue_count", 0):
        signals.append("participates in issue discussions")
    return signals or ["no unusual contributor-actionable concern visible from recent metadata"]


def relationship_context(profile: dict[str, Any], themes: list[str]) -> list[str]:
    context: list[str] = []
    if profile.get("company"):
        context.append(f"company/profile affiliation: {profile.get('company')}")
    for repo in profile.get("owned_repositories", [])[:3]:
        stars = repo.get("stargazerCount") or 0
        if stars >= 25:
            context.append(f"owns {repo.get('nameWithOwner')} ({stars}★)")
    for repo in profile.get("recent_contributed_repositories", [])[:4]:
        name = repo.get("nameWithOwner") or ""
        stars = repo.get("stargazerCount") or 0
        if stars >= 1000 and not name.startswith("your-org/"):
            context.append(f"also contributes to {name} ({stars}★)")
    if themes and themes != ["needs human review"]:
        context.append(f"likely relevant to: {', '.join(themes[:3])}")
    return context


def summary_sentence(login: str, counts: dict[str, int], themes: list[str], issue_activity: dict[str, Any]) -> str:
    theme_text = ", ".join(themes[:3])
    parts = [
        f"{login} is showing contribution signal around {theme_text}",
        f"with {counts.get('meaningful_merged', 0)} meaningful merged PRs and {counts.get('meaningful_open', 0)} meaningful open PRs in this window",
    ]
    issue_count = issue_activity.get("authored_issue_count", 0) + issue_activity.get("commented_issue_count", 0)
    if issue_count:
        parts.append(f"plus visible activity on {issue_count} issues")
    return "; ".join(parts) + "."


def watch_next(counts: dict[str, int], open_prs: list[dict[str, Any]], issue_activity: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    concerns = open_pr_concern_summary(open_prs)
    if concerns:
        notes.append("watch whether contributor-actionable open PR concerns get resolved")
    if issue_activity.get("authored_issue_count", 0) or issue_activity.get("commented_issue_count", 0):
        notes.append("watch whether issue discussion turns into implementation or useful triage")
    notes.append("check whether the contributor has continued meaningful activity in the next weekly run")
    return notes


def human_context(login: str, profile: dict[str, Any], counts: dict[str, int], prs: list[dict[str, Any]], open_prs: list[dict[str, Any]], issue_activity: dict[str, Any]) -> dict[str, Any]:
    themes = theme_matches(prs, issue_activity)
    return {
        "summary": summary_sentence(login, counts, themes, issue_activity),
        "contribution_themes": themes,
        "contribution_style": contribution_style(counts, issue_activity),
        "issue_vs_pr_activity": {
            "summary": "issue-heavy" if issue_activity.get("authored_issue_count", 0) + issue_activity.get("commented_issue_count", 0) > counts.get("total_prs_seen", 0) else "PR-heavy or balanced",
            "authored_issue_count": issue_activity.get("authored_issue_count", 0),
            "commented_issue_count": issue_activity.get("commented_issue_count", 0),
            "prs_seen": counts.get("total_prs_seen", 0),
        },
        "collaboration_signals": collaboration_signals(open_prs, issue_activity),
        "relationship_context": relationship_context(profile, themes),
        "what_to_watch_next": watch_next(counts, open_prs, issue_activity),
    }


def recommended_action(counts: dict[str, int], open_prs: list[dict[str, Any]]) -> dict[str, str]:
    meaningful_merged = counts.get("meaningful_merged", 0)
    meaningful_open = counts.get("meaningful_open", 0)
    if meaningful_merged >= 2:
        return {
            "label": "outreach",
            "reason": "Multiple meaningful merged PRs make this a relationship-building candidate, subject to final human judgment against the current contributor cohort.",
        }
    if meaningful_open >= 2:
        return {
            "label": "monitor",
            "reason": "Visible meaningful open work; use human judgment to decide whether it is notable enough to mention this period.",
        }
    return {
        "label": "manual review",
        "reason": "The contributor passed configured thresholds but needs human judgment before any action.",
    }


def contributor_rollup(candidate: dict[str, Any]) -> dict[str, Any]:
    merged = candidate.get("merged_prs") or []
    open_prs = candidate.get("open_prs") or []
    closed_unmerged = candidate.get("closed_unmerged_prs") or []
    all_prs = [*merged, *open_prs, *closed_unmerged]
    recent_prs = sorted(all_prs, key=lambda pr: pr.get("updatedAt") or "", reverse=True)[:5]
    return {
        "login": candidate.get("login"),
        "profile_url": candidate.get("profile_url"),
        "human_context": candidate.get("human_context"),
        "recommended_action": candidate.get("recommended_action"),
        "counts": candidate.get("counts"),
        "open_pr_blocker_summary": candidate.get("open_pr_blocker_summary"),
        "open_pr_concern_summary": candidate.get("open_pr_concern_summary"),
        "open_pr_normal_state_summary": candidate.get("open_pr_normal_state_summary"),
        "first_pr_created_at": first_created_at(all_prs),
        "last_pr_updated_at": last_updated_at(all_prs),
        "merged_pr_numbers": pr_numbers(merged),
        "open_pr_numbers": pr_numbers(open_prs),
        "closed_unmerged_pr_numbers": pr_numbers(closed_unmerged),
        "recent_pr_titles": [
            {
                "number": pr.get("number"),
                "title": pr.get("title"),
                "state": pr.get("state"),
                "url": pr.get("url"),
                "updatedAt": pr.get("updatedAt"),
            }
            for pr in recent_prs
        ],
    }


def top_profile_signals(profile: dict[str, Any]) -> list[str]:
    signals: list[str] = []
    company = profile.get("company")
    if company:
        signals.append(f"company: {company}")
    for repo in profile.get("owned_repositories", [])[:3]:
        stars = repo.get("stargazerCount") or 0
        if stars >= 25:
            desc = repo.get("description") or ""
            signals.append(f"owns {repo.get('nameWithOwner')} ({stars}★): {desc[:100]}")
    for repo in profile.get("recent_contributed_repositories", [])[:5]:
        name = repo.get("nameWithOwner") or ""
        stars = repo.get("stargazerCount") or 0
        if stars >= 1000 and not name.startswith("your-org/"):
            signals.append(f"contributes to {name} ({stars}★)")
    return signals[:6]


def rough_sort_score(meaningful_merged: list[dict[str, Any]], meaningful_open: list[dict[str, Any]], low_merged: list[dict[str, Any]]) -> int:
    """A rough sort aid; final recommendations should still use judgment."""
    score = len(meaningful_merged) * 4 + len(meaningful_open)
    score -= len(low_merged) * 2
    for pr in meaningful_open:
        blockers = set(pr.get("inferred_blockers", []))
        normalized = {"non-success checks" if blocker.startswith("non-success checks") else blocker for blocker in blockers}
        if normalized & CONTRIBUTOR_ACTIONABLE_OPEN_CONCERNS:
            score -= 1
    return score


def collect_search_items(gh: GitHub, repo: str, since: date, until: date) -> tuple[dict[int, dict[str, Any]], list[SearchNote]]:
    search_specs = [
        ("all PRs created in window", f"repo:{repo} is:pr", "created", "created"),
        ("merged PRs in window", f"repo:{repo} is:pr is:merged", "merged", "updated"),
        ("open PRs updated in window", f"repo:{repo} is:pr is:open", "updated", "updated"),
        ("external-contributor PRs updated in window", f"repo:{repo} is:pr label:external-contributor", "updated", "updated"),
    ]
    by_number: dict[int, dict[str, Any]] = {}
    notes: list[SearchNote] = []
    for description, query, qualifier, sort in search_specs:
        progress(f"Collecting {description}")
        result = gh.search_windowed(query, qualifier, since, until, sort=sort)
        notes.extend(result.notes)
        for item in result.items:
            number = item["number"]
            previous = by_number.get(number)
            if previous:
                sources = set(previous.get("_search_sources") or [])
                sources.add(description)
                qualifiers = set(previous.get("_search_qualifiers") or [])
                qualifiers.add(qualifier)
                merged = {**previous, **item}
                merged["_search_sources"] = sorted(sources)
                merged["_search_qualifiers"] = sorted(qualifiers)
                by_number[number] = merged
            else:
                item = dict(item)
                item["_search_sources"] = [description]
                item["_search_qualifiers"] = [qualifier]
                by_number[number] = item
        progress(f"Collected {len(result.items)} items for {description}; {len(by_number)} unique PRs so far")
    return by_number, notes

def enrich_contributor(
    *,
    repo: str,
    index: int,
    total: int,
    login: str,
    items: list[dict[str, Any]],
    cheap_counts: dict[str, int],
    excluded_orgs: list[str],
    max_open_prs_per_candidate: int,
    min_meaningful_merged: int,
    min_meaningful_open: int,
    rate_limit_wait: bool,
    max_rate_limit_wait_seconds: int,
) -> dict[str, Any]:
    progress(
        f"[{index}/{total}] Fetching profile for {login} "
        f"after cheap prefilter ({len(items)} PR search hits)"
    )
    profile_raw = profile_for(
        login,
        rate_limit_wait=rate_limit_wait,
        max_rate_limit_wait_seconds=max_rate_limit_wait_seconds,
    )
    profile = compact_profile(profile_raw)
    company = (profile.get("company") or "").lower()
    bio = (profile.get("bio") or "").lower()
    public_orgs = {org.lower() for org in (profile.get("organizations") or []) if org}
    is_visible_org_member = any(check_org_membership(org, login) for org in excluded_orgs)
    excluded_org_hint = any(
        f"@{org}".lower() in company
        or org.lower() in company
        or f"@{org}".lower() in bio
        or org.lower() in public_orgs
        for org in excluded_orgs
    )
    internal_hint = is_visible_org_member or excluded_org_hint
    if internal_hint:
        progress(f"[{index}/{total}] Skipping {login}: internal org/profile hint")
        return {"status": "internal", "login": login}

    gh = GitHub(
        repo,
        rate_limit_wait=rate_limit_wait,
        max_rate_limit_wait_seconds=max_rate_limit_wait_seconds,
    )
    detailed_prs: list[dict[str, Any]] = []
    progress(f"[{index}/{total}] Fetching detailed PR metadata for {login}")
    for item in sorted(items, key=lambda pr: pr["number"], reverse=True):
        pr = gh.pr_view(item["number"])
        if pr:
            detailed_prs.append(compact_pr(repo, pr))

    merged = [pr for pr in detailed_prs if pr.get("mergedAt")]
    open_prs = [pr for pr in detailed_prs if pr.get("state") == "OPEN"]
    closed_unmerged = [pr for pr in detailed_prs if pr.get("state") == "CLOSED" and not pr.get("mergedAt")]
    meaningful_merged = [pr for pr in merged if pr.get("substance_bucket") in {"meaningful", "unknown"}]
    low_merged = [pr for pr in merged if pr.get("substance_bucket") == "low"]
    meaningful_open = [pr for pr in open_prs if pr.get("substance_bucket") in {"meaningful", "unknown"}]

    if (
        len(meaningful_merged) < min_meaningful_merged
        and len(meaningful_open) < min_meaningful_open
    ):
        progress(
            f"[{index}/{total}] Skipping {login} after detailed PR check: "
            f"{len(meaningful_merged)} meaningful merged, {len(meaningful_open)} meaningful open"
        )
        return {
            "status": "low_signal",
            "login": login,
            "cheap_counts": {
                **cheap_counts,
                "confirmed_meaningful_merged": len(meaningful_merged),
                "confirmed_meaningful_open": len(meaningful_open),
            },
        }

    counts = {
        "total_prs_seen": len(detailed_prs),
        "merged": len(merged),
        "meaningful_merged": len(meaningful_merged),
        "low_substance_merged": len(low_merged),
        "open": len(open_prs),
        "meaningful_open": len(meaningful_open),
        "closed_unmerged": len(closed_unmerged),
    }

    issue_activity = blank_issue_activity("Issue activity not collected before ranking.")
    score = rough_sort_score(meaningful_merged, meaningful_open, low_merged)
    candidate = {
        "_rough_sort_score": score,
        "login": login,
        "profile_url": f"https://github.com/{login}",
        "profile": profile,
        "_context_prs": detailed_prs,
        "_context_open_prs": open_prs,
        "human_context": human_context(login, profile, counts, detailed_prs, open_prs, issue_activity),
        "recommended_action": recommended_action(counts, open_prs),
        "issue_activity": issue_activity,
        "cheap_prefilter_counts": cheap_counts,
        "counts": counts,
        "top_profile_signals": top_profile_signals(profile),
        "open_pr_blocker_summary": blocker_summary(open_prs),
        "open_pr_concern_summary": open_pr_concern_summary(open_prs),
        "open_pr_normal_state_summary": open_pr_normal_state_summary(open_prs),
        "merged_prs": merged,
        "open_prs": open_prs[:max_open_prs_per_candidate],
        "closed_unmerged_prs": closed_unmerged[:5],
    }
    progress(
        f"[{index}/{total}] Added {login}: "
        f"{counts['meaningful_merged']} meaningful merged, {counts['meaningful_open']} meaningful open"
    )
    return {"status": "candidate", "login": login, "candidate": candidate}


def run_contributor_enrichment(
    contributors: list[tuple[int, str, list[dict[str, Any]], dict[str, int]]],
    *,
    total: int,
    repo: str,
    excluded_orgs: list[str],
    max_open_prs_per_candidate: int,
    min_meaningful_merged: int,
    min_meaningful_open: int,
    rate_limit_wait: bool,
    max_rate_limit_wait_seconds: int,
    workers: int,
) -> list[dict[str, Any]]:
    if not contributors:
        return []
    worker_count = max(1, min(workers, len(contributors)))
    if worker_count == 1:
        return [
            enrich_contributor(
                repo=repo,
                index=index,
                total=total,
                login=login,
                items=items,
                cheap_counts=cheap_counts,
                excluded_orgs=excluded_orgs,
                max_open_prs_per_candidate=max_open_prs_per_candidate,
                min_meaningful_merged=min_meaningful_merged,
                min_meaningful_open=min_meaningful_open,
                rate_limit_wait=rate_limit_wait,
                max_rate_limit_wait_seconds=max_rate_limit_wait_seconds,
            )
            for index, login, items, cheap_counts in contributors
        ]

    progress(f"Enriching {len(contributors)} contributors with {worker_count} worker(s)")
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        future_to_login = {
            executor.submit(
                enrich_contributor,
                repo=repo,
                index=index,
                total=total,
                login=login,
                items=items,
                cheap_counts=cheap_counts,
                excluded_orgs=excluded_orgs,
                max_open_prs_per_candidate=max_open_prs_per_candidate,
                min_meaningful_merged=min_meaningful_merged,
                min_meaningful_open=min_meaningful_open,
                rate_limit_wait=rate_limit_wait,
                max_rate_limit_wait_seconds=max_rate_limit_wait_seconds,
            ): login
            for index, login, items, cheap_counts in contributors
        }
        for completed, future in enumerate(as_completed(future_to_login), start=1):
            login = future_to_login[future]
            result = future.result()
            progress(
                f"[enrichment {completed}/{len(contributors)}] Completed {login}: {result['status']}"
            )
            results.append(result)
    return results


def main() -> int:
    global PROGRESS_ENABLED
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default="your-org/your-repo")
    parser.add_argument("--since", default=(date.today() - timedelta(days=30)).isoformat())
    parser.add_argument("--until", default=date.today().isoformat())
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=0,
        help="Limit candidates in the generated JSON. Default 0 means no limit; prefer the default for full top-contributor analysis.",
    )
    parser.add_argument("--max-open-prs-per-candidate", type=int, default=8)
    parser.add_argument(
        "--min-meaningful-merged",
        type=int,
        default=DEFAULT_MIN_MEANINGFUL_MERGED,
        help=(
            "Minimum likely meaningful merged PRs needed before expensive enrichment. "
            f"Default {DEFAULT_MIN_MEANINGFUL_MERGED}."
        ),
    )
    parser.add_argument(
        "--min-meaningful-open",
        type=int,
        default=DEFAULT_MIN_MEANINGFUL_OPEN,
        help=(
            "Minimum likely meaningful open PRs needed before expensive enrichment when merged work is below threshold. "
            f"Default {DEFAULT_MIN_MEANINGFUL_OPEN}."
        ),
    )
    parser.add_argument(
        "--issue-activity-mode",
        choices=["top", "all", "none"],
        default="top",
        help=(
            "Whether to run expensive issue author/commenter searches for top ranked candidates, all candidates, or none. "
            "Default top."
        ),
    )
    parser.add_argument(
        "--issue-activity-top-n",
        type=int,
        default=DEFAULT_ISSUE_ACTIVITY_TOP_N,
        help=f"When --issue-activity-mode=top, collect issue activity for this many ranked candidates. Default {DEFAULT_ISSUE_ACTIVITY_TOP_N}.",
    )
    parser.add_argument(
        "--enrichment-workers",
        type=int,
        default=4,
        help="Number of contributors to enrich concurrently after cheap prefiltering. Default 4; use 1 for serial execution.",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Optional directory for the generated JSON when --output is not set. Defaults to a temporary directory.",
    )
    parser.add_argument(
        "--exclude-org",
        action="append",
        default=[],
        help="Additional GitHub org login to treat as internal. Can be repeated.",
    )
    parser.add_argument(
        "--exclude-repo-collaborators",
        action=argparse.BooleanOptionalAction,
        default=True,
        help=(
            "Fetch the repo collaborators list (users with write/admin access) and "
            "exclude them as internal. On by default; use --no-exclude-repo-collaborators "
            "to disable. Requires the authenticated token to have sufficient repo permissions."
        ),
    )
    parser.add_argument("--output", help="Optional output path. Defaults to a timestamped JSON file under the system temp directory.")
    parser.add_argument("--quiet", action="store_true", help="Suppress progress output on stderr.")
    parser.add_argument(
        "--no-rate-limit-wait",
        action="store_true",
        help="Do not wait and retry when GitHub reports a rate limit.",
    )
    parser.add_argument(
        "--max-rate-limit-wait-seconds",
        type=int,
        default=3600,
        help="Maximum number of seconds to wait for a GitHub rate-limit reset before failing or recording partial data. Default 3600.",
    )
    args = parser.parse_args()
    PROGRESS_ENABLED = not args.quiet
    gh = GitHub(
        args.repo,
        rate_limit_wait=not args.no_rate_limit_wait,
        max_rate_limit_wait_seconds=args.max_rate_limit_wait_seconds,
    )
    owner = repo_owner(args.repo)
    excluded_orgs = sorted(set([owner, *args.exclude_org]))
    since = parse_date(args.since)
    until = parse_date(args.until)
    progress(f"Starting top contributor snapshot for {args.repo} from {args.since} to {args.until}")
    progress("Checking GitHub CLI authentication")

    subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, check=True)

    # Fetch repo collaborators for deterministic internal filtering.
    # The /repos/{owner}/{repo}/collaborators API returns all users with
    # write/admin/maintain access, including those with private org membership
    # that the per-user /orgs/{org}/members/{login} API cannot see.
    repo_collaborator_logins: set[str] = set()
    if args.exclude_repo_collaborators:
        progress("Fetching repo collaborators for deterministic internal filtering")
        repo_collaborator_logins = fetch_repo_collaborators(args.repo)

    pr_items_by_number, search_notes = collect_search_items(gh, args.repo, since, until)
    progress(f"Found {len(pr_items_by_number)} unique PRs before bot/internal filtering")

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    skipped_collaborators: list[str] = []
    for item in pr_items_by_number.values():
        login = item["user"]["login"]
        if is_bot(login, item):
            continue
        if login in repo_collaborator_logins:
            if login not in skipped_collaborators:
                skipped_collaborators.append(login)
            continue
        grouped[login].append(item)
    if skipped_collaborators:
        progress(
            f"Excluded {len(skipped_collaborators)} repo collaborators early: "
            f"{', '.join(sorted(skipped_collaborators)[:10])}"
            f"{'...' if len(skipped_collaborators) > 10 else ''}"
        )
    progress(f"Grouped PR activity across {len(grouped)} non-bot, non-collaborator contributors")

    candidates: list[dict[str, Any]] = []
    skipped_internal: list[str] = []
    skipped_low_signal: dict[str, dict[str, int]] = {}
    contributors_to_enrich: list[tuple[int, str, list[dict[str, Any]], dict[str, int]]] = []
    sorted_grouped = sorted(grouped.items(), key=lambda pair: len(pair[1]), reverse=True)
    for index, (login, items) in enumerate(sorted_grouped, start=1):
        cheap_counts = cheap_signal_counts(items)
        if not qualifies_for_expensive_enrichment(
            cheap_counts,
            min_meaningful_merged=args.min_meaningful_merged,
            min_meaningful_open=args.min_meaningful_open,
        ):
            skipped_low_signal[login] = cheap_counts
            progress(
                f"[{index}/{len(sorted_grouped)}] Skipping {login} before enrichment: "
                f"{cheap_counts['likely_meaningful_merged']} likely meaningful merged, "
                f"{cheap_counts['likely_meaningful_open']} likely meaningful open"
            )
            continue
        contributors_to_enrich.append((index, login, items, cheap_counts))

    for result in run_contributor_enrichment(
        contributors_to_enrich,
        total=len(sorted_grouped),
        repo=args.repo,
        excluded_orgs=excluded_orgs,
        max_open_prs_per_candidate=args.max_open_prs_per_candidate,
        min_meaningful_merged=args.min_meaningful_merged,
        min_meaningful_open=args.min_meaningful_open,
        rate_limit_wait=not args.no_rate_limit_wait,
        max_rate_limit_wait_seconds=args.max_rate_limit_wait_seconds,
        workers=args.enrichment_workers,
    ):
        if result["status"] == "candidate":
            candidates.append(result["candidate"])
        elif result["status"] == "internal":
            skipped_internal.append(result["login"])
        elif result["status"] == "low_signal":
            skipped_low_signal[result["login"]] = result["cheap_counts"]

    progress(f"Sorting {len(candidates)} qualifying contributors")
    candidates.sort(
        key=lambda candidate: (
            candidate["_rough_sort_score"],
            candidate["counts"]["meaningful_merged"],
            candidate["counts"]["meaningful_open"],
        ),
        reverse=True,
    )
    candidate_count_before_limit = len(candidates)
    if args.max_candidates > 0:
        candidates = candidates[: args.max_candidates]

    if args.issue_activity_mode != "none":
        if args.issue_activity_mode == "all":
            issue_activity_candidates = candidates
        else:
            issue_activity_candidates = candidates[: max(args.issue_activity_top_n, 0)]
        progress(
            f"Collecting issue activity for {len(issue_activity_candidates)} "
            f"candidate(s) with mode={args.issue_activity_mode}"
        )
        for index, candidate in enumerate(issue_activity_candidates, start=1):
            login = candidate["login"]
            progress(f"[issue {index}/{len(issue_activity_candidates)}] Collecting issue activity for {login}")
            issue_activity, issue_search_notes = collect_issue_activity(gh, args.repo, login, since, until)
            search_notes.extend(issue_search_notes)
            candidate["issue_activity"] = issue_activity
            candidate["human_context"] = human_context(
                login,
                candidate["profile"],
                candidate["counts"],
                candidate.get("_context_prs", []),
                candidate.get("_context_open_prs", []),
                issue_activity,
            )
            progress(
                f"[issue {index}/{len(issue_activity_candidates)}] Added issue activity for {login}: "
                f"{issue_activity['authored_issue_count']} authored, "
                f"{issue_activity['commented_issue_count']} commented"
            )
        if args.issue_activity_mode == "top" and len(issue_activity_candidates) < len(candidates):
            note = (
                f"Issue activity was collected only for the top {len(issue_activity_candidates)} "
                "ranked candidates; lower-ranked candidates retain PR/profile context only."
            )
            for candidate in candidates[len(issue_activity_candidates):]:
                candidate["issue_activity"] = blank_issue_activity(note)
                candidate["human_context"] = human_context(
                    candidate["login"],
                    candidate["profile"],
                    candidate["counts"],
                    candidate.get("_context_prs", []),
                    candidate.get("_context_open_prs", []),
                    candidate["issue_activity"],
                )
    else:
        progress("Skipping issue activity searches because --issue-activity-mode=none")
        for candidate in candidates:
            candidate["issue_activity"] = blank_issue_activity(
                "Issue activity searches skipped by --issue-activity-mode=none."
            )
            candidate["human_context"] = human_context(
                candidate["login"],
                candidate["profile"],
                candidate["counts"],
                candidate.get("_context_prs", []),
                candidate.get("_context_open_prs", []),
                candidate["issue_activity"],
            )

    for candidate in candidates:
        candidate.pop("_rough_sort_score", None)
        candidate.pop("_context_prs", None)
        candidate.pop("_context_open_prs", None)

    generated_at = utc_now()
    output_dir = Path(args.output_dir) if args.output_dir else Path(tempfile.gettempdir()) / "top-contributor-finder"
    output_path = Path(args.output) if args.output else default_output_path(output_dir, args.repo, args.since, args.until, generated_at)
    progress(f"Writing generated JSON to {output_path}")

    output = {
        "generated_at": generated_at.isoformat().replace("+00:00", "Z"),
        "output": {
            "path": str(output_path),
            "repo_slug": repo_slug(args.repo),
            "period_key": f"{args.since}_to_{args.until}",
            "retention": "temporary by default; commit only if the user explicitly requests saving this output",
        },
        "repo": args.repo,
        "since": args.since,
        "until": args.until,
        "run_parameters": {
            "repo": args.repo,
            "since": args.since,
            "until": args.until,
            "max_candidates": args.max_candidates,
            "max_open_prs_per_candidate": args.max_open_prs_per_candidate,
            "min_meaningful_merged": args.min_meaningful_merged,
            "min_meaningful_open": args.min_meaningful_open,
            "issue_activity_mode": args.issue_activity_mode,
            "issue_activity_top_n": args.issue_activity_top_n,
            "enrichment_workers": args.enrichment_workers,
            "exclude_org": args.exclude_org,
            "output_dir": args.output_dir,
            "output": args.output,
            "rate_limit_wait": not args.no_rate_limit_wait,
            "max_rate_limit_wait_seconds": args.max_rate_limit_wait_seconds,
        },
        "excluded_orgs": excluded_orgs,
        "excluded_repo_collaborators": sorted(skipped_collaborators),
        "excluded_repo_collaborators_count": len(skipped_collaborators),
        "notes": [
            "Bots, repo collaborators (write/admin), visible org members, and profile-affiliated users for excluded orgs were filtered.",
            "Repo collaborator filtering uses the /repos/{owner}/{repo}/collaborators API for deterministic results (requires repo-level token access).",
            "Hidden/private organization membership may not be detectable without org-level permissions; repo collaborator filtering covers this gap.",
            "Low-substance detection is heuristic; manually inspect before final outreach or reporting.",
            "Open PR normal process states and contributor-actionable concerns are inferred from GitHub metadata plus recent visible comments/reviews.",
            "Normal states such as review required, final review, or manual testing requests are retained as metadata but should not be treated as outreach blockers by default.",
            "Search results are date-windowed recursively to avoid GitHub Search's 1,000-result cap where possible.",
            "GitHub rate limits are waited and retried by default when the reset is within max_rate_limit_wait_seconds.",
            "Generated JSON is temporary by default; use it as report context for the current run rather than as a committed historical dependency.",
            "Use contributor_rollups to compute cumulative top contributors and identify recent activity from PR timestamps.",
            "Cheap PR-title/state prefiltering runs before profile, detailed PR, and issue enrichment to avoid expensive calls for low-signal contributors.",
            "Contributor profile/internal checks and detailed PR enrichment can run concurrently via enrichment_workers.",
            "Issue author/commenter searches are optional and may be limited to top-ranked candidates via run_parameters.",
        ],
        "search_notes": [note.__dict__ for note in search_notes],
        "skipped_internal_logins": sorted(set(skipped_internal)),
        "skipped_low_signal_logins": [
            {"login": login, "cheap_prefilter_counts": counts}
            for login, counts in sorted(skipped_low_signal.items())
        ],
        "candidate_count_before_limit": candidate_count_before_limit,
        "candidate_limit": args.max_candidates or None,
        "candidate_count": len(candidates),
        "contributor_rollups": [contributor_rollup(candidate) for candidate in candidates],
        "candidates": candidates,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {len(candidates)} candidates to {output_path}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)

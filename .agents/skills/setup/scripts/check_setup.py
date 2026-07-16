#!/usr/bin/env python3
"""Report setup readiness for this repo's skills.

Compares `.env` (and the process environment) against `.env.example`: a
variable counts as configured only when it is non-empty and different from
the placeholder value in `.env.example`. Also probes for optional CLI tools.

Uses only the Python standard library. Read-only: never modifies any file.

Usage:
    python3 .agents/skills/setup/scripts/check_setup.py [--repo-root PATH]
"""

import argparse
import os
import shutil
import subprocess
import sys

# Skill groups -> requirements. "vars" are all-required unless listed in
# "any_of" (where one match is enough). "tools" are required binaries.
GROUPS = [
    {
        "name": "No credentials needed",
        "skills": ["read-reddit-thread", "draft-brand-reply", "draft-brand-tweet", "reply-learning"],
        "vars": [],
        "any_of": [],
        "tools": [],
    },
    {
        "name": "GitHub (metrics, contributors, changelog)",
        "skills": ["repo-metrics", "top-contributor-finder", "changelog-social-swarm", "changelog-slack-announcement"],
        "vars": ["GITHUB_REPO_OWNER", "GITHUB_REPO_NAME"],
        "any_of": [["GITHUB_TOKEN_FOR_REPO_STATS_IN_BUZZ", "GITHUB_TOKEN", "gh-cli-auth"]],
        "tools": [],
    },
    {
        "name": "X / Twitter (read posts)",
        "skills": ["read-tweet", "discover-viral-posts", "triage-mention"],
        "vars": ["X_API_KEY"],
        "any_of": [],
        "tools": [],
    },
    {
        "name": "Slack (monitoring, triage, reports)",
        "skills": [
            "reaction-analytics", "triage-mention", "triage-community-message",
            "daily-mentions-summary", "weekly-sentiment-summary",
            "review-reply-suggestion-feedback",
        ],
        "vars": ["BUZZ_SLACK_TOKEN", "FEED_MENTIONS_CHANNEL_ID", "SLACK_WORKSPACE"],
        "any_of": [],
        "tools": [],
    },
    {
        "name": "Typefully (social scheduling)",
        "skills": ["typefully", "open-source-roundup-thread"],
        "vars": ["TYPEFULLY_API_KEY"],
        "any_of": [],
        "tools": ["node"],
    },
    {
        "name": "Luma (events)",
        "skills": ["luma-events"],
        "vars": ["LUMA_API_KEY"],
        "any_of": [],
        "tools": [],
    },
    {
        "name": "Google Sheets (weekly metrics, gift cards)",
        "skills": ["weekly-metrics", "gift-card-triage"],
        "vars": ["METRICS_SHEET_ID"],
        "any_of": [],
        "tools": [],
    },
    {
        "name": "Content inventory",
        "skills": ["recent-content-inventory"],
        "vars": ["YOUTUBE_FEED_URL", "BLOG_FEED_URL", "CHANGELOG_URL", "BRAND_X_USERNAME"],
        "any_of": [],
        "tools": [],
    },
    {
        "name": "GIF tooling (optimize-gif)",
        "skills": ["optimize-gif"],
        "vars": [],
        "any_of": [],
        "tools": ["gifsicle", "ffmpeg"],
    },
    {
        "name": "Data warehouse / rewards (Warp/Oz cloud agents)",
        "skills": ["referral-fraud-check", "gift-card-triage", "swag-pending-approvals"],
        "vars": ["DATA_WAREHOUSE_ENV_ID", "WAREHOUSE_PROJECT_ID", "REWARDS_SHEET_ID"],
        "any_of": [],
        "tools": [],
    },
]


def parse_env_file(path):
    """Parse KEY=value lines from an env file. Returns {} if missing."""
    values = {}
    if not os.path.isfile(path):
        return values
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, raw = line.partition("=")
            value = raw.split("  #")[0].split("\t#")[0].strip().strip("'\"")
            values[key.strip()] = value
    return values


def gh_cli_authenticated():
    if shutil.which("gh") is None:
        return False
    try:
        result = subprocess.run(
            ["gh", "auth", "status"], capture_output=True, timeout=10
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def is_configured(name, env_values, example_values):
    """True when a var is set to a real (non-placeholder) value."""
    value = os.environ.get(name) or env_values.get(name, "")
    if not value:
        return False
    placeholder = example_values.get(name)
    return placeholder is None or value != placeholder


def main():
    parser = argparse.ArgumentParser(description="Check setup readiness")
    parser.add_argument("--repo-root", default=".", help="Path to the repo root")
    args = parser.parse_args()

    root = os.path.abspath(args.repo_root)
    example_values = parse_env_file(os.path.join(root, ".env.example"))
    env_path = os.path.join(root, ".env")
    env_values = parse_env_file(env_path)

    print(f"Repo root:    {root}")
    print(f".env present: {'yes' if os.path.isfile(env_path) else 'NO — run: cp .env.example .env'}")
    print(f"python3:      {sys.version.split()[0]}")
    gh_auth = gh_cli_authenticated()
    print(f"gh CLI auth:  {'yes' if gh_auth else 'no'}")
    print()

    ready, partial = [], []
    for group in GROUPS:
        missing = [
            v for v in group["vars"]
            if not is_configured(v, env_values, example_values)
        ]
        for alternatives in group["any_of"]:
            satisfied = any(
                (alt == "gh-cli-auth" and gh_auth)
                or (alt != "gh-cli-auth" and is_configured(alt, env_values, example_values))
                for alt in alternatives
            )
            if not satisfied:
                missing.append(" or ".join(alternatives))
        missing_tools = [t for t in group["tools"] if shutil.which(t) is None]

        if not missing and not missing_tools:
            ready.append(group)
        else:
            partial.append((group, missing, missing_tools))

    print("READY")
    for group in ready:
        print(f"  [x] {group['name']}")
        print(f"        skills: {', '.join(group['skills'])}")

    print()
    print("NOT CONFIGURED (optional — set up only what you need)")
    for group, missing, missing_tools in partial:
        print(f"  [ ] {group['name']}")
        if missing:
            print(f"        missing vars: {', '.join(missing)}")
        if missing_tools:
            print(f"        missing tools: {', '.join(missing_tools)}")
        print(f"        skills: {', '.join(group['skills'])}")

    print()
    print(f"{len(ready)}/{len(GROUPS)} skill groups ready.")


if __name__ == "__main__":
    main()

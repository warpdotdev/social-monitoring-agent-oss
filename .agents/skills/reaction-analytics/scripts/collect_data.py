#!/usr/bin/env python3
"""Collect and analyze emoji reactions from #feed-mentions.

Usage: python collect_data.py [DAYS]
Outputs JSON to stdout. Requires BUZZ_SLACK_TOKEN env var.
"""

import json
import os
import sys
import urllib.request
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

CHANNEL_ENV = "FEED_MENTIONS_CHANNEL_ID"


def load_env(path=None):
    """Load .env file if it exists (convenience for local runs)."""
    candidates = [path] if path else [".env", os.path.join(os.path.dirname(__file__), "../../..", ".env")]
    for p in candidates:
        if p and os.path.isfile(p):
            with open(p) as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#") and "=" in line:
                        key, val = line.split("=", 1)
                        os.environ.setdefault(key.strip(), val.strip())
            break


def slack_get(method, token, params=None):
    url = f"https://slack.com/api/{method}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read())
    if not data.get("ok"):
        raise RuntimeError(f"Slack API error ({method}): {data.get('error')}")
    return data


def fetch_all_messages(token, channel, oldest_ts):
    messages = []
    cursor = None
    while True:
        params = {"channel": channel, "limit": 200, "oldest": oldest_ts}
        if cursor:
            params["cursor"] = cursor
        data = slack_get("conversations.history", token, params)
        messages.extend(data.get("messages", []))
        cursor = data.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break
    return messages


def resolve_users(token, user_ids):
    names = {}
    for uid in user_ids:
        try:
            data = slack_get("users.info", token, {"user": uid})
            profile = data["user"]
            names[uid] = profile.get("real_name") or profile.get("name", uid)
        except Exception:
            names[uid] = uid
    return names


def main():
    load_env()
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 14
    token = os.environ["BUZZ_SLACK_TOKEN"]
    channel_id = os.environ[CHANNEL_ENV]

    now = datetime.now(timezone.utc)
    oldest = now - timedelta(days=days)
    oldest_ts = str(oldest.timestamp())

    print(f"Fetching messages from last {days} days...", file=sys.stderr)
    messages = fetch_all_messages(token, channel_id, oldest_ts)
    print(f"Fetched {len(messages)} messages.", file=sys.stderr)

    # Filter to bot-posted mention notifications only (skip human messages, etc.)
    messages = [m for m in messages if m.get("bot_id") or m.get("subtype") == "bot_message"]
    print(f"Filtered to {len(messages)} bot-posted mention notifications.", file=sys.stderr)

    # Separate skip thread parents from regular mention messages
    skip_thread_parents = []
    mention_messages = []
    for m in messages:
        text = m.get("text", "")
        if "Skipped mentions" in text:
            skip_thread_parents.append(m)
        else:
            mention_messages.append(m)
    print(f"Found {len(skip_thread_parents)} skip thread parents, {len(mention_messages)} mention messages.", file=sys.stderr)

    # Fetch agent-skipped mentions from skip thread replies
    agent_skipped_by_day = defaultdict(int)
    total_agent_skipped = 0
    for parent in skip_thread_parents:
        thread_data = slack_get("conversations.replies", token, {
            "channel": channel_id, "ts": parent["ts"], "limit": "200"
        })
        replies = thread_data.get("messages", [])[1:]  # skip parent
        total_agent_skipped += len(replies)
        for reply in replies:
            reply_ts = datetime.fromtimestamp(float(reply["ts"]), tz=timezone.utc)
            reply_day = reply_ts.strftime("%Y-%m-%d")
            agent_skipped_by_day[reply_day] += 1
    print(f"Found {total_agent_skipped} agent-skipped mentions in skip threads.", file=sys.stderr)

    messages = mention_messages

    # Trim trailing unreacted messages from the newest end (likely not triaged yet)
    messages.sort(key=lambda m: float(m["ts"]))  # oldest-first
    before_trim = len(messages)
    while messages and not messages[-1].get("reactions"):
        messages.pop()
    trimmed = before_trim - len(messages)
    print(f"Trimmed {trimmed} trailing unreacted messages.", file=sys.stderr)

    # --- Analyze ---
    emoji_counts = Counter()
    user_reactions = defaultdict(lambda: defaultdict(int))
    user_daily = defaultdict(lambda: defaultdict(int))
    daily = defaultdict(lambda: {"total": 0, "replied": 0, "not_replying": 0, "liked": 0, "agent_skipped": 0, "no_reaction": 0})

    for msg in messages:
        ts = datetime.fromtimestamp(float(msg["ts"]), tz=timezone.utc)
        day = ts.strftime("%Y-%m-%d")
        daily[day]["total"] += 1

        reactions = msg.get("reactions", [])
        if not reactions:
            daily[day]["no_reaction"] += 1
            continue

        emoji_names = set()
        for r in reactions:
            emoji = r["name"]
            emoji_counts[emoji] += r["count"]
            emoji_names.add(emoji)
            for uid in r.get("users", []):
                user_reactions[uid][emoji] += 1
                user_daily[uid][day] += 1

        if "white_check_mark" in emoji_names:
            daily[day]["replied"] += 1
        elif "x" in emoji_names:
            daily[day]["not_replying"] += 1
        elif "heart" in emoji_names:
            daily[day]["liked"] += 1

    # --- Resolve user names ---
    all_user_ids = set(user_reactions.keys())
    print(f"Resolving {len(all_user_ids)} user names...", file=sys.stderr)
    user_names = resolve_users(token, all_user_ids)

    # --- Build responder data ---
    total_all_reactions = sum(sum(e.values()) for e in user_reactions.values())
    responders = []
    for uid, emojis in user_reactions.items():
        total = sum(emojis.values())
        responders.append({
            "user_id": uid,
            "name": user_names.get(uid, uid),
            "total_reactions": total,
            "pct_of_all": round(total / total_all_reactions * 100, 1) if total_all_reactions else 0,
            "replied": emojis.get("white_check_mark", 0),
            "not_replying": emojis.get("x", 0),
            "liked": emojis.get("heart", 0),
            "other": total - emojis.get("white_check_mark", 0) - emojis.get("x", 0) - emojis.get("heart", 0),
            "daily": dict(user_daily[uid]),
        })
    responders.sort(key=lambda x: -x["total_reactions"])

    # --- Merge agent-skipped counts into daily data ---
    for day, count in agent_skipped_by_day.items():
        daily[day]["agent_skipped"] += count
        daily[day]["total"] += count

    # --- Build daily data (after merge so agent_skipped is included) ---
    daily_list = []
    for day in sorted(daily.keys()):
        d = daily[day]
        daily_list.append({"date": day, "day": datetime.strptime(day, "%Y-%m-%d").strftime("%a"), **d})

    # --- Overview ---
    total_mentions = sum(d["total"] for d in daily.values())
    total_replied = sum(d["replied"] for d in daily.values())
    total_not_replying = sum(d["not_replying"] for d in daily.values())
    total_liked = sum(d["liked"] for d in daily.values())
    total_agent_skipped_final = sum(d["agent_skipped"] for d in daily.values())
    total_no_reaction = sum(d["no_reaction"] for d in daily.values())

    # --- Trends: first half vs second half ---
    half = len(daily_list) // 2
    first_half = daily_list[:half] if half else daily_list
    second_half = daily_list[half:] if half else daily_list

    def rate(items, key):
        t = sum(d["total"] for d in items)
        return round(sum(d[key] for d in items) / t * 100, 1) if t else 0

    result = {
        "period": {
            "start": min(daily.keys()) if daily else None,
            "end": max(daily.keys()) if daily else None,
            "days": days,
        },
        "overview": {
            "total_mentions": total_mentions,
            "replied": total_replied,
            "not_replying": total_not_replying,
            "liked": total_liked,
            "agent_skipped": total_agent_skipped_final,
            "no_reaction": total_no_reaction,
        },
        "daily": daily_list,
        "responders": responders[:20],
        "emoji_distribution": [{"emoji": e, "count": c} for e, c in emoji_counts.most_common(20)],
        "trends": {
            "reply_rate_first_half": rate(first_half, "replied"),
            "reply_rate_second_half": rate(second_half, "replied"),
            "skip_rate_first_half": rate(first_half, "not_replying"),
            "skip_rate_second_half": rate(second_half, "not_replying"),
            "avg_daily_mentions": round(total_mentions / len(daily_list), 1) if daily_list else 0,
            "peak_day": max(daily_list, key=lambda d: d["total"])["date"] if daily_list else None,
            "peak_day_count": max(d["total"] for d in daily_list) if daily_list else 0,
        },
    }

    json.dump(result, sys.stdout, indent=2)
    print(file=sys.stderr)


if __name__ == "__main__":
    main()

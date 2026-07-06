#!/usr/bin/env python3
"""Generate a compact Peec AEO snapshot for the docs cross-link audit.

This script intentionally does not authenticate with Peec directly. Peec access
currently happens through the local Peec MCP server, which uses OAuth. Local
agents or humans can export the relevant MCP results to JSON, then run this
script to normalize that export into files a cloud agent can consume.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


# Default topic label and filter terms. Override per run with --topic and --term
# to scope the snapshot to your own <TOPIC_AREA>. With no terms, all rows are kept.
DEFAULT_TOPIC = "<TOPIC_AREA>"
DEFAULT_TERMS: tuple[str, ...] = ()


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def table_rows(table: Any) -> list[dict[str, Any]]:
    """Convert Peec columnar JSON into row dictionaries.

    Peec MCP tools usually return {columns, rows}. This also accepts a list of
    dicts so local agents can hand-author or post-process exports.
    """
    if table is None:
        return []
    if isinstance(table, list):
        return [row for row in table if isinstance(row, dict)]
    if not isinstance(table, dict):
        return []
    columns = table.get("columns") or []
    rows = table.get("rows") or []
    if not isinstance(columns, list) or not isinstance(rows, list):
        return []
    result: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            result.append(row)
        elif isinstance(row, list):
            result.append({str(columns[i]): row[i] for i in range(min(len(columns), len(row)))})
    return result


def text_matches(value: Any, terms: tuple[str, ...]) -> bool:
    text = json.dumps(value, ensure_ascii=False).lower()
    return any(term.lower() in text for term in terms)


def compact_text(value: Any, limit: int = 240) -> str:
    if value is None:
        return ""
    text = str(value).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def top_counter(values: list[str], limit: int) -> list[dict[str, Any]]:
    counter = Counter(v for v in values if v)
    return [{"text": text, "count": count} for text, count in counter.most_common(limit)]


def extract_prompts(raw: dict[str, Any], terms: tuple[str, ...], limit: int) -> list[dict[str, Any]]:
    rows = table_rows(raw.get("prompts"))
    filtered = [row for row in rows if text_matches(row.get("text"), terms)]
    if not filtered:
        filtered = rows
    prompts = []
    for row in filtered[:limit]:
        prompts.append(
            {
                "id": row.get("id"),
                "text": row.get("text"),
                "volume": row.get("volume"),
                "topic_id": row.get("topic_id"),
                "tag_ids": row.get("tag_ids") or [],
            }
        )
    return prompts


def extract_query_clusters(raw: dict[str, Any], terms: tuple[str, ...], limit: int) -> list[dict[str, Any]]:
    rows = table_rows(raw.get("search_queries"))
    queries = [str(row.get("query_text", "")).strip() for row in rows if text_matches(row.get("query_text"), terms)]
    if not queries:
        queries = [str(row.get("query_text", "")).strip() for row in rows]
    return top_counter(queries, limit)


def extract_recommendations(raw: dict[str, Any], terms: tuple[str, ...], limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    rows.extend(table_rows(raw.get("actions")))
    rows.extend(table_rows(raw.get("actions_overview")))
    drilldowns = raw.get("actions_drilldowns")
    if isinstance(drilldowns, dict):
        for value in drilldowns.values():
            rows.extend(table_rows(value))
    elif isinstance(drilldowns, list):
        for value in drilldowns:
            rows.extend(table_rows(value))

    filtered = [row for row in rows if text_matches(row, terms)]
    if not filtered:
        filtered = rows

    recommendations = []
    for row in filtered[:limit]:
        recommendations.append(
            {
                "text": compact_text(row.get("text") or row),
                "group_type": row.get("group_type") or row.get("action_group_type"),
                "url_classification": row.get("url_classification"),
                "domain": row.get("domain"),
                "opportunity_score": row.get("opportunity_score"),
                "relative_opportunity_score": row.get("relative_opportunity_score"),
            }
        )
    return recommendations


def extract_source_urls(raw: dict[str, Any], terms: tuple[str, ...], limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    rows.extend(table_rows(raw.get("url_report")))
    rows.extend(table_rows(raw.get("source_urls")))
    filtered = [row for row in rows if text_matches(row, terms)]
    if not filtered:
        filtered = rows
    urls = []
    for row in filtered[:limit]:
        urls.append(
            {
                "url": row.get("url"),
                "title": row.get("title"),
                "classification": row.get("classification") or row.get("url_classification"),
                "citation_count": row.get("citation_count"),
                "retrieval_count": row.get("retrieval_count"),
                "citation_rate": row.get("citation_rate"),
            }
        )
    return urls


def build_snapshot(args: argparse.Namespace, raw: dict[str, Any]) -> dict[str, Any]:
    terms = tuple(args.term or DEFAULT_TERMS)
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    prompts = extract_prompts(raw, terms, args.max_prompts)
    query_clusters = extract_query_clusters(raw, terms, args.max_queries)
    recommendations = extract_recommendations(raw, terms, args.max_recommendations)
    source_urls = extract_source_urls(raw, terms, args.max_source_urls)

    return {
        "schema_version": 1,
        "generated_at": generated_at,
        "topic": args.topic,
        "source": "peec",
        "source_window": {
            "start_date": raw.get("start_date") or args.start_date,
            "end_date": raw.get("end_date") or args.end_date,
        },
        "project": raw.get("project") or {"id": raw.get("project_id"), "name": raw.get("project_name")},
        "summary": raw.get("summary")
        or "Peec signals for the configured topic area. Use these as source signals for docs cross-linking, not as standalone SEO instructions.",
        "prompts": prompts,
        "query_clusters": query_clusters,
        "recommendations": recommendations,
        "source_urls": source_urls,
        "candidate_docs_areas": raw.get("candidate_docs_areas")
        or [
            {
                "path_hint": "src/content/docs/example-topic/",
                "reason": "Primary docs area for the configured topic area.",
            }
        ],
        "open_questions": raw.get("open_questions") or [],
        "generator": {
            "script": "scripts/generate_peec_aeo_snapshot.py",
            "terms": list(terms),
        },
    }


def render_markdown(snapshot: dict[str, Any]) -> str:
    lines = [
        f"# Peec AEO snapshot: {snapshot.get('topic') or 'topic area'}",
        "",
        f"Generated: {snapshot['generated_at']}",
        f"Source window: {snapshot['source_window'].get('start_date') or 'unknown'} to {snapshot['source_window'].get('end_date') or 'unknown'}",
        "",
        "## Summary",
        "",
        snapshot.get("summary") or "No summary provided.",
        "",
        "## Prompt signals",
        "",
    ]
    prompts = snapshot.get("prompts") or []
    if prompts:
        for prompt in prompts:
            lines.append(f"- {prompt.get('text') or '(missing prompt text)'}")
    else:
        lines.append("- No matching prompt signals included in this snapshot.")

    lines.extend(["", "## Query clusters", ""])
    clusters = snapshot.get("query_clusters") or []
    if clusters:
        for cluster in clusters:
            lines.append(f"- **{cluster.get('text')}** - {cluster.get('count')} occurrence(s)")
    else:
        lines.append("- No matching query clusters included in this snapshot.")

    lines.extend(["", "## Recommendations", ""])
    recommendations = snapshot.get("recommendations") or []
    if recommendations:
        for rec in recommendations:
            label_parts = [rec.get("group_type"), rec.get("url_classification"), rec.get("domain")]
            label = " / ".join(str(part) for part in label_parts if part)
            prefix = f"**{label}** - " if label else ""
            lines.append(f"- {prefix}{rec.get('text')}")
    else:
        lines.append("- No matching recommendations included in this snapshot.")

    lines.extend(["", "## Source URLs", ""])
    source_urls = snapshot.get("source_urls") or []
    if source_urls:
        for item in source_urls:
            title = item.get("title") or item.get("url")
            lines.append(f"- [{title}]({item.get('url')})")
    else:
        lines.append("- No source URLs included in this snapshot.")

    lines.extend(["", "## Candidate docs areas", ""])
    for area in snapshot.get("candidate_docs_areas") or []:
        lines.append(f"- `{area.get('path_hint')}` - {area.get('reason')}")

    lines.extend(["", "## Open questions", ""])
    questions = snapshot.get("open_questions") or []
    if questions:
        for question in questions:
            lines.append(f"- {question}")
    else:
        lines.append("- None.")

    lines.append("")
    return "\n".join(lines)


def write_template(path: Path) -> None:
    template = {
        "project": {"id": "PROJECT_ID", "name": "PROJECT_NAME"},
        "start_date": "YYYY-MM-DD",
        "end_date": "YYYY-MM-DD",
        "summary": "Short human-authored summary of the Peec signals.",
        "prompts": {"columns": ["id", "text", "tag_ids", "topic_id", "volume"], "rows": []},
        "search_queries": {"columns": ["prompt_id", "chat_id", "model_id", "model_channel_id", "date", "query_index", "query_text"], "rows": []},
        "actions_overview": {"columns": ["action_group_type", "url_classification", "domain", "opportunity_score", "relative_opportunity_score"], "rows": []},
        "actions_drilldowns": {},
        "url_report": {"columns": ["url", "classification", "title", "citation_count", "retrieval_count", "citation_rate"], "rows": []},
        "candidate_docs_areas": [],
        "open_questions": [],
    }
    write_json(path, template)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a Peec AEO snapshot for docs automation.")
    parser.add_argument("--input", type=Path, help="Raw Peec MCP export JSON bundle.")
    parser.add_argument("--output-dir", type=Path, default=Path("aeo-snapshots/docs/example-topic"), help="Directory for latest.json and latest.md.")
    parser.add_argument("--topic", default=DEFAULT_TOPIC, help="Snapshot topic label.")
    parser.add_argument("--start-date", help="Source window start date, used when input omits start_date.")
    parser.add_argument("--end-date", help="Source window end date, used when input omits end_date.")
    parser.add_argument("--term", action="append", help="Filter term. Repeat to override the default term list.")
    parser.add_argument("--max-prompts", type=int, default=20)
    parser.add_argument("--max-queries", type=int, default=30)
    parser.add_argument("--max-recommendations", type=int, default=20)
    parser.add_argument("--max-source-urls", type=int, default=20)
    parser.add_argument("--write-template", type=Path, help="Write a raw export template JSON file and exit.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.write_template:
        write_template(args.write_template)
        return
    if not args.input:
        raise SystemExit("--input is required unless --write-template is used")
    raw = load_json(args.input)
    snapshot = build_snapshot(args, raw)
    write_json(args.output_dir / "latest.json", snapshot)
    write_text(args.output_dir / "latest.md", render_markdown(snapshot))
    history_dir = args.output_dir / "history"
    date_slug = snapshot["generated_at"][:10]
    write_json(history_dir / f"{date_slug}.json", snapshot)
    write_text(history_dir / f"{date_slug}.md", render_markdown(snapshot))


if __name__ == "__main__":
    main()

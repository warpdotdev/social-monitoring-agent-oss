# Peec AEO snapshot: <TOPIC_AREA>

This directory is the handoff layer between local Peec MCP access and the scheduled cloud agent that audits <BRAND> docs for internal cross-link opportunities.

## Why this exists

Peec's MCP server currently requires OAuth. Cloud agents do not support OAuth-based MCP servers yet, so the recurring cloud agent cannot query Peec directly.

Instead:
- A local agent or human uses Peec MCP where OAuth works.
- The local process exports Peec signals into a raw JSON bundle.
- `scripts/generate_peec_aeo_snapshot.py` normalizes that bundle into `latest.json` and `latest.md`.
- The scheduled cloud agent reads this snapshot from the `buzz` repo before combining it with Google Search Console and docs repo analysis.

## Files

- `latest.json` - Machine-readable normalized snapshot for cloud agents.
- `latest.md` - Human-readable snapshot for review and debugging.
- `history/` - Date-stamped copies of generated snapshots.

Generated snapshot files are intentionally committed so cloud agents can read them from the `buzz` repo.

## Generate a raw export template

From the repo root:

```bash
python3 scripts/generate_peec_aeo_snapshot.py \
  --write-template /tmp/peec-aeo-export.json
```

## Local Peec MCP collection prompt

Run this prompt in a local agent session where Peec MCP is authenticated:

```text
Use Peec MCP to collect AEO source signals for <BRAND> docs, focused only on your chosen <TOPIC_AREA>.

Create a raw JSON export at /tmp/peec-aeo-export.json with this structure:
- project: the Peec project id and name for <BRAND>
- start_date and end_date: last 30 days
- summary: 2-4 sentence human-readable summary of the relevant Peec signals
- prompts: raw output from list_prompts, filtered or annotated for <TOPIC_AREA> relevance
- search_queries: raw output from list_search_queries for the relevant prompts or topic
- actions_overview: raw output from get_actions with scope=overview
- actions_drilldowns: follow-up get_actions outputs for the most relevant owned/editorial/reference/UGC slices
- url_report: relevant source URL rows from get_url_report if useful
- candidate_docs_areas: path hints in docs that likely matter
- open_questions: questions a docs reviewer should consider

Use source data only. Do not invent Peec recommendations. Keep the export compact enough for a cloud agent to consume.
```

Then run:

```bash
python3 scripts/generate_peec_aeo_snapshot.py \
  --input /tmp/peec-aeo-export.json \
  --output-dir aeo-snapshots/docs/example-topic
```

## Snapshot contract for cloud agents

The scheduled cloud agent should read, in order:
1. `aeo-snapshots/docs/example-topic/latest.md`
2. `aeo-snapshots/docs/example-topic/latest.json`

If neither file exists, or if the snapshot is older than 14 days, the cloud agent should mention that in its PR body or no-change report and proceed with Google Search Console plus docs-only analysis.

## Scope boundaries

This snapshot should support the first AEO automation pilot only:
- Topic area: your chosen <TOPIC_AREA>.
- Improvement type: internal cross-linking between existing docs pages.

Do not use this snapshot as permission to create new pages, rewrite broad docs sections, or make unsupported SEO recommendations.

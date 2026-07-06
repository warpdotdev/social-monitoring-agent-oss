#!/usr/bin/env python3
"""Run the standard customer-channel collection and formatting prep."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--channel", action="append", help="Optional channel name; repeat for multiple channels")
    parser.add_argument("--work-dir", type=Path, default=Path("/tmp/customer-channel-analysis"))
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--max-output-top-level", type=int)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=args.days)
    stem = f"customer-channel-analysis-{start.isoformat()}-to-{end.isoformat()}"
    raw_path = args.work_dir / f"{stem}.json"
    input_path = args.work_dir / f"{stem}-analysis-input.md"
    scripts_dir = args.repo_root / ".agents/skills/customer-channel-analysis/scripts"
    args.work_dir.mkdir(parents=True, exist_ok=True)

    collect_cmd = [
        sys.executable,
        str(scripts_dir / "collect_history.py"),
        "--days",
        str(args.days),
        "--output",
        str(raw_path),
    ]
    for channel in args.channel or []:
        collect_cmd.extend(["--channel", channel])
    if args.max_output_top_level is not None:
        collect_cmd.extend(["--max-output-top-level", str(args.max_output_top_level)])
    subprocess.check_call(collect_cmd)

    format_cmd = [
        sys.executable,
        str(scripts_dir / "format_analysis_input.py"),
        str(raw_path),
        "--output",
        str(input_path),
    ]
    subprocess.check_call(format_cmd)

    print(
        json.dumps(
            {
                "raw_collection": str(raw_path),
                "analysis_input": str(input_path),
                "expected_markdown_report": str(args.work_dir / f"{stem}.md"),
                "expected_structured_analysis": str(args.work_dir / f"{stem}.json"),
                "note": "Raw collection, formatted input, Markdown report, and structured JSON analysis should stay temporary unless the user explicitly asks for durable artifacts.",
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

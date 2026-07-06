#!/usr/bin/env python3
"""Parse LinkedIn analytics .xls exports (binary Excel format) into JSON.

Usage:
    parse_linkedin_xls.py <file.xls> [--type content|followers]

Outputs JSON lines to stdout. Bootstraps xlrd in a temp venv if not available.
"""
import sys, os, json, subprocess, importlib

def ensure_xlrd():
    try:
        import xlrd
        return xlrd
    except ImportError:
        venv = "/tmp/xlsenv"
        if not os.path.exists(f"{venv}/bin/python3"):
            subprocess.run([sys.executable, "-m", "venv", venv], check=True, capture_output=True)
        subprocess.run([f"{venv}/bin/pip", "install", "xlrd"], check=True, capture_output=True)
        # Re-exec under the venv python
        os.execv(f"{venv}/bin/python3", [f"{venv}/bin/python3"] + sys.argv)

def parse_content(wb):
    """Parse the Metrics sheet from a content analytics export."""
    ws = wb.sheet_by_name("Metrics")
    headers = [ws.cell_value(1, c) for c in range(ws.ncols)]
    rows = []
    for r in range(2, ws.nrows):
        row = {}
        for c, h in enumerate(headers):
            if h:
                row[h] = ws.cell_value(r, c)
        rows.append(row)
    return rows

def parse_followers(wb):
    """Parse the New followers sheet from a follower analytics export."""
    ws = wb.sheet_by_name("New followers")
    headers = [ws.cell_value(0, c) for c in range(ws.ncols)]
    rows = []
    for r in range(1, ws.nrows):
        row = {}
        for c, h in enumerate(headers):
            if h:
                row[h] = ws.cell_value(r, c)
        rows.append(row)
    return rows

def main():
    if len(sys.argv) < 2:
        print("Usage: parse_linkedin_xls.py <file.xls> [--type content|followers]", file=sys.stderr)
        sys.exit(1)

    xlrd = ensure_xlrd()
    filepath = sys.argv[1]
    file_type = "auto"
    if "--type" in sys.argv:
        file_type = sys.argv[sys.argv.index("--type") + 1]

    wb = xlrd.open_workbook(filepath)
    sheet_names = wb.sheet_names()

    if file_type == "auto":
        file_type = "content" if "Metrics" in sheet_names else "followers"

    if file_type == "content":
        rows = parse_content(wb)
    else:
        rows = parse_followers(wb)

    json.dump(rows, sys.stdout, indent=2)

if __name__ == "__main__":
    main()

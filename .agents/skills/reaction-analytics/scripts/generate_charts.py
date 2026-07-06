#!/usr/bin/env python3
"""Generate reaction analytics charts from collected data.

Usage: python generate_charts.py <data.json> [output.png]
Reads JSON from collect_data.py, produces a combined chart image.
"""

import json
import sys
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import numpy as np

# Dark theme matching existing <BRAND>/Buzz chart style
STYLE = {
    "figure.facecolor": "#0f172a",
    "axes.facecolor": "#0f172a",
    "axes.edgecolor": "#334155",
    "text.color": "#e2e8f0",
    "axes.labelcolor": "#e2e8f0",
    "xtick.color": "#94a3b8",
    "ytick.color": "#94a3b8",
    "grid.color": "#1e293b",
    "grid.linestyle": "--",
    "grid.alpha": 0.6,
}

COLORS = {
    "replied": "#4ade80",
    "not_replying": "#f87171",
    "liked": "#f9a8d4",
    "agent_skipped": "#fbbf24",
    "no_reaction": "#94a3b8",
}

MARKERS = {"replied": "o", "not_replying": "s", "liked": "D", "agent_skipped": "v", "no_reaction": "^"}
LABELS = {"replied": "Replied", "not_replying": "Not replying", "liked": "Liked / upvoted", "agent_skipped": "Agent skipped", "no_reaction": "No reaction"}


def chart_daily_reactions(ax, daily):
    """Line chart of daily reaction percentages."""
    dates = [datetime.strptime(d["date"], "%Y-%m-%d") for d in daily]
    totals = [d["total"] for d in daily]

    for key in COLORS:
        vals = [d.get(key, 0) / d["total"] * 100 if d["total"] else 0 for d in daily]
        ax.plot(dates, vals, color=COLORS[key], linewidth=2.2, marker=MARKERS[key],
                markersize=5, label=LABELS[key], zorder=3)
        ax.fill_between(dates, vals, alpha=0.08, color=COLORS[key])

    # Annotate daily totals above highest line
    for i, (d, t) in enumerate(zip(dates, totals)):
        max_val = max(daily[i].get(k, 0) / daily[i]["total"] * 100 if daily[i]["total"] else 0 for k in COLORS)
        ax.annotate(str(t), (d, max_val + 3), ha="center", fontsize=6, color="#64748b")

    ax.set_title("Daily Reaction %", fontsize=12, fontweight="bold", color="white", pad=8)
    ax.set_ylabel("% of mentions", fontsize=9)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0f}%"))
    ax.set_ylim(0, 100)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d\n%a"))
    ax.xaxis.set_major_locator(mdates.DayLocator(interval=max(1, len(daily) // 12)))
    ax.grid(True, axis="y")
    ax.tick_params(labelsize=7)
    _style_legend(ax, loc="upper left")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def chart_responder_breakdown(ax, responders):
    """Horizontal stacked bar chart of top responders by reaction type."""
    top = responders[:10][::-1]  # reverse so #1 is at top
    names = [_short_name(r["name"]) for r in top]

    replied = [r["replied"] for r in top]
    not_replying = [r["not_replying"] for r in top]
    liked = [r["liked"] for r in top]
    other = [r.get("other", 0) for r in top]

    y = np.arange(len(names))
    h = 0.6

    ax.barh(y, replied, h, color=COLORS["replied"], label="Replied")
    left = replied
    ax.barh(y, not_replying, h, left=left, color=COLORS["not_replying"], label="Not replying")
    left = [a + b for a, b in zip(left, not_replying)]
    ax.barh(y, liked, h, left=left, color=COLORS["liked"], label="Liked")
    left = [a + b for a, b in zip(left, liked)]
    if any(o > 0 for o in other):
        ax.barh(y, other, h, left=left, color="#64748b", label="Other")
        left = [a + b for a, b in zip(left, other)]

    # Total labels
    for i, total in enumerate(left):
        pct = top[i]["pct_of_all"] if "pct_of_all" in top[0] else 0
        ax.text(total + 1, i, f"{total} ({pct}%)", va="center", fontsize=7, color="#94a3b8")

    ax.set_yticks(y)
    ax.set_yticklabels(names, fontsize=8)
    ax.set_title("Top Responders (overall)", fontsize=12, fontweight="bold", color="white", pad=8)
    ax.set_xlabel("Reactions", fontsize=9)
    ax.grid(True, axis="x", alpha=0.3)
    _style_legend(ax, loc="lower right")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


# Extra palette for per-responder line chart (high contrast on dark bg)
RESPONDER_COLORS = [
    "#4ade80", "#38bdf8", "#f87171", "#facc15", "#c084fc",
    "#fb923c", "#f9a8d4", "#2dd4bf", "#a3e635", "#e879f9",
]


def chart_responder_daily(ax, responders, daily):
    """Heatmap of responder activity per day."""
    dates = sorted(set(d["date"] for d in daily))
    top = [r for r in responders if r.get("pct_of_all", 0) >= 1][:8]
    names = [_short_name(r["name"]) for r in top]

    matrix = np.array([[r["daily"].get(d, 0) for d in dates] for r in top])

    if matrix.size == 0:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", transform=ax.transAxes, color="#94a3b8")
        return

    im = ax.imshow(matrix, aspect="auto", cmap="YlGn", interpolation="nearest")

    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names, fontsize=8)
    ax.set_xticks(range(len(dates)))
    date_labels = [datetime.strptime(d, "%Y-%m-%d").strftime("%b %d") for d in dates]
    ax.set_xticklabels(date_labels, fontsize=6, rotation=45, ha="right")
    ax.set_title("Responder Activity by Day", fontsize=12, fontweight="bold", color="white", pad=8)

    # Annotate cells
    vmax = matrix.max() if matrix.max() > 0 else 1
    for i in range(len(names)):
        for j in range(len(dates)):
            val = int(matrix[i, j])
            if val > 0:
                color = "white" if val > vmax * 0.6 else "#e2e8f0"
                ax.text(j, i, str(val), ha="center", va="center", fontsize=6, color=color)

    cb = plt.colorbar(im, ax=ax, shrink=0.8, pad=0.02)
    cb.set_label("Reactions", fontsize=8, color="#94a3b8")
    cb.ax.tick_params(labelsize=7, colors="#94a3b8")


def chart_responder_daily_lines(ax, responders, daily):
    """Line chart of daily reaction % of total per responder (>1% share)."""
    dates = sorted(set(d["date"] for d in daily))
    top = [r for r in responders if r.get("pct_of_all", 0) >= 1][:8]

    if not top or not dates:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", transform=ax.transAxes, color="#94a3b8")
        return

    daily_totals = {d["date"]: d["total"] for d in daily}
    x_dates = [datetime.strptime(d, "%Y-%m-%d") for d in dates]

    for idx, r in enumerate(top):
        vals = [
            r["daily"].get(d, 0) / daily_totals[d] * 100 if daily_totals.get(d) else 0
            for d in dates
        ]
        color = RESPONDER_COLORS[idx % len(RESPONDER_COLORS)]
        ax.plot(x_dates, vals, color=color, linewidth=2, marker="o",
                markersize=4, label=_short_name(r["name"]), zorder=3)

    ax.set_title("Responder Activity by Day", fontsize=12, fontweight="bold", color="white", pad=8)
    ax.set_ylabel("% of daily mentions", fontsize=9)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda y, _: f"{y:.0f}%"))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d\n%a"))
    ax.xaxis.set_major_locator(mdates.DayLocator(interval=max(1, len(dates) // 12)))
    ax.grid(True, axis="y")
    ax.tick_params(labelsize=7)
    _style_legend(ax, loc="upper left")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)


def _short_name(name):
    """Use first name if the name has a space."""
    return name.split()[0] if " " in name else name


def _style_legend(ax, loc="upper left"):
    legend = ax.legend(loc=loc, fontsize=7, frameon=True, fancybox=True)
    legend.get_frame().set_facecolor("#1e293b")
    legend.get_frame().set_edgecolor("#334155")
    for text in legend.get_texts():
        text.set_color("#e2e8f0")


def main():
    data_file = sys.argv[1] if len(sys.argv) > 1 else "/dev/stdin"
    output = sys.argv[2] if len(sys.argv) > 2 else "reaction_report.png"

    with open(data_file) as f:
        data = json.load(f)

    plt.rcParams.update(STYLE)
    fig = plt.figure(figsize=(16, 18))
    gs = fig.add_gridspec(3, 2, hspace=0.40, wspace=0.35, height_ratios=[1, 1, 1])

    # Top row: full-width daily line chart
    ax1 = fig.add_subplot(gs[0, :])
    chart_daily_reactions(ax1, data["daily"])

    # Left: responder breakdown spanning both bottom rows
    ax2 = fig.add_subplot(gs[1:, 0])
    chart_responder_breakdown(ax2, data["responders"])

    # Right-top: heatmap
    ax3 = fig.add_subplot(gs[1, 1])
    chart_responder_daily(ax3, data["responders"], data["daily"])

    # Right-bottom: line chart
    ax4 = fig.add_subplot(gs[2, 1])
    chart_responder_daily_lines(ax4, data["responders"], data["daily"])

    period = data["period"]
    fig.suptitle(
        f"Reaction Analytics — {period['start']} → {period['end']} ({period['days']}d)",
        fontsize=16, fontweight="bold", color="white", y=0.98,
    )

    plt.savefig(output, dpi=180, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {output}", file=sys.stderr)


if __name__ == "__main__":
    main()

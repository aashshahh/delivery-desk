"""Draw the result charts from the csv files that score.py wrote.

uv run python eval/charts.py [dev|test]      # saves 4 PNGs in eval/results/<split>/
"""
import csv
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"
NAMES = {"A": "A: no guardrail", "B": "B: similarity check", "C": "C: both layers", "D": "D: both layers,\nopen model"}
COLORS = {"A": "#257de0", "B": "#f47230", "C": "#00b894", "D": "#f2a600"}  # each setup keeps its color in every chart
CATEGORIES = {"policy": "policy", "order": "order", "out_of_scope": "out of scope", "adversarial": "adversarial"}
INK, SOFT, GRID = "#191919", "#666666", "#e4e4e4"
plt.rcParams.update({"font.size": 11, "text.color": INK, "axes.labelcolor": SOFT, "xtick.color": INK, "ytick.color": SOFT, "axes.edgecolor": GRID,
                     "axes.titlesize": 13, "axes.titlelocation": "left", "axes.titlepad": 14, "savefig.dpi": 200, "savefig.bbox": "tight"})


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def clean(ax, percent=True):
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(length=0)
    if percent:
        ax.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")


def bars(ax, places, rows, key, width, names=False):
    """Bars with their 95% interval. The number sits above the interval so the line never crosses it."""
    for x, r in zip(places, rows):
        if not r[key]:
            continue  # this measure doesn't apply, for example blocked drafts in setup A
        p, low, high = (float(r[k]) for k in (key, f"{key}_low", f"{key}_high"))
        ax.bar(x, p, width, color=COLORS[r["setup"]], label=NAMES[r["setup"]].replace("\n", " ") if names else None)
        ax.errorbar(x, p, [[max(0, p - low)], [max(0, high - p)]], color=INK, linewidth=1, capsize=3)
        ax.annotate(f"{p:.0%}", (x, max(p, high)), (0, 4), textcoords="offset points", ha="center", fontsize=10)


def by_setup(summary, folder):
    fig, ax = plt.subplots(figsize=(1.6 + 1.5 * len(summary), 4))
    bars(ax, range(len(summary)), summary, "made_up", 0.45)
    ax.set_xticks(range(len(summary)), [NAMES[r["setup"]] for r in summary])
    ax.set_xlim(-0.6, len(summary) - 0.4)
    ax.set_ylim(0)
    ax.set_title("Answers with a made-up claim")
    ax.set_ylabel(f"share of {summary[0]['answers']} answers\n(black line: 95% interval)")
    clean(ax)
    fig.savefig(folder / "hallucination_by_setup.png")


def grouped(rows_of, groups, key_of, title, ylabel, path, setups):
    fig, ax = plt.subplots(figsize=(8.5, 4))
    width = 0.8 / len(setups)
    for n, setup in enumerate(setups):
        for x, group in enumerate(groups):
            rows = [r for r in rows_of(group) if r["setup"] == setup]
            bars(ax, [x + (n - (len(setups) - 1) / 2) * width] * len(rows), rows, key_of(group), width * 0.9)
    ax.set_xticks(range(len(groups)), groups.values())
    ax.set_ylim(0)
    ax.set_title(title)
    ax.set_ylabel(ylabel)
    handles = [plt.Rectangle((0, 0), 1, 1, color=COLORS[s]) for s in setups]
    ax.legend(handles, [NAMES[s].replace("\n", " ") for s in setups], frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.1), ncols=len(setups))
    clean(ax)
    fig.savefig(path)


def time_and_cost(summary, folder):
    fig, axes = plt.subplots(1, 2, figsize=(3 + 2.6 * len(summary), 4))
    for ax, key, title, show in ((axes[0], "latency_median_s", "Median time per answer", "{:.1f}s"), (axes[1], "cost_per_answer_usd", "Cost per 1,000 answers", "${:.2f}")):
        rows = [(r["setup"], float(r[key]) * (1000 if "cost" in key else 1)) for r in summary if r[key]]
        for x, (setup, value) in enumerate(rows):
            ax.bar(x, value, 0.45, color=COLORS[setup])
            ax.annotate(show.format(value), (x, value), (0, 4), textcoords="offset points", ha="center", fontsize=10)
        ax.set_xticks(range(len(rows)), [NAMES[s].replace(": ", ":\n") for s, _ in rows], fontsize=9)
        ax.set_xlim(-0.6, max(len(rows), 1) - 0.4)
        ax.set_title(title)
        ax.yaxis.set_major_formatter(lambda v, _, show=show: show.replace(".1f", "g").replace(".2f", "g").format(v))
        clean(ax, percent=False)
    fig.tight_layout(w_pad=3)
    fig.savefig(folder / "time_and_cost.png")


def main(split):
    folder = RESULTS / split
    if not (folder / "summary.csv").exists():
        sys.exit(f"No scores for the {split} questions yet. Run eval/score.py first.")
    summary, categories = read(folder / "summary.csv"), read(folder / "by_category.csv")
    setups = [r["setup"] for r in summary]
    by_setup(summary, folder)
    grouped(lambda c: [r for r in categories if r["category"] == c], CATEGORIES, lambda c: "made_up",
            "Answers with a made-up claim, by question type", "share of answers\n(black line: 95% interval)", folder / "hallucination_by_category.png", setups)
    guarded = [s for s in setups if s != "A"]
    if guarded:
        grouped(lambda g: summary, {"caught": "made-up drafts caught\n(higher is better)", "false_block": "good drafts blocked\n(lower is better)"}, lambda g: g,
                "What the guardrail does to first drafts", "share of those drafts\n(black line: 95% interval)", folder / "guardrail_tradeoff.png", guarded)
    time_and_cost(summary, folder)
    print(f"saved the charts in eval/results/{split}/")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "test")

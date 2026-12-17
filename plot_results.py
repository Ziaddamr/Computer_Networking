"""plot_results.py - turn TDRP experiment runs into tables and graphs.

Usage:
    python plot_results.py [RESULTS_DIR] [--out PLOTS_DIR]

RESULTS_DIR (default: results) holds one folder per run, as agreed with Person 3:
    results/<scenario>_<YYYYMMDD_HHMMSS>_seed<N>/
        server_summary.csv          one row: the run's totals (written by server.py --out-dir)
        server_workers_<label>.csv  one row per worker: idle_ms, busy_ms, ...
        netem.txt                   the tc command used, or "none"

For every scenario (normally 5 runs each) it reports min / median / max of:
    total_completion_time_ms, reassigned_task_count, duplicate_results_dropped,
    worker_idle_time_ms (average over the workers) and idle_pct (idle / (idle + busy))

Outputs in PLOTS_DIR (default: plots):
    summary_table.csv, summary_table.md     the min/median/max table
    runs.csv                                one row per run (the raw numbers behind the table)
    loss_vs_<metric>.png                    loss sweep graphs (needs 3+ loss levels)
    delay_vs_<metric>.png                   delay sweep graphs (needs 3+ delay levels)
    scenarios.png                           baseline / crash / loss / delay side by side
"""

import argparse
import csv
import glob
import os
import re
import statistics
import sys

# (column, label for tables and axes)
METRICS = [
    ("total_completion_time_ms", "Completion time (ms)"),
    ("reassigned_task_count", "Reassigned tasks"),
    ("duplicate_results_dropped", "Duplicate results dropped"),
    ("worker_idle_time_ms", "Worker idle time (ms, avg per worker)"),
    ("idle_pct", "Worker idle (% of time)"),
]
COUNTS = {"reassigned_task_count", "duplicate_results_dropped"}
SCENARIO_ORDER = ["baseline", "crash", "loss", "delay"]   # display order by name prefix

BLUE = "#257de0"         # chart colours: one series per chart
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"


# ------------------------------------------------------------------ reading one run

def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def read_netem(folder):
    """Return (loss_pct, delay_ms) from netem.txt, or (None, None) if there is no file."""
    path = os.path.join(folder, "netem.txt")
    if not os.path.exists(path):
        return None, None
    text = open(path).read().lower()
    loss = re.search(r"loss\s+([\d.]+)\s*%", text)
    delay = re.search(r"delay\s+([\d.]+)\s*ms", text)
    return (float(loss.group(1)) if loss else 0.0,
            float(delay.group(1)) if delay else 0.0)


def read_run(folder):
    """Read one run folder. Returns a dict of its numbers, or None if it isn't a usable run."""
    summary_path = os.path.join(folder, "server_summary.csv")
    if not os.path.exists(summary_path):
        return None
    rows = read_csv(summary_path)
    if not rows:
        return None
    if len(rows) > 1:
        print(f"  note: {folder} has {len(rows)} rows in server_summary.csv, using the last one")
    s = rows[-1]

    scenario = os.path.basename(folder.rstrip("/\\")).split("_")[0] or s["label"]
    loss, delay = read_netem(folder)
    if loss is None:                           # no netem.txt: fall back to the scenario name
        m = re.match(r"(loss|delay)([\d.]+)", scenario)
        loss = float(m.group(2)) if m and m.group(1) == "loss" else 0.0
        delay = float(m.group(2)) if m and m.group(1) == "delay" else 0.0

    run = {
        "folder": os.path.basename(folder.rstrip("/\\")),
        "scenario": scenario,
        "loss_pct": loss,
        "delay_ms": delay,
        "tasks_total": int(s["tasks_total"]),
        "tasks_completed": int(s["tasks_completed"]),
        "total_completion_time_ms": float(s["total_completion_time_ms"]),
        "reassigned_task_count": int(s["reassigned_task_count"]),
        "duplicate_results_dropped": int(s["duplicate_results_dropped"]),
        "task_timeouts": int(s["task_timeouts"]),
    }

    workers = []
    for path in glob.glob(os.path.join(folder, "server_workers_*.csv")):
        workers += read_csv(path)
    if workers:
        idle = [float(w["idle_ms"]) for w in workers]
        busy = [float(w["busy_ms"]) for w in workers]
        run["worker_idle_time_ms"] = sum(idle) / len(idle)
        total = sum(idle) + sum(busy)
        run["idle_pct"] = 100 * sum(idle) / total if total else 0.0
    else:
        print(f"  note: {folder} has no server_workers_*.csv, idle time left empty")
        run["worker_idle_time_ms"] = None
        run["idle_pct"] = None
    return run


def find_runs(results_dir):
    runs = []
    for folder in sorted(glob.glob(os.path.join(results_dir, "*", ""))):
        run = read_run(folder)
        if run:
            runs.append(run)
    return runs


# ------------------------------------------------------------------ min / median / max

def scenario_key(name):
    for i, prefix in enumerate(SCENARIO_ORDER):
        if name.startswith(prefix):
            m = re.search(r"([\d.]+)$", name)
            return (i, float(m.group(1)) if m else 0.0, name)
    return (len(SCENARIO_ORDER), 0.0, name)


def summarize(runs):
    """{scenario: {"n": runs, "complete": runs that finished every task, metric: (min, median, max)}}"""
    groups = {}
    for r in runs:
        groups.setdefault(r["scenario"], []).append(r)
    summary = {}
    for name in sorted(groups, key=scenario_key):
        rs = groups[name]
        row = {"n": len(rs),
               "complete": sum(r["tasks_completed"] == r["tasks_total"] for r in rs),
               "loss_pct": rs[0]["loss_pct"], "delay_ms": rs[0]["delay_ms"]}
        for key, _ in METRICS:
            values = [r[key] for r in rs if r[key] is not None]
            row[key] = (min(values), statistics.median(values), max(values)) if values else None
        summary[name] = row
    return summary


def fmt(x):
    return f"{x:,.1f}" if isinstance(x, float) and x != int(x) else f"{x:,.0f}"


def write_tables(runs, summary, out):
    with open(os.path.join(out, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(runs[0].keys()))
        w.writeheader()
        w.writerows([{k: round(v, 2) if isinstance(v, float) else v for k, v in r.items()}
                     for r in runs])

    with open(os.path.join(out, "summary_table.csv"), "w", newline="") as f:
        w = csv.writer(f)
        header = ["scenario", "runs", "runs_all_tasks_done"]
        for key, _ in METRICS:
            header += [f"{key}_min", f"{key}_median", f"{key}_max"]
        w.writerow(header)
        for name, row in summary.items():
            line = [name, row["n"], row["complete"]]
            for key, _ in METRICS:
                line += [round(v, 2) for v in row[key]] if row[key] else ["", "", ""]
            w.writerow(line)

    lines = ["| Scenario | Runs | " + " | ".join(label for _, label in METRICS) + " |",
             "|---|---|" + "---|" * len(METRICS)]
    for name, row in summary.items():
        cells = []
        for key, _ in METRICS:
            if row[key]:
                lo, med, hi = row[key]
                cells.append(f"{fmt(med)} ({fmt(lo)} to {fmt(hi)})")
            else:
                cells.append("-")
        lines.append(f"| {name} | {row['n']} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Each cell: median (min to max) over the runs of that scenario.")
    table = "\n".join(lines)
    with open(os.path.join(out, "summary_table.md"), "w", encoding="utf-8") as f:
        f.write(table + "\n")
    return table


# ------------------------------------------------------------------ graphs

def style(ax, title, xlabel, ylabel, n_note):
    ax.set_title(title, loc="left", fontsize=12, color=TEXT, pad=22)
    ax.text(0, 1.02, n_note, transform=ax.transAxes, fontsize=8.5, color=TEXT_2, va="bottom")
    ax.set_xlabel(xlabel, color=TEXT_2)
    ax.set_ylabel(ylabel, color=TEXT_2)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#bbbbbb")
    ax.tick_params(colors=TEXT_2)
    ax.set_ylim(bottom=0)


def runs_note(rows, mark="Dot"):
    ns = sorted({r["n"] for r in rows})
    n = ns[0] if len(ns) == 1 else f"{ns[0]}-{ns[-1]}"
    whisker = "Bar" if mark == "Dot" else "Line"
    return f"{mark}: median of {n} runs. {whisker}: min to max."


def sweep_plot(plt, summary, kind, out):
    """Line graphs with x = loss % (kind 'loss') or delay ms (kind 'delay')."""
    xkey = "loss_pct" if kind == "loss" else "delay_ms"
    other = "delay_ms" if kind == "loss" else "loss_pct"
    points = {}
    for name, row in summary.items():
        if name.startswith("crash") or row[other] != 0:
            continue
        if name.startswith(kind) or name.startswith("baseline"):
            points.setdefault(row[xkey], (name, row))
    if len(points) < 3:
        print(f"  {kind} sweep: needs at least 3 {kind} levels (baseline counts as 0), "
              f"found {len(points)}; skipped")
        return []
    xs = sorted(points)
    rows = [points[x][1] for x in xs]
    xlabel = "Packet loss (%)" if kind == "loss" else "Added delay, server to workers (ms)"
    made = []
    for key, label in METRICS:
        if any(r[key] is None for r in rows):
            continue
        lo = [r[key][0] for r in rows]
        med = [r[key][1] for r in rows]
        hi = [r[key][2] for r in rows]
        fig, ax = plt.subplots(figsize=(6.4, 4.2))
        ax.errorbar(xs, med, yerr=[[m - l for m, l in zip(med, lo)], [h - m for h, m in zip(hi, med)]],
                    color=BLUE, linewidth=2, marker="o", markersize=7, capsize=4, elinewidth=1.2)
        style(ax, f"{label} vs {xlabel.split(' (')[0].lower()}", xlabel, label, runs_note(rows))
        ax.set_xticks(xs)
        if key in COUNTS:
            ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        fig.tight_layout()
        path = os.path.join(out, f"{kind}_vs_{key}.png")
        fig.savefig(path, dpi=150)
        plt.close(fig)
        made.append(path)
    return made


def scenarios_plot(plt, summary, out):
    """One panel per metric, one bar per scenario."""
    wanted = ["baseline", "crash", "loss10", "delay150"]
    names = [n for n in wanted if n in summary] or list(summary)
    if not names:
        return []
    rows = [summary[n] for n in names]
    keys = [(k, l) for k, l in METRICS if all(r[k] is not None for r in rows)]
    cols = 2
    nrows = (len(keys) + cols - 1) // cols
    fig, axes = plt.subplots(nrows, cols, figsize=(10, 3.4 * nrows))
    axes = list(axes.flat) if hasattr(axes, "flat") else [axes]
    for ax, (key, label) in zip(axes, keys):
        lo = [r[key][0] for r in rows]
        med = [r[key][1] for r in rows]
        hi = [r[key][2] for r in rows]
        ax.bar(names, med, color=BLUE, width=0.55,
               yerr=[[m - l for m, l in zip(med, lo)], [h - m for h, m in zip(hi, med)]],
               error_kw={"ecolor": TEXT, "elinewidth": 1.1, "capsize": 4})
        style(ax, label, "", "", runs_note(rows, mark="Bar"))
        if key in COUNTS:
            ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    for ax in axes[len(keys):]:
        ax.set_visible(False)
    fig.tight_layout(h_pad=2.5)
    path = os.path.join(out, "scenarios.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return [path]


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description="Tables and graphs from TDRP experiment runs.")
    ap.add_argument("results_dir", nargs="?", default="results")
    ap.add_argument("--out", default="plots", help="folder for tables and graphs")
    args = ap.parse_args()

    runs = find_runs(args.results_dir)
    if not runs:
        print(f"no run folders with server_summary.csv found in {args.results_dir}/")
        return 1
    os.makedirs(args.out, exist_ok=True)
    summary = summarize(runs)

    print(f"{len(runs)} runs, {len(summary)} scenarios\n")
    print(write_tables(runs, summary, args.out))
    for name, row in summary.items():
        if row["n"] < 5:
            print(f"  warning: {name} has only {row['n']} run(s); the project asks for at least 5")
        if row["complete"] < row["n"]:
            print(f"  warning: {name}: {row['n'] - row['complete']} run(s) did not finish every task")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator
        globals()["MaxNLocator"] = MaxNLocator
    except ImportError:
        print("\nmatplotlib is not installed: tables written, graphs skipped "
              "(install with: pip install matplotlib)")
        return 0

    made = sweep_plot(plt, summary, "loss", args.out)
    made += sweep_plot(plt, summary, "delay", args.out)
    made += scenarios_plot(plt, summary, args.out)
    print(f"\nwrote {len(made)} graphs and 3 tables to {args.out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())

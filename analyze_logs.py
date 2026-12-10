import argparse
import csv
import glob
import os
import re
import sys

from worker import MAX_RETRIES

EXPECTED_TASKS = 1000
SCENARIOS = ("baseline", "crash", "loss", "delay")


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def scenario_from_label(label):
    for name in SCENARIOS:
        if label.startswith(name):
            return name
    return "baseline"


def server_metrics(rows):
    def sent(t):
        return [r for r in rows if r["direction"] == "SEND" and r["msg_type"] == t]

    def notes(text):
        return [r for r in rows if r["direction"] == "NOTE" and text in r["note"]]

    dispatch_t = [float(r["epoch_s"]) for r in sent("TASK_DISPATCH")]
    ack_t = [float(r["epoch_s"]) for r in sent("ACK_RESULT")]
    results = [r for r in rows if r["direction"] == "RECV" and r["msg_type"] == "TASK_RESULT"]
    dup_dropped = len(notes("DUPLICATE result dropped"))
    rejected = len([r for r in notes("") if r["msg_type"] == "TASK_RESULT"]) - dup_dropped
    tasks_done = len({r["task_id"] for r in results})
    accepted = len(results) - dup_dropped - rejected
    return {
        "completion_time_ms": round((max(ack_t) - min(dispatch_t)) * 1000)
        if dispatch_t and ack_t else -1,
        "tasks_completed": tasks_done,
        "results_counted_twice": accepted - tasks_done,
        "duplicate_results_dropped": dup_dropped,
        "reassigned_task_count": len({r["task_id"] for r in sent("TASK_DISPATCH")
                                      if r["note"].startswith("REASSIGN")}),
        "task_timeouts": len(notes("TIMEOUT")),
        "workers_declared_dead": len(notes("worker dead")),
    }


def worker_metrics(worker_files):
    executions = {}          
    per_worker = {}
    max_retry = 0
    m = {"result_retransmits": 0, "implicit_acks": 0, "results_given_up": 0,
         "workers_crashed": 0, "workers_without_stop": 0}
    for path in worker_files:
        wid = os.path.basename(path)[len("worker_"):-len(".csv")]
        rows = read(path)
        count = 0
        crashed = got_stop = False
        for r in rows:
            note = r["note"]
            if r["direction"] == "SEND" and r["msg_type"] == "TASK_RESULT":
                if note.startswith("found="):
                    executions[r["task_id"]] = executions.get(r["task_id"], 0) + 1
                    count += 1
                found = re.search(r"retransmit (\d+)", note)
                if found:
                    m["result_retransmits"] += 1
                    max_retry = max(max_retry, int(found.group(1)))
            elif r["direction"] == "RECV" and r["msg_type"] == "STOP":
                got_stop = True
            elif r["direction"] == "NOTE":
                m["implicit_acks"] += "implicit ACK" in note
                m["results_given_up"] += note.startswith("gave up")
                crashed = crashed or note.startswith("CRASH")
        per_worker[wid] = count
        m["workers_crashed"] += crashed
        m["workers_without_stop"] += not crashed and not got_stop
    m["duplicate_executions"] = sum(n - 1 for n in executions.values() if n > 1)
    m["max_retransmits_one_result"] = max_retry
    return m, per_worker


def checks_for(scenario, s, expected):
    """Acceptance criteria from the project description, one list per scenario."""
    all_done = ("all tasks completed", s["tasks_completed"] == expected)
    once = ("no result counted twice", s["results_counted_twice"] == 0)
    if scenario == "baseline":
        return [all_done, once,
                ("zero duplicate executions", s["duplicate_executions"] == 0)]
    if scenario == "crash":
        return [all_done, once,
                ("a worker was crashed (--die-after)", s["workers_crashed"] >= 1),
                ("server declared the worker dead", s["workers_declared_dead"] >= 1),
                ("its task was reassigned", s["reassigned_task_count"] >= 1)]
    if scenario == "loss":
        return [all_done, once,
                ("duplicate suppression triggered", s["duplicate_results_dropped"] >= 1)]
    if scenario == "delay":
        return [all_done, once,
                (f"no result retransmitted more than {MAX_RETRIES} times",
                 s["max_retransmits_one_result"] <= MAX_RETRIES),
                ("no worker crashed", s["workers_crashed"] == 0),
                ("every worker exited on STOP", s["workers_without_stop"] == 0)]
    raise ValueError(f"unknown scenario {scenario!r}")


def analyze(folder, expected=EXPECTED_TASKS, scenario=None):
    server_file = glob.glob(os.path.join(folder, "server_packets_*.csv"))
    if not server_file:
        print(f"no server_packets_*.csv in {folder}")
        return False
    label = os.path.basename(server_file[0])[len("server_packets_"):-len(".csv")]
    scenario = scenario or scenario_from_label(label)
    worker_files = sorted(glob.glob(os.path.join(folder, "worker_*.csv")))

    summary = {"scenario": scenario, "expected_tasks": expected}
    summary.update(server_metrics(read(server_file[0])))
    wm, per_worker = worker_metrics(worker_files)
    summary.update(wm)
    summary["workers"] = len(worker_files)

    checks = checks_for(scenario, summary, expected)
    passed = all(ok for _, ok in checks)
    summary["result"] = "PASS" if passed else "FAIL"
    for wid, n in per_worker.items():
        summary[f"tasks_worker_{wid}"] = n

    with open(os.path.join(folder, "summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["metric", "value"])
        for k, v in summary.items():
            w.writerow([k, v])
        for name, ok in checks:
            w.writerow([f"check: {name}", "OK" if ok else "FAIL"])

    print(f"---- {scenario} summary ----")
    for k, v in summary.items():
        print(f"{k:<28} {v}")
    print("---- checks ----")
    for name, ok in checks:
        print(f"[{'OK' if ok else 'FAIL'}] {name}")
    return passed


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="metrics + PASS/FAIL for one run")
    ap.add_argument("folder", nargs="?", default="logs")
    ap.add_argument("expected", nargs="?", type=int, default=EXPECTED_TASKS)
    ap.add_argument("--scenario", choices=SCENARIOS,
                    help="default: taken from the server log label")
    a = ap.parse_args()
    sys.exit(0 if analyze(a.folder, a.expected, a.scenario) else 1)
import csv
import glob
import os
import sys

EXPECTED_TASKS = 1000


def read(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def analyze(folder, expected=EXPECTED_TASKS):
    server_file = glob.glob(os.path.join(folder, "server_packets_*.csv"))
    if not server_file:
        print(f"no server_packets_*.csv in {folder}")
        return False
    server_rows = read(server_file[0])
    worker_files = sorted(glob.glob(os.path.join(folder, "worker_*.csv")))

    dispatch_t = [float(r["epoch_s"]) for r in server_rows
                  if r["direction"] == "SEND" and r["msg_type"] == "TASK_DISPATCH"]
    ack_t = [float(r["epoch_s"]) for r in server_rows
             if r["direction"] == "SEND" and r["msg_type"] == "ACK_RESULT"]
    completion_ms = round((max(ack_t) - min(dispatch_t)) * 1000) \
        if dispatch_t and ack_t else -1

    results = [r for r in server_rows if r["direction"]
               == "RECV" and r["msg_type"] == "TASK_RESULT"]
    tasks_done = len({r["task_id"] for r in results})

    duplicate_results = len(results) - tasks_done

    executions = {}
    per_worker = {}
    for path in worker_files:
        wid = os.path.basename(path)[len("worker_"):-len(".csv")]
        count = 0
        for r in read(path):
            if r["dir"] == "SEND" and r["type"] == "TASK_RESULT" and r["note"].startswith("found="):
                executions[r["task_id"]] = executions.get(r["task_id"], 0) + 1
                count += 1
        per_worker[wid] = count
    duplicate_executions = sum(n - 1 for n in executions.values() if n > 1)

    passed = tasks_done == expected and duplicate_executions == 0

    summary = {
        "completion_time_ms": completion_ms,
        "tasks_completed": tasks_done,
        "expected_tasks": expected,
        "duplicate_executions": duplicate_executions,
        "duplicate_results_received": duplicate_results,
        "workers": len(worker_files),
        "result": "PASS" if passed else "FAIL",
    }
    for wid, n in per_worker.items():
        summary[f"tasks_worker_{wid}"] = n

    with open(os.path.join(folder, "summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["metric", "value"])
        for k, v in summary.items():
            w.writerow([k, v])

    print("---- baseline summary ----")
    for k, v in summary.items():
        print(f"{k:<28} {v}")
    return passed


if __name__ == "__main__":
    folder = sys.argv[1] if len(sys.argv) > 1 else "logs"
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else EXPECTED_TASKS
    sys.exit(0 if analyze(folder, expected) else 1)

"""server_report.py - writes the CSV outputs and prints the run summary."""

import csv
import os
import time


def _fmt_addr(addr):
    return f"{addr[0]}:{addr[1]}"


def write_reports(args, tasks, workers, metrics, rto, completed, t_start, end, reasm=None):
    total_s = end - t_start
    _write_tasks(args, tasks, t_start)
    _write_workers(args, workers)
    _append_summary(args, metrics, rto, len(tasks), completed, total_s, len(workers))
    _print_summary(args, tasks, workers, metrics, rto, completed, total_s, reasm)


def _write_tasks(args, tasks, t_start):
    path = os.path.join(args.out_dir, f"server_tasks_{args.label}.csv")
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["task_id", "start", "length", "attempts", "reassigned", "completed_by",
                     "first_dispatch_s", "completed_s", "latency_ms", "found", "number",
                     "duplicate_results"])
        for t in tasks:
            fd = "" if t.first_dispatch is None else f"{t.first_dispatch - t_start:.6f}"
            ca = "" if t.completed_at is None else f"{t.completed_at - t_start:.6f}"
            lat = "" if (t.completed_at is None or t.first_dispatch is None) else \
                f"{(t.completed_at - t.first_dispatch) * 1000:.3f}"
            wr.writerow([t.id, t.start, t.length, t.attempts, int(t.reassigned),
                         "" if t.completed_by is None else t.completed_by, fd, ca, lat,
                         "" if t.found is None else t.found,
                         "" if t.number is None else t.number, t.dup_results])


def _write_workers(args, workers):
    path = os.path.join(args.out_dir, f"server_workers_{args.label}.csv")
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["worker_id", "addr", "tasks_completed", "idle_ms", "busy_ms", "alive_at_end"])
        for w in workers:
            wr.writerow([w.id, _fmt_addr(w.addr), w.tasks_done, f"{w.idle_total * 1000:.1f}",
                         f"{w.busy_total * 1000:.1f}", int(w.alive)])


def _append_summary(args, m, rto, num_tasks, completed, total_s, num_workers):
    path = os.path.join(args.out_dir, "server_summary.csv")
    new = not os.path.exists(path)
    with open(path, "a", newline="") as f:
        wr = csv.writer(f)
        if new:
            wr.writerow(["label", "epoch_s", "tasks_total", "tasks_completed",
                         "total_completion_time_ms", "reassigned_task_count",
                         "reassign_events", "dispatch_retransmits", "task_timeouts",
                         "duplicate_results_dropped", "bad_packets", "packets_sent",
                         "packets_received", "final_rto_ms", "workers"])
        wr.writerow([args.label, f"{time.time():.3f}", num_tasks, completed,
                     f"{total_s * 1000:.1f}", len(m.reassigned_tasks), m.reassign_events,
                     m.dispatch_retransmits, m.task_timeouts, m.dup_results_dropped,
                     m.bad_packets, m.pkts_sent, m.pkts_recv, f"{rto.rto * 1000:.1f}",
                     num_workers])


def _print_summary(args, tasks, workers, m, rto, completed, total_s, reasm=None):
    ok = completed == len(tasks)
    exactly_once = sum(1 for t in tasks if t.done) == completed
    print("\n================ RJDAP server summary ================")
    print(f" scenario label            : {args.label}")
    print(f" tasks completed           : {completed}/{len(tasks)}  ({'OK' if ok else 'INCOMPLETE'})")
    print(f" total_completion_time     : {total_s * 1000:.1f} ms")
    print(f" reassigned_task_count     : {len(m.reassigned_tasks)}"
          f"  (events: {m.reassign_events}, same-worker retransmits: {m.dispatch_retransmits})")
    print(f" task timeouts             : {m.task_timeouts}")
    print(f" duplicate_results_dropped : {m.dup_results_dropped}")
    print(f" exactly-once check        : {'OK' if exactly_once else 'VIOLATED'}")
    print(f" bad/corrupt packets       : {m.bad_packets}")
    if reasm is not None:
        print(f" fragments dup/bad/expired : {reasm.duplicates} / {reasm.bad} / {reasm.expired}")
    print(f" packets sent / received   : {m.pkts_sent} / {m.pkts_recv}")
    print(f" final RTO                 : {rto.rto * 1000:.1f} ms")
    for w in workers:
        print(f"  worker {w.id} {_fmt_addr(w.addr):>21}: done={w.tasks_done:4d} "
              f"idle={w.idle_total * 1000:9.1f} ms busy={w.busy_total * 1000:9.1f} ms "
              f"{'alive' if w.alive else 'DEAD'}")
    print("======================================================")

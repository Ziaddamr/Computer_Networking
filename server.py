#!/usr/bin/env python3

import argparse
import collections
import os
import socket
import sys
import time

import protocol as P
from logger import PacketLogger
from rto import RtoEstimator
from server_report import write_reports
from server_state import Metrics, Task, Worker

MAX_ATTEMPT = 255          
DEAD_AFTER_TIMEOUTS = 2    
WINDOW_DEFAULT = 2


def fmt_addr(addr):
    return f"{addr[0]}:{addr[1]}"


class Server:
    def __init__(self, args):
        self.args = args
        self.t_boot = time.monotonic()

        os.makedirs(args.log_dir, exist_ok=True)
        os.makedirs(args.out_dir, exist_ok=True)
        self.log = PacketLogger(
            os.path.join(args.log_dir, f"server_packets_{args.label}.csv"), self.t_boot)

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((args.host, args.port))
        self.sock.settimeout(args.tick)

        self.tasks = [Task(i, i * args.range_size, args.range_size) for i in range(args.tasks)]
        self.queue = collections.deque(self.tasks)
        self.completed = 0

        self.workers = {}            # id -> Worker
        self.by_addr = {}            # (ip, port) -> Worker
        self.next_id = 1

        self.rto = RtoEstimator(args.timeout, floor=args.timeout, ceiling=args.max_rto)
        self.metrics = Metrics()
        self.reasm = P.Reassembler()     # rebuilds FRAGMENT messages (one for the whole run)

        self.started = False
        self.finished = False
        self.t_start = None
        self.t_done = None

    # ------------------------------------------------------------------ I/O
    def send(self, addr, msg_type, worker_id, task_id, attempt, payload=b"", note=""):
        attempt = min(attempt, MAX_ATTEMPT)
        if len(payload) > P.MAX_PAYLOAD:
            # too big for one packet: send it as FRAGMENT packets
            pkts = P.split_payload(msg_type, worker_id, task_id, attempt, payload)
            note = (note + " " if note else "") + \
                f"fragmented {P.MSG_NAMES[msg_type]} into {len(pkts)}"
            log_type = P.FRAGMENT
        else:
            pkts = [P.pack(msg_type, worker_id, task_id, attempt, payload)]
            log_type = msg_type
        for pkt in pkts:
            try:
                self.sock.sendto(pkt, addr)
            except OSError as e:       # e.g. ICMP unreachable on Windows
                note = (note + " " if note else "") + f"sendto_error={e.__class__.__name__}"
            self.metrics.pkts_sent += 1
            self.log.log("SEND", fmt_addr(addr), P.MSG_NAMES[log_type], worker_id, task_id,
                         attempt, len(pkt) - P.HEADER_SIZE, note)

    def recv_one(self):
        try:
            data, addr = self.sock.recvfrom(2048)
        except socket.timeout:
            return
        except OSError:                
            return
        now = time.monotonic()
        self.metrics.pkts_recv += 1
        msg = P.unpack(data)
        if msg is None:
            self.metrics.bad_packets += 1
            self.log.log("RECV_BAD", fmt_addr(addr), "?", "", "", "", len(data),
                         "malformed/bad checksum - dropped")
            return
        msg_type, wid, tid, attempt, payload = msg
        self.log.log("RECV", fmt_addr(addr), P.MSG_NAMES[msg_type], wid, tid, attempt, len(payload))
        if msg_type == P.FRAGMENT:
            whole = self.reasm.add(addr, wid, tid, attempt, payload, now)
            if whole is None:
                return                 # message not complete yet (or bad/duplicate fragment)
            msg_type, payload = whole  # complete: handle it like a normal message
            self.note(addr, P.MSG_NAMES[msg_type], wid, tid, attempt,
                      f"reassembled from fragments ({len(payload)} bytes)")
        if msg_type == P.WORKER_JOIN:
            self.on_join(addr, now)
        elif msg_type == P.HEARTBEAT:
            self.on_heartbeat(wid, addr, now)
        elif msg_type == P.TASK_RESULT:
            self.on_result(wid, tid, attempt, payload, addr, now)
        else:
            self.note(addr, P.MSG_NAMES[msg_type], wid, tid, attempt, "unexpected type - ignored")

    def note(self, addr, msg_type, wid, tid, attempt, text):
        self.log.log("NOTE", fmt_addr(addr), msg_type, wid, tid, attempt, "", text)

    # ------------------------------------------------------- worker handling
    def touch(self, w, addr, now):
        """Any valid packet from a worker proves it is alive."""
        w.last_seen = now
        if w.addr != addr:
            self.by_addr.pop(w.addr, None)
            w.addr = addr
            self.by_addr[addr] = w
        if not w.alive:
            w.alive = True
            w.consec_timeouts = 0
            w.idle_since = now if self.started else None
            self.note(addr, "", w.id, "", "", "worker revived")

    def on_join(self, addr, now):
        if self.finished:
            self.send(addr, P.STOP, 0, 0, 0, note="join after completion")
            return
        w = self.by_addr.get(addr)
        if w is None:
            if self.next_id > 255:
                self.note(addr, "WORKER_JOIN", "", "", "", "worker table full - ignored")
                return
            w = Worker(self.next_id, addr, now)
            self.next_id += 1
            self.workers[w.id] = w
            self.by_addr[addr] = w
            if self.started:
                w.idle_since = now
        else:
            self.touch(w, addr, now)
        self.send(addr, P.JOIN_ACK, w.id, 0, 0)

    def on_heartbeat(self, wid, addr, now):
        w = self.workers.get(wid)
        if w is None:
            self.note(addr, "HEARTBEAT", wid, "", "", "unknown worker - ignored")
            return
        self.touch(w, addr, now)

    def mark_dead(self, w, now, reason):
        if not w.alive:
            return
        w.alive = False
        self.note(w.addr, "", w.id, "", "", f"worker dead: {reason}")
        for task, _, _ in reversed(list(w.inflight.values())):
            if not task.done:
                self.queue.appendleft(task)      # reassign immediately, keep the order
        if w.inflight:
            w.busy_total += now - w.busy_since
            w.inflight.clear()
        w.idle_since = None

    def check_workers(self, now):
        for w in self.workers.values():
            if w.alive and now - w.last_seen > self.args.worker_timeout:
                self.mark_dead(w, now, f"silent for {now - w.last_seen:.2f}s")

    # ------------------------------------------------------------ start
    def maybe_start(self, now):
        if self.started:
            return
        alive = [w for w in self.workers.values() if w.alive]
        waited = now - self.t_boot
        if len(alive) >= self.args.expect_workers or (alive and waited >= self.args.start_timeout):
            self.started = True
            self.t_start = now
            for w in alive:
                w.idle_since = now
            print(f"[server] starting with {len(alive)} worker(s), {len(self.tasks)} tasks, "
                  f"window {self.args.window}")

    # --------------------------------------------------------------- dispatch
    def next_task(self):
        while self.queue:
            task = self.queue.popleft()
            if not task.done:
                return task
        return None

    def dispatch_pending(self, now):
        while True:
            free = [w for w in self.workers.values()
                    if w.alive and len(w.inflight) < self.args.window]
            if not free:
                return
            task = self.next_task()
            if task is None:
                return
            candidates = [w for w in free if w.id != task.last_worker] or free
            # fewest tasks in flight first, then the worker that has been idle longest
            worker = min(candidates, key=lambda x: (
                len(x.inflight), x.idle_since if x.idle_since is not None else now))
            self.dispatch(task, worker, now)

    def dispatch(self, task, w, now):
        m = self.metrics
        task.attempts += 1
        if task.first_dispatch is None:
            task.first_dispatch = now
        note = ""
        if task.attempts > 1:
            if w.id != task.last_worker:
                m.reassigned_tasks.add(task.id)
                m.reassign_events += 1
                task.reassigned = True
                note = f"REASSIGN from worker {task.last_worker}"
            else:
                m.dispatch_retransmits += 1
                note = "RETRANSMIT to same worker"
        if not w.inflight:                   # idle -> busy
            if w.idle_since is not None:
                w.idle_total += now - w.idle_since
                w.idle_since = None
            w.busy_since = now
        task.last_worker = w.id
        task.sent[min(task.attempts, MAX_ATTEMPT)] = (now, w.id)   # same value the header carries
        # the n-th task in the pipeline waits behind the others, so give it n x the timeout
        slot = len(w.inflight) + 1
        w.inflight[task.id] = [task, now, now + slot * self.rto.timeout_for(task.attempts)]
        self.send(w.addr, P.TASK_DISPATCH, w.id, task.id, task.attempts,
                  P.pack_task(task.start, task.length), note)

    def check_timeouts(self, now):
        for w in list(self.workers.values()):
            for tid, (_, _, deadline) in list(w.inflight.items()):
                if w.alive and tid in w.inflight and now >= deadline:
                    self.on_timeout(w, tid, now)

    def finish_slot(self, w, tid, now):
        """Remove one task from a worker's pipeline; returns its dispatch time."""
        _, sent_at, _ = w.inflight.pop(tid)
        if not w.inflight:                   # busy -> idle
            w.busy_total += now - w.busy_since
            w.busy_since = None
            w.idle_since = now
        return sent_at

    def on_timeout(self, w, tid, now):
        task = w.inflight[tid][0]
        sent_at = self.finish_slot(w, tid, now)
        if task.done:                       # moot assignment (another worker finished it)
            return
        self.metrics.task_timeouts += 1
        self.note(w.addr, "", w.id, task.id, task.attempts,
                  f"TIMEOUT after {now - sent_at:.3f}s - requeue")
        # silent since the dispatch -> probably crashed; otherwise just packet loss
        w.consec_timeouts = w.consec_timeouts + 1 if w.last_seen < sent_at else 0
        self.queue.appendleft(task)
        if w.consec_timeouts >= DEAD_AFTER_TIMEOUTS:
            self.mark_dead(w, now, f"{w.consec_timeouts} consecutive silent timeouts")

    # ----------------------------------------------------------------- result
    def on_result(self, wid, tid, attempt, payload, addr, now):
        result = P.unpack_result(payload)
        if result is None or not (0 <= tid < len(self.tasks)):
            self.metrics.bad_packets += 1
            self.note(addr, "TASK_RESULT", wid, tid, attempt,
                      "invalid result payload / task id - dropped")
            return
        w = self.workers.get(wid)
        if w is None:
            self.note(addr, "TASK_RESULT", wid, tid, attempt, "unknown worker - ignored")
            return
        self.touch(w, addr, now)
        task = self.tasks[tid]

        # ALWAYS acknowledge (an earlier ACK may have been lost) ...
        self.send(addr, P.ACK_RESULT, w.id, tid, attempt)

        # ... but count the result at most once.
        if task.done:
            task.dup_results += 1
            self.metrics.dup_results_dropped += 1
            self.note(addr, "TASK_RESULT", wid, tid, attempt, "DUPLICATE result dropped")
        else:
            self.accept_result(task, w, result, now, attempt)

        if tid in w.inflight:               # result answers one of this worker's assignments
            self.finish_slot(w, tid, now)
            w.consec_timeouts = 0

    def accept_result(self, task, w, result, now, attempt):
        task.done = True
        task.completed_at = now
        task.completed_by = w.id
        task.found, task.number = result
        w.tasks_done += 1
        self.completed += 1
        # The worker echoes the attempt number, so we know exactly which dispatch this
        # result answers. That lets us take a sample even from a retransmitted task or a
        # late result (Karn's rule is not needed), so the RTO can grow when RTT > 200 ms.
        sent = task.sent.get(attempt)
        if sent is not None and sent[1] == w.id:
            self.rto.sample(now - sent[0])
        if self.completed == len(self.tasks):
            self.finished = True
            self.t_done = now

    # ------------------------------------------------------------------- run
    def run(self):
        deadline = self.t_boot + self.args.max_runtime
        try:
            while not self.finished:
                if time.monotonic() > deadline:
                    print("[server] max runtime reached - aborting")
                    break
                self.recv_one()
                now = time.monotonic()
                self.check_workers(now)
                self.maybe_start(now)
                if self.started and not self.finished:
                    self.check_timeouts(now)
                    self.dispatch_pending(now)
        except KeyboardInterrupt:
            print("\n[server] interrupted")
        end = self.t_done if self.t_done is not None else time.monotonic()
        self.close_idle_accounting(end)
        self.shutdown()
        write_reports(self.args, self.tasks, list(self.workers.values()), self.metrics,
                      self.rto, self.completed,
                      self.t_start if self.t_start is not None else end, end,
                      reasm=self.reasm)
        self.log.close()
        return 0 if self.completed == len(self.tasks) else 1

    def close_idle_accounting(self, end):
        for w in self.workers.values():
            if w.alive and not w.inflight and w.idle_since is not None:
                w.idle_total += end - w.idle_since
                w.idle_since = None

    def shutdown(self):
        """STOP is unacknowledged, so repeat it; keep ACKing late result retransmissions."""
        end = time.monotonic() + self.args.grace
        next_stop = 0.0
        try:
            while time.monotonic() < end:
                now = time.monotonic()
                if now >= next_stop:
                    for w in self.workers.values():
                        self.send(w.addr, P.STOP, w.id, 0, 0)
                    next_stop = now + 0.25
                self.recv_one()
        except KeyboardInterrupt:
            pass


def parse_args():
    p = argparse.ArgumentParser(description="RJDAP Command Hub (server)")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9999)
    p.add_argument("--tasks", type=int, default=1000, help="number of tasks (<= 65535)")
    p.add_argument("--range-size", type=int, default=5000,
                   help="numbers per task; task i covers [i*range, (i+1)*range)")
    p.add_argument("--expect-workers", type=int, default=4,
                   help="wait for this many workers before starting the clock")
    p.add_argument("--start-timeout", type=float, default=30.0,
                   help="start anyway with >=1 worker after this many seconds")
    p.add_argument("--timeout", type=float, default=0.2,
                   help="initial / minimum task timeout in seconds (RTO floor)")
    p.add_argument("--max-rto", type=float, default=2.0, help="timeout ceiling in seconds")
    p.add_argument("--window", type=int, default=WINDOW_DEFAULT,
                   help="tasks a worker may have in flight at once (1 = stop-and-wait)")
    p.add_argument("--worker-timeout", type=float, default=3.0,
                   help="seconds of silence before a worker is declared dead")
    p.add_argument("--grace", type=float, default=1.5,
                   help="seconds to keep ACKing / sending STOP after the last task")
    p.add_argument("--max-runtime", type=float, default=600.0, help="hard safety limit (s)")
    p.add_argument("--tick", type=float, default=0.005, help="socket poll interval (s)")
    p.add_argument("--label", default="baseline", help="scenario label for output file names")
    p.add_argument("--log-dir", default="logs")
    p.add_argument("--out-dir", default="results")
    a = p.parse_args()
    if a.window < 1:
        p.error("--window must be at least 1")
    if not (1 <= a.tasks <= 65535):
        p.error("--tasks must be in 1..65535 (task_id is 16 bits)")
    if a.range_size < 1 or a.tasks * a.range_size >= 2 ** 32:
        p.error("--range-size * --tasks must be < 2^32 (start/length are 32 bits)")
    return a


if __name__ == "__main__":
    sys.exit(Server(parse_args()).run())

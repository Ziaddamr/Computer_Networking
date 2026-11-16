"""logger.py - CSV packet logger used by the server (and usable by the worker)."""

import os
import csv
import time


class PacketLogger:
    COLUMNS = ["t_rel_s", "epoch_s", "direction", "peer", "msg_type",
               "worker_id", "task_id", "attempt", "payload_len", "note"]

    def __init__(self, path, t0=None):
        self.t0 = time.monotonic() if t0 is None else t0
        self.f = open(path, "w", newline="", buffering=1)
        self.w = csv.writer(self.f)
        self.w.writerow(self.COLUMNS)

    def log(self, direction, peer, msg_type, worker_id, task_id, attempt, payload_len, note=""):
        self.w.writerow([f"{time.monotonic() - self.t0:.6f}", f"{time.time():.6f}",
                         direction, peer, msg_type, worker_id, task_id, attempt,
                         payload_len, note])

    def close(self):
        self.f.close()


NAMES = {0: "WORKER_JOIN", 1: "HEARTBEAT", 2: "TASK_DISPATCH", 3: "TASK_RESULT",
         4: "ACK_RESULT", 5: "JOIN_ACK", 6: "STOP"}

HEADER = ["time_ms", "dir", "type", "worker_id",
          "task_id", "attempt", "bytes", "note"]


def open_log(name, folder="logs"):
    os.makedirs(folder, exist_ok=True)
    f = open(os.path.join(folder, f"{name}.csv"), "w", newline="")
    w = csv.writer(f)
    w.writerow(HEADER)
    return f, w


def log(w, direction, msg_type, worker_id, task_id, attempt, size, note=""):
    w.writerow([int(time.time() * 1000), direction, NAMES.get(msg_type, msg_type),
                worker_id, task_id, attempt, size, note])

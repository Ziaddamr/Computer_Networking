"""logger.py - CSV packet logger used by the server (and usable by the worker)."""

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

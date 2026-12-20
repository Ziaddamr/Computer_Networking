import os
import csv
import time

class PacketLogger:
  
    COLUMNS = ["t_rel_s", "epoch_s", "direction", "peer", "msg_type",
               "worker_id", "task_id", "attempt", "payload_len", "note"]

    def __init__(self, path=None, t0=None):
       if t0 is None:
        self.t0 = time.monotonic()   
       else:
        self.t0 = t0                 
        self.f = None
        self.w = None
        self.buffer = []
        if path is not None:
            self.open(path)

    def open(self, path):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        self.f = open(path, "w", newline="", buffering=1)
        self.w = csv.writer(self.f)
        self.w.writerow(self.COLUMNS)
        self.w.writerows(self.buffer)
        self.buffer = []

    def log(self, direction, peer, msg_type, worker_id, task_id, attempt, payload_len, note=""):
        row = [f"{time.monotonic() - self.t0:.6f}", f"{time.time():.6f}",
               direction, peer, msg_type, worker_id, task_id, attempt,
               payload_len, note]
        if self.w is None:
            self.buffer.append(row)
        else:
            self.w.writerow(row)

    def close(self):
        if self.f is not None:
            self.f.close()
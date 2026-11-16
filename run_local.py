import argparse
import subprocess
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument("scenario", choices=["baseline", "crash", "loss10"])
# use worker.py for the real worker
ap.add_argument("--worker", default="mock_worker.py")
ap.add_argument("--tasks", default="1000")
a = ap.parse_args()

extra = {i: [] for i in range(4)}
if a.scenario == "crash":
    # worker 0 hard-exits after 20 tasks
    extra[0] = ["--die-after", "20"]
elif a.scenario == "loss10":
    for i in range(4):
        extra[i] = ["--loss", "0.10", "--seed", str(i + 1)]

server = subprocess.Popen([sys.executable, "server.py", "--tasks", a.tasks,
                           "--label", a.scenario])
# let the server bind its port
time.sleep(0.5)
workers = [subprocess.Popen([sys.executable, a.worker] + extra[i])
           for i in range(4)]

try:
    server.wait()
finally:
    for w in workers:
        if w.poll() is None:
            w.terminate()

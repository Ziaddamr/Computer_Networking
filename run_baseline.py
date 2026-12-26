import glob
import os
import shutil
import subprocess
import sys
import time

from analyze_logs import analyze

NUM_WORKERS = 4
EXPECTED_TASKS = 1000
SEED = 42
TIMEOUT = 120

PY = sys.executable


def main():
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    os.makedirs("logs", exist_ok=True)
    for old in glob.glob("logs/*.csv"):
        try:
            os.remove(old)
        except PermissionError:
            print(f"could not delete {old}, close it and rerun")
            sys.exit(1)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = os.path.join("results", f"baseline_{stamp}_seed{SEED}")
    os.makedirs(out)

    print(f"starting server + {NUM_WORKERS} workers")
    server = subprocess.Popen([PY, "server.py", "--host", "127.0.0.1"])
    time.sleep(0.5) # time gap to give the server time to open a socket
    workers = [subprocess.Popen([PY, "worker.py"]) for _ in range(NUM_WORKERS)]

    start = time.time()
    try:
        for w in workers:
            w.wait(timeout=max(TIMEOUT - (time.time() - start), 1))
    except subprocess.TimeoutExpired:
        print("timeout, killing processes")
        for w in workers:
            w.kill()

    try:

        server.wait(timeout=3)
    except subprocess.TimeoutExpired:
        server.terminate()
        server.wait()
    print(f"run took {time.time() - start:.1f} s")

    for f in glob.glob("logs/*.csv"):
        shutil.copy(f, out)
    print(f"logs saved to {out}")

    passed = analyze(out, EXPECTED_TASKS)
    print("BASELINE", "PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()

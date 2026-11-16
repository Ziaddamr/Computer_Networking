import argparse, hashlib, os, random, socket, sys, time
import protocol as P

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=9999)
ap.add_argument("--loss", type=float, default=0.0)      # drop prob on send AND recv
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--die-after", type=int, default=-1)    # hard-exit after N computed tasks
ap.add_argument("--hb", type=float, default=0.5)
a = ap.parse_args()
rnd = random.Random(a.seed)
srv = ("127.0.0.1", a.port)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(0.01)

def tx(t, wid, tid, att, pl=b""):
    if rnd.random() >= a.loss:
        s.sendto(P.pack(t, wid, tid, att, pl), srv)

def rx():
    try: d, _ = s.recvfrom(2048)
    except (socket.timeout, OSError): return None
    if rnd.random() < a.loss: return None
    return P.unpack(d)

def work(start, n):
    for x in range(start, start + n):
        if hashlib.sha256(str(x).encode()).hexdigest().startswith("0000"): return 1, x
    return 0, 0

wid = None
while wid is None:
    tx(P.WORKER_JOIN, 0, 0, 0)
    t0 = time.time()
    while time.time() - t0 < 0.3 and wid is None:
        m = rx()
        if m and m[0] == P.JOIN_ACK: wid = m[1]
done = {}; pending = None; computed = 0; last_hb = 0
while True:
    now = time.time()
    if now - last_hb > a.hb: tx(P.HEARTBEAT, wid, 0, 0); last_hb = now
    if pending and now - pending[3] > 0.15:
        tx(P.TASK_RESULT, wid, pending[0], pending[1], pending[2]); pending[3] = now
    m = rx()
    if not m: continue
    t, _, tid, att, pl = m
    if t == P.STOP: break
    if t == P.ACK_RESULT and pending and pending[0] == tid: pending = None
    if t == P.TASK_DISPATCH:
        if pending and pending[0] != tid: pending = None   # dispatch = implicit ACK
        if tid not in done:
            if computed == a.die_after: os._exit(1)
            st, ln = P.unpack_task(pl)
            done[tid] = P.pack_result(*work(st, ln)); computed += 1
        pending = [tid, att, done[tid], 0]
        tx(P.TASK_RESULT, wid, tid, att, done[tid]); pending[3] = time.time()

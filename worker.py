import socket
import hashlib
import time
import csv
import os
import sys

import protocol as p

SERVER_IP = "127.0.0.1"
SERVER_PORT = 9000
DIFFICULTY = 3          # leading zeros in sha256 hex
JOIN_RETRY = 1.0        # seconds between WORKER_JOIN retries
ACK_TIMEOUT = 0.2       # seconds to wait for ACK_RESULT
MAX_RETRIES = 5
IDLE_EXIT = 10.0        # exit if server silent this long (STOP lost)

NAMES = {p.WORKER_JOIN: "WORKER_JOIN", p.HEARTBEAT: "HEARTBEAT",
         p.TASK_DISPATCH: "TASK_DISPATCH", p.TASK_RESULT: "TASK_RESULT",
         p.ACK_RESULT: "ACK_RESULT", p.JOIN_ACK: "JOIN_ACK", p.STOP: "STOP"}


def open_log(name):
    os.makedirs("logs", exist_ok=True)
    f = open(f"logs/{name}.csv", "w", newline="")
    w = csv.writer(f)
    w.writerow(["time_ms", "dir", "type", "worker_id", "task_id", "attempt", "bytes", "note"])
    return f, w


def log(w, direction, msg_type, worker_id, task_id, attempt, size, note=""):
    w.writerow([int(time.time() * 1000), direction, NAMES.get(msg_type, msg_type),
                worker_id, task_id, attempt, size, note])


def send(sock, w, addr, msg_type, worker_id, task_id=0, attempt=0, payload=b"", note=""):
    pkt = p.pack(msg_type, worker_id, task_id, attempt, payload)
    sock.sendto(pkt, addr)
    log(w, "SEND", msg_type, worker_id, task_id, attempt, len(pkt), note)


def recv(sock, w, timeout):
    sock.settimeout(timeout)
    try:
        data, _ = sock.recvfrom(2048)
    except (socket.timeout, ConnectionResetError):   # reset = windows icmp error
        return None
    msg = p.unpack(data)
    if msg is None:
        log(w, "RECV", "INVALID", "-", "-", "-", len(data), "dropped")
        return None
    log(w, "RECV", msg[0], msg[1], msg[2], msg[3], len(data))
    return msg


def compute(start, length):
    target = "0" * DIFFICULTY
    for n in range(start, start + length):
        if hashlib.sha256(str(n).encode()).hexdigest().startswith(target):
            return 1, n
    return 0, 0


def join(sock, w, addr):
    while True:
        send(sock, w, addr, p.WORKER_JOIN, 0)          # id 0 = not assigned yet
        msg = recv(sock, w, JOIN_RETRY)
        if msg and msg[0] == p.JOIN_ACK:
            return msg[1]                              # server puts our id in worker_id


def send_result(sock, w, addr, worker_id, task_id, attempt, result, note, pending):
    for retry in range(MAX_RETRIES + 1):
        send(sock, w, addr, p.TASK_RESULT, worker_id, task_id, attempt, result,
             note if retry == 0 else f"retransmit {retry}")
        end = time.time() + ACK_TIMEOUT
        while time.time() < end:
            msg = recv(sock, w, max(end - time.time(), 0.001))
            if msg is None:
                continue
            if msg[0] == p.ACK_RESULT and msg[2] == task_id:
                return True
            if msg[0] in (p.TASK_DISPATCH, p.STOP):
                pending.append(msg)                    # handle after this task
    return False


def main():
    addr = (sys.argv[1] if len(sys.argv) > 1 else SERVER_IP,
            int(sys.argv[2]) if len(sys.argv) > 2 else SERVER_PORT)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    tmp_f, tmp_w = open_log(f"worker_tmp_{os.getpid()}")   # id not known before join
    worker_id = join(sock, tmp_w, addr)
    tmp_f.close()
    os.replace(tmp_f.name, f"logs/worker_{worker_id}.csv")
    f = open(f"logs/worker_{worker_id}.csv", "a", newline="")
    w = csv.writer(f)
    print(f"joined as worker {worker_id}")

    results = {}        # task_id -> result payload, resend instead of recompute
    pending = []
    done = 0
    last = time.time()

    while True:
        msg = pending.pop(0) if pending else recv(sock, w, 0.5)
        if msg is None:
            if time.time() - last > IDLE_EXIT:
                print("server silent, exiting")
                break
            continue
        last = time.time()
        msg_type, _, task_id, attempt, payload = msg

        if msg_type == p.STOP:
            print("got STOP")
            break

        elif msg_type == p.HEARTBEAT:
            send(sock, w, addr, p.HEARTBEAT, worker_id, payload=payload)   # echo for rtt

        elif msg_type == p.TASK_DISPATCH:
            if task_id in results:
                note = "cached"                        # server resent a task we already did
            else:
                task = p.unpack_task(payload)
                if task is None:
                    continue
                found, n = compute(*task)
                results[task_id] = p.pack_result(found, n)
                done += 1
                note = f"found={found} n={n}"
            send_result(sock, w, addr, worker_id, task_id, attempt,
                        results[task_id], note, pending)

    print(f"worker {worker_id} done, computed {done} tasks")
    f.close()
    sock.close()


if __name__ == "__main__":
    main()
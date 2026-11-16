import socket
import hashlib
import time
import csv
import os
import sys

import protocol as p
from logger import open_log, log

SERVER_IP = "127.0.0.1"
SERVER_PORT = 9999
DIFFICULTY = 3
JOIN_RETRY = 1.0
ACK_TIMEOUT = 0.2
MAX_RETRIES = 5
IDLE_EXIT = 10.0
HB_EVERY = 0.5


def send(sock, w, addr, msg_type, worker_id, task_id=0, attempt=0, payload=b"", note=""):
    pkt = p.pack(msg_type, worker_id, task_id, attempt, payload)
    sock.sendto(pkt, addr)
    log(w, "SEND", msg_type, worker_id, task_id, attempt, len(pkt), note)


def recv(sock, w, timeout):
    sock.settimeout(timeout)
    try:
        data, _ = sock.recvfrom(2048)
    except (socket.timeout, ConnectionResetError):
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

        send(sock, w, addr, p.WORKER_JOIN, 0)
        msg = recv(sock, w, JOIN_RETRY)
        if msg and msg[0] == p.JOIN_ACK:

            return msg[1]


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
                pending.append(msg)
    return False


def main():
    addr = (sys.argv[1] if len(sys.argv) > 1 else SERVER_IP,
            int(sys.argv[2]) if len(sys.argv) > 2 else SERVER_PORT)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    tmp_f, tmp_w = open_log(f"worker_tmp_{os.getpid()}")
    worker_id = join(sock, tmp_w, addr)
    tmp_f.close()
    for _ in range(20):                                # onedrive may lock the file briefly
        try:
            os.replace(tmp_f.name, f"logs/worker_{worker_id}.csv")
            break
        except PermissionError:
            time.sleep(0.1)
    f = open(f"logs/worker_{worker_id}.csv", "a", newline="")
    w = csv.writer(f)
    print(f"joined as worker {worker_id}")

    results = {}
    pending = []
    done = 0
    last = time.time()
    last_hb = 0

    while True:
        if time.time() - last_hb > HB_EVERY:
            # server needs a heartbeat every ~1 s
            send(sock, w, addr, p.HEARTBEAT, worker_id)
            last_hb = time.time()
        msg = pending.pop(0) if pending else recv(sock, w, HB_EVERY)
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
            send(sock, w, addr, p.HEARTBEAT, worker_id,
                 payload=payload)

        elif msg_type == p.TASK_DISPATCH:
            if task_id in results:
                note = "cached"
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

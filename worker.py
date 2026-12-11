import argparse
import socket
import hashlib
import time
import os

import protocol as p
from logger import PacketLogger
from rto import RtoEstimator

SERVER_IP = "127.0.0.1"
SERVER_PORT = 9999
DIFFICULTY = 3
JOIN_RETRY = 1.0
JOIN_GIVE_UP = 30.0      
IDLE_EXIT = 10.0
HB_EVERY = 0.5

ACK_RTO_INITIAL = 0.5    
ACK_RTO_FLOOR = 0.1
ACK_RTO_CEILING = 2.0
MAX_RETRIES = 5          

MSG_NAMES = {
    p.WORKER_JOIN: "WORKER_JOIN", p.HEARTBEAT: "HEARTBEAT", p.TASK_DISPATCH: "TASK_DISPATCH",
    p.TASK_RESULT: "TASK_RESULT", p.ACK_RESULT: "ACK_RESULT", p.JOIN_ACK: "JOIN_ACK",
    p.STOP: "STOP",
}


def fmt_addr(addr):
    return f"{addr[0]}:{addr[1]}"


def send(sock, w, addr, msg_type, worker_id, task_id=0, attempt=0, payload=b"", note=""):
   
    packet = p.pack(msg_type, worker_id, task_id, attempt, payload)  #  Turn the message into bytes
    try:
        sock.sendto(packet, addr)
    except OSError as e:
        error_text = "sendto_error=" + type(e).__name__     
        if note == "":
            note = error_text                  
        else:
            note = note + " " + error_text    

    address_text = fmt_addr(addr)              # ("127.0.0.1", 9999) -> "127.0.0.1:9999"
    type_name = MSG_NAMES[msg_type]             # 3 -> "TASK_RESULT"
    w.log("SEND", address_text, type_name, worker_id, task_id, attempt, len(payload), note)


def recv(sock, w, timeout, server):
    sock.settimeout(timeout)
    try:
        data, addr = sock.recvfrom(2048)
    except (socket.timeout, OSError):   
        return None
    if addr != server:
        w.log("RECV_BAD", fmt_addr(addr), "?", "", "", "", len(data),
              "not from the server - ignored")
        return None
    msg = p.unpack(data)
    if msg is None:
        w.log("RECV_BAD", fmt_addr(addr), "?", "", "", "", len(data),
              "malformed/bad checksum - dropped")
        return None
    w.log("RECV", fmt_addr(addr), MSG_NAMES[msg[0]], msg[1], msg[2], msg[3], len(msg[4]))
    return msg


def compute(start, length):
    target = "000"                         
    for n in range(start, start + length):  
        text = str(n)                       # 886   -> "886"
        data = text.encode()                # "886" -> b"886"  (bytes)
        hash_result = hashlib.sha256(data).hexdigest()   # -> "000f21ac"

        if hash_result.startswith(target):  # does it start with "000"?
            return 1, n                     
    return 0, 0                          


def join(sock, w, addr):
    give_up = time.monotonic() + JOIN_GIVE_UP           # 30 s deadline

    while time.monotonic() < give_up:                   # Outer loop: one round per second
        send(sock, w, addr, p.WORKER_JOIN, 0)           #   ask once
        end = time.monotonic() + JOIN_RETRY             #   this round ends in 1 s

        while time.monotonic() < end:                   #   Inner loop: listen until the round ends
            time_left = max(end - time.monotonic(), 0.001)
            msg = recv(sock, w, time_left, addr)

            if msg and msg[0] == p.JOIN_ACK:
                return msg[1]                           #   id
            if msg and msg[0] == p.STOP:
                return None                             #     job already over
    return None                                         # 30 s passed, give up


class Unacked:
    
    def __init__(self, task_id, attempt, result, now, timeout, can_sample):
        self.task_id = task_id
        self.attempt = attempt
        self.result = result
        self.sent_at = now
        self.retries = 0
        self.deadline = now + timeout
        self.can_sample = can_sample    


def parse_args():
    ap = argparse.ArgumentParser(description="RJDAP compute node (worker)")
    ap.add_argument("server_ip", nargs="?", default=SERVER_IP)
    ap.add_argument("server_port", nargs="?", type=int, default=SERVER_PORT)
    ap.add_argument("--die-after", type=int, default=-1, metavar="N",
                    help="crash test: hard-exit when the task after N computed tasks "
                         "arrives, without answering it (-1 = never)")
    ap.add_argument("--log-dir", default="logs",
                    help="folder for worker_<id>.csv (default: logs)")
    return ap.parse_args()


def main():
    args = parse_args()
    # resolve names like "localhost" so we can compare it with recvfrom's address
    addr = (socket.gethostbyname(args.server_ip), args.server_port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    w = PacketLogger()                      # buffers rows until we know our id
    worker_id = join(sock, w, addr)
    if worker_id is None:
        print("could not join (no answer, or the run is already over), exiting")
        return
    w.open(os.path.join(args.log_dir, f"worker_{worker_id}.csv"))
    print(f"joined as worker {worker_id}")

    rto = RtoEstimator(ACK_RTO_INITIAL, floor=ACK_RTO_FLOOR, ceiling=ACK_RTO_CEILING)
    results = {}          # task_id -> packed result (cache: never compute a task twice)
    unacked = None        # result waiting for ACK_RESULT (one at a time, stop-and-wait)
    done = 0
    last_heard = time.monotonic()
    next_hb = 0.0

    # One loop, never blocks for long: heartbeats and retransmissions keep
    # running while we wait for packets.
    while True:
        now = time.monotonic()

        # 1) heartbeat
        if now >= next_hb:
            send(sock, w, addr, p.HEARTBEAT, worker_id)
            next_hb = now + HB_EVERY

        # 2) retransmit the result if its ACK timed out
        if unacked is not None and now >= unacked.deadline:
            if unacked.retries >= MAX_RETRIES:
                w.log("NOTE", fmt_addr(addr), "", worker_id, unacked.task_id, unacked.attempt,
                      "", f"gave up after {MAX_RETRIES} retries")
                unacked = None
            else:
                unacked.retries += 1
                unacked.can_sample = False
                send(sock, w, addr, p.TASK_RESULT, worker_id, unacked.task_id,
                     unacked.attempt, unacked.result, f"retransmit {unacked.retries}")
                unacked.deadline = now + rto.timeout_for(unacked.retries + 1)  # back-off

        # 3) wait for a packet, but not past the next heartbeat / retransmission
                if unacked is None:                          
                     wake = next_hb                           
                else:
                    wake = min(next_hb, unacked.deadline)    
        msg = recv(sock, w, max(wake - time.monotonic(), 0.001), addr)
        if msg is None:
            if time.monotonic() - last_heard > IDLE_EXIT:
                print("server silent, exiting")
                break
            continue
        now = time.monotonic()
        last_heard = now
        msg_type, _, task_id, attempt, payload = msg

        if msg_type == p.STOP:
            print("got STOP")
            break

        elif msg_type == p.ACK_RESULT:
            if unacked is not None and task_id == unacked.task_id:
                if unacked.can_sample:
                    rto.sample(now - unacked.sent_at)
                unacked = None

        elif msg_type == p.TASK_DISPATCH:
            # The server sends a worker its next task only after it has our last
            # result, so a dispatch for a different task is an implicit ACK.
            if unacked is not None and unacked.task_id != task_id:
                w.log("NOTE", fmt_addr(addr), "", worker_id, unacked.task_id, unacked.attempt,
                      "", f"implicit ACK (new dispatch of task {task_id})")
                unacked = None

            if task_id in results:
                note = "cached"             # re-dispatch: answer again, do not recompute
            else:
                if done == args.die_after:
                    # simulated crash: the task is assigned to us but never answered
                    print(f"worker {worker_id}: --die-after {args.die_after} reached, crashing")
                    w.log("NOTE", fmt_addr(addr), "", worker_id, task_id, attempt, "",
                          f"CRASH (--die-after {args.die_after})")
                    w.close()
                    os._exit(1)
                task = p.unpack_task(payload)
                if task is None:
                    continue
                found, n = compute(*task)
                results[task_id] = p.pack_result(found, n)
                done += 1
                note = f"found={found} n={n}"

            send(sock, w, addr, p.TASK_RESULT, worker_id, task_id, attempt,
                 results[task_id], note)
            now = time.monotonic()
            unacked = Unacked(task_id, attempt, results[task_id], now,
                              rto.timeout_for(1), can_sample=(note != "cached"))

    print(f"worker {worker_id} done, computed {done} tasks, ACK timeout {rto.rto * 1000:.0f} ms")
    w.close()
    sock.close()


if __name__ == "__main__":
    main()
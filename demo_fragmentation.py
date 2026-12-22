"""demo_fragmentation.py - show TDRP fragmentation and loss recovery on a real UDP socket.

A sender splits one big message (default 2000 bytes) into FRAGMENT packets and sends them to a
receiver on localhost. On the first try one fragment is deliberately dropped, so the message
cannot complete and no ACK comes back. When the ACK timer expires the sender resends the whole
message; the resent copy fills the gap, the receiver rebuilds the message and sends ACK_RESULT.
This is the same recovery TDRP uses for real tasks (see RFC, "5 Fragmentation").

Run:
    python demo_fragmentation.py                 # 2000-byte message, fragment 2 dropped once
    python demo_fragmentation.py --size 5000 --drop 0 3

Capture it for a pcap (in a second terminal, before running the demo):
    Linux:   sudo tcpdump -i lo -w frag_demo.pcap udp port 9100
    Windows: Wireshark, capture on "Adapter for loopback traffic capture", filter: udp.port == 9100
"""

import argparse
import socket
import struct
import threading
import time

import protocol as p

HOST = "127.0.0.1"
WORKER_ID, TASK_ID, ATTEMPT = 1, 7, 1     # header values copied into every fragment
ACK_TIMEOUT = 0.5                         # seconds the sender waits before resending


def describe(packet):
    """One readable line for a FRAGMENT packet: header fields + sub-header."""
    msg_type, worker_id, task_id, attempt, payload = p.unpack(packet)
    orig, index, count = struct.unpack(p.FRAG_HEADER_FMT, payload[:p.FRAG_HEADER_SIZE])
    return (f"{p.MSG_NAMES[msg_type]} worker={worker_id} task={task_id} attempt={attempt} | "
            f"orig={p.MSG_NAMES[orig]} index={index}/{count - 1} data={len(payload) - p.FRAG_HEADER_SIZE} B "
            f"| packet {len(packet)} B")


def receiver(sock, expected, done):
    r = p.Reassembler()
    while not done.is_set():
        try:
            data, addr = sock.recvfrom(4096)
        except socket.timeout:
            continue
        msg = p.unpack(data)
        if msg is None:
            print("  [receiver] bad packet dropped")
            continue
        msg_type, worker_id, task_id, attempt, payload = msg
        if msg_type != p.FRAGMENT:
            continue
        index = payload[1] if len(payload) >= 3 else "?"
        dup_before = r.duplicates
        whole = r.add(addr, worker_id, task_id, attempt, payload, time.monotonic())
        if r.duplicates > dup_before:
            print(f"  [receiver] fragment {index}: duplicate, ignored")
        elif whole is None:
            print(f"  [receiver] fragment {index}: stored, waiting for the rest")
        else:
            orig_type, data = whole
            ok = "matches" if data == expected else "DOES NOT match"
            print(f"  [receiver] fragment {index}: message complete -> {p.MSG_NAMES[orig_type]}, "
                  f"{len(data)} bytes, {ok} what was sent")
            sock.sendto(p.pack(p.ACK_RESULT, worker_id, task_id, attempt), addr)
            print("  [receiver] sent ACK_RESULT")
            done.set()


def main():
    ap = argparse.ArgumentParser(description="TDRP fragmentation + recovery demo over UDP.")
    ap.add_argument("--size", type=int, default=2000, help="message size in bytes")
    ap.add_argument("--drop", type=int, nargs="*", default=[2],
                    help="fragment indexes to drop on the first try (default: 2)")
    ap.add_argument("--port", type=int, default=9100, help="receiver UDP port")
    args = ap.parse_args()

    message = bytes(i % 256 for i in range(args.size))
    packets = p.split_payload(p.TASK_RESULT, WORKER_ID, TASK_ID, ATTEMPT, message)

    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind((HOST, args.port))
    rx.settimeout(0.1)
    done = threading.Event()
    t = threading.Thread(target=receiver, args=(rx, message, done), daemon=True)
    t.start()

    tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    tx.settimeout(ACK_TIMEOUT)
    print(f"Sending a {args.size}-byte TASK_RESULT as {len(packets)} FRAGMENT packets "
          f"to {HOST}:{args.port}\n")

    for send_try in range(1, 6):
        drop = set(args.drop) if send_try == 1 else set()
        print(f"Try {send_try}" + (f" (dropping fragment(s) {sorted(drop)} to simulate loss)" if drop else ""))
        for i, pkt in enumerate(packets):
            if i in drop:
                print(f"  [sender]   x {describe(pkt)}   <- LOST")
                continue
            tx.sendto(pkt, (HOST, args.port))
            print(f"  [sender]   > {describe(pkt)}")
            time.sleep(0.02)                      # small gap so the capture is easy to read
        try:
            data, _ = tx.recvfrom(4096)
            if p.unpack(data) and p.unpack(data)[0] == p.ACK_RESULT:
                print(f"  [sender]   < ACK_RESULT received: done after {send_try} tr{'y' if send_try == 1 else 'ies'}\n")
                break
        except socket.timeout:
            print(f"  [sender]   no ACK within {ACK_TIMEOUT} s -> resend the whole message\n")
    else:
        print("gave up after 5 tries")

    done.set()
    t.join(timeout=1)
    rx.close()
    tx.close()


if __name__ == "__main__":
    main()

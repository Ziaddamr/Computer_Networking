"""test_fragmentation.py - checks TDRP payload fragmentation (split_payload + Reassembler).

Run:  python test_fragmentation.py
Exit code 0 = all tests passed, 1 = a test failed.
No network is used: packets are passed straight from the sender to the reassembler,
with loss, reordering and duplication simulated in code (fixed seed, reproducible).
"""

import random
import struct
import sys

import protocol as p

SEED = 42
ADDR = ("127.0.0.1", 50000)        # pretend sender address


# ---------------------------------------------------------------- helpers

def make_data(size, seed=SEED):
    """Deterministic pseudo-random bytes, so every run uses the same data."""
    rng = random.Random(seed + size)
    return bytes(rng.randrange(256) for _ in range(size))


def send(payload, worker_id=2, task_id=5, attempt=1, orig_type=p.TASK_RESULT):
    """Split a payload and return the FRAGMENT packets as they would go on the wire."""
    return p.split_payload(orig_type, worker_id, task_id, attempt, payload)


def receive(r, packet, now):
    """What a receiver does with one packet: unpack the header, then reassemble."""
    msg = p.unpack(packet)
    if msg is None:                       # bad checksum / malformed -> dropped
        return None
    msg_type, worker_id, task_id, attempt, payload = msg
    assert msg_type == p.FRAGMENT
    return r.add(ADDR, worker_id, task_id, attempt, payload, now)


# ---------------------------------------------------------------- tests

def test_split_sizes():
    # payload size -> expected number of fragments
    cases = {0: 1, 1: 1, 509: 1, 510: 2, 2000: 4,
             p.MAX_FRAGMENTS * p.FRAG_DATA_MAX: p.MAX_FRAGMENTS}
    for size, expected in cases.items():
        packets = send(make_data(size))
        assert len(packets) == expected, f"{size} B -> {len(packets)} fragments, expected {expected}"
        for pkt in packets:
            assert len(pkt) <= p.HEADER_SIZE + p.MAX_PAYLOAD, f"packet too big: {len(pkt)} B"


def test_too_big_rejected():
    too_big = p.MAX_FRAGMENTS * p.FRAG_DATA_MAX + 1
    try:
        send(bytes(too_big))
    except ValueError:
        return
    raise AssertionError(f"{too_big} B payload was not rejected")


def test_fragment_header_fields():
    packets = send(make_data(1200), worker_id=7, task_id=321, attempt=2)
    for i, pkt in enumerate(packets):
        msg_type, worker_id, task_id, attempt, payload = p.unpack(pkt)
        orig_type, index, count = struct.unpack(p.FRAG_HEADER_FMT, payload[:p.FRAG_HEADER_SIZE])
        assert (msg_type, worker_id, task_id, attempt) == (p.FRAGMENT, 7, 321, 2)
        assert (orig_type, index, count) == (p.TASK_RESULT, i, len(packets))


def test_in_order():
    data = make_data(2000)
    r = p.Reassembler()
    results = [receive(r, pkt, 0.0) for pkt in send(data)]
    assert results[:-1] == [None] * (len(results) - 1), "completed too early"
    assert results[-1] == (p.TASK_RESULT, data), "wrong data rebuilt"
    assert r.rows == {}, "row not removed after completion"


def test_out_of_order_and_duplicates():
    data = make_data(2000)
    packets = send(data)                        # 4 fragments: 0,1,2,3
    r = p.Reassembler()
    result = None
    for i in [3, 1, 1, 0, 3, 2]:                # shuffled, with two duplicates
        result = receive(r, packets[i], 0.0) or result
    assert result == (p.TASK_RESULT, data)
    assert r.duplicates == 2, f"duplicates = {r.duplicates}, expected 2"


def test_lost_fragment_filled_by_retransmission():
    data = make_data(2000)
    packets = send(data)
    r = p.Reassembler()
    for i in [0, 1, 3]:                         # fragment 2 is lost
        assert receive(r, packets[i], 0.0) is None
    result = None
    for pkt in packets:                         # whole message resent 2 s later
        result = receive(r, pkt, 2.0) or result
    assert result == (p.TASK_RESULT, data), "retransmission did not complete the message"


def test_expiry():
    r = p.Reassembler()
    receive(r, send(make_data(2000))[0], 0.0)                  # unfinished message
    receive(r, send(make_data(600), task_id=9)[0], 6.0)        # 6 s later, another arrives
    assert r.expired == 1, f"expired = {r.expired}, expected 1"
    assert len(r.rows) == 1, "only the new message should be left"


def test_invalid_fragments_dropped():
    r = p.Reassembler()
    bad = [
        b"\x03",                                             # shorter than the sub-header
        struct.pack(p.FRAG_HEADER_FMT, p.TASK_RESULT, 5, 4),  # index >= count
        struct.pack(p.FRAG_HEADER_FMT, p.TASK_RESULT, 0, 0),  # count = 0
        struct.pack(p.FRAG_HEADER_FMT, p.FRAGMENT, 0, 2),     # fragment inside a fragment
        struct.pack(p.FRAG_HEADER_FMT, 15, 0, 2),             # unknown message type
    ]
    for payload in bad:
        assert r.add(ADDR, 2, 5, 1, payload, 0.0) is None
    # a fragment that disagrees with its message's count
    r.add(ADDR, 2, 5, 1, struct.pack(p.FRAG_HEADER_FMT, p.TASK_RESULT, 0, 4) + b"x", 0.0)
    r.add(ADDR, 2, 5, 1, struct.pack(p.FRAG_HEADER_FMT, p.TASK_RESULT, 1, 9) + b"x", 0.0)
    assert r.bad == len(bad) + 1, f"bad = {r.bad}, expected {len(bad) + 1}"


def test_corrupted_fragment_dropped_by_checksum():
    data = make_data(1200)
    packets = send(data)
    damaged = bytearray(packets[1])
    damaged[-1] ^= 0xFF                         # flip bits in the last byte
    r = p.Reassembler()
    assert receive(r, packets[0], 0.0) is None
    assert receive(r, bytes(damaged), 0.0) is None   # CRC fails, never reaches the reassembler
    assert receive(r, packets[2], 0.0) is None       # still waiting for fragment 1
    assert receive(r, packets[1], 0.5) == (p.TASK_RESULT, data)   # good copy completes it


def test_two_messages_kept_apart():
    a, b = make_data(2000), make_data(1200, seed=7)
    pa, pb = send(a, attempt=1), send(b, attempt=2)   # same worker and task, different attempt
    r = p.Reassembler()
    done = []
    for i in range(max(len(pa), len(pb))):
        for packets in (pa, pb):
            if i < len(packets):
                out = receive(r, packets[i], 0.0)
                if out:
                    done.append(out[1])
    assert sorted(done, key=len) == [b, a], "messages were mixed up"


def test_random_loss_simulation(loss=0.10, dup=0.05, messages=200):
    """Like netem 'loss 10%': random loss, duplication and reordering, with whole-message
    retransmission every 0.2 s until the message is rebuilt."""
    rng = random.Random(SEED)
    r = p.Reassembler()
    rounds_needed = []
    now = 0.0
    for task_id in range(messages):
        data = make_data(rng.randint(p.MAX_PAYLOAD + 1, 5000), seed=task_id)
        packets = send(data, task_id=task_id)
        result, rounds = None, 0
        while result is None:
            rounds += 1
            assert rounds <= 50, f"task {task_id} never completed"
            wire = [pkt for pkt in packets if rng.random() >= loss]          # loss
            wire += [pkt for pkt in wire if rng.random() < dup]              # duplication
            rng.shuffle(wire)                                                # reordering
            for pkt in wire:
                result = receive(r, pkt, now) or result
            now += 0.2                                                       # retransmit timer
        assert result == (p.TASK_RESULT, data), f"task {task_id} rebuilt wrong data"
        rounds_needed.append(rounds)
    # Late duplicates that arrive after their message completed open "ghost" rows that
    # can never finish. The hold-time expiry must clean them up: jump past it and send
    # one small final message, which triggers the cleanup step.
    ghosts = len(r.rows)
    final = make_data(10)
    now += p.FRAG_HOLD_TIME + 1
    assert receive(r, send(final, task_id=messages)[0], now) == (p.TASK_RESULT, final)
    assert r.rows == {}, f"{len(r.rows)} rows were never cleaned up"
    assert r.expired >= ghosts
    retries = sum(rounds_needed) - messages
    print(f"      {messages} messages, {loss:.0%} loss, {dup:.0%} duplication: "
          f"all rebuilt correctly; {retries} retransmissions "
          f"(max {max(rounds_needed)} sends for one message), "
          f"{r.duplicates} duplicate fragments ignored, "
          f"{ghosts} late-duplicate rows expired")


# ---------------------------------------------------------------- runner

TESTS = [
    test_split_sizes,
    test_too_big_rejected,
    test_fragment_header_fields,
    test_in_order,
    test_out_of_order_and_duplicates,
    test_lost_fragment_filled_by_retransmission,
    test_expiry,
    test_invalid_fragments_dropped,
    test_corrupted_fragment_dropped_by_checksum,
    test_two_messages_kept_apart,
    test_random_loss_simulation,
]


def main():
    failed = 0
    for test in TESTS:
        try:
            test()
            print(f"PASS  {test.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL  {test.__name__}: {e}")
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} tests passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
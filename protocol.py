import struct
import zlib

PROTOCOL_NAME = "TDRP"
PROTOCOL_VERSION = 1
FRAG_HEADER_FMT  = "!BBB"
FRAG_HEADER_SIZE = 3
FRAG_HOLD_TIME = 5.0
MAX_FRAGMENTS    = 255
MAGIC = 0xA7
MAX_PAYLOAD = 512
FRAG_DATA_MAX    = MAX_PAYLOAD - FRAG_HEADER_SIZE   # 509

WORKER_JOIN   = 0
HEARTBEAT     = 1
TASK_DISPATCH = 2
TASK_RESULT   = 3
ACK_RESULT    = 4
JOIN_ACK      = 5     
STOP          = 6    
FRAGMENT      = 7
MSG_NAMES = {
    WORKER_JOIN: "WORKER_JOIN", HEARTBEAT: "HEARTBEAT", TASK_DISPATCH: "TASK_DISPATCH",
    TASK_RESULT: "TASK_RESULT", ACK_RESULT: "ACK_RESULT", JOIN_ACK: "JOIN_ACK",
    STOP: "STOP",
    FRAGMENT: "FRAGMENT"
}
VALID_TYPES = set(MSG_NAMES)

# magic(1) ver+type(1) worker_id(1) task_id(2) attempt(1) length(2) crc32(4)
HEADER_FMT = "!BBBHBHI"
HEADER_SIZE = struct.calcsize(HEADER_FMT)       
CRC_OFFSET = HEADER_SIZE - 4                    


def pack(msg_type, worker_id, task_id, attempt, payload=b""):
    if msg_type not in VALID_TYPES:
        raise ValueError(f"invalid message type {msg_type}")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload too large: {len(payload)} > {MAX_PAYLOAD}")
    ver_type = (PROTOCOL_VERSION << 4) | msg_type
    head = struct.pack("!BBBHBH", MAGIC, ver_type, worker_id,
                       task_id, attempt, len(payload))
    crc = zlib.crc32(head + payload) & 0xFFFFFFFF     
    return head + struct.pack("!I", crc) + payload

def split_payload(orig_type, worker_id, task_id, attempt, payload):
    limit = MAX_FRAGMENTS * FRAG_DATA_MAX
    if len(payload) > limit:
        raise ValueError(f"payload too large to fragment: {len(payload)} > {limit}")    # too big

    chunks = [payload[i:i + FRAG_DATA_MAX]
              for i in range(0, len(payload), FRAG_DATA_MAX)]   # cut into 509-byte pieces
    if not chunks:              
        chunks = [b""]                                       # empty -> 1 empty fragment

    count = len(chunks)
    packets = []
    for index, chunk in enumerate(chunks): #enumerate keeps the order of the chuks also
        sub_header = struct.pack(FRAG_HEADER_FMT, orig_type, index, count)
        packets.append(pack(FRAGMENT, worker_id, task_id, attempt, sub_header + chunk))
    return packets


class Reassembler:
    
    def __init__(self, hold_time=FRAG_HOLD_TIME):
        self.hold_time = hold_time
        self.rows = {}          # key -> {"orig_type", "count", "pieces", "last_seen"}
        self.duplicates = 0     # fragments received twice
        self.bad = 0            # invalid fragments dropped
        self.expired = 0        # unfinished messages thrown away

    def add(self, addr, worker_id, task_id, attempt, payload, now):
        # 1. throw out folders with no new page for 5 s
        old = [k for k, row in self.rows.items()
               if now - row["last_seen"] > self.hold_time]
        for k in old:
            del self.rows[k]
            self.expired += 1

        # 2. too short to hold a sub-header
        if len(payload) < FRAG_HEADER_SIZE:
            self.bad += 1
            return None

        # 3. read the sub-header
        orig_type, index, count = struct.unpack(FRAG_HEADER_FMT,
                                                payload[:FRAG_HEADER_SIZE])
        chunk = payload[FRAG_HEADER_SIZE:]

        # 4. values that can't be right
        if count == 0 or index >= count or orig_type == FRAGMENT \
                or orig_type not in VALID_TYPES:
            self.bad += 1
            return None

        # 5. find this message's row, or start a new one
        key = (addr, worker_id, task_id, attempt)
        row = self.rows.get(key)
        if row is None:
            row = {"orig_type": orig_type, "count": count,
                   "pieces": {}, "last_seen": now}
            self.rows[key] = row

        # 6. must agree with the fragments we already have
        elif row["count"] != count or row["orig_type"] != orig_type:
            self.bad += 1
            return None

        # 7. already have this piece
        if index in row["pieces"]:
            self.duplicates += 1
            return None

        # 8. store it
        row["pieces"][index] = chunk
        row["last_seen"] = now

        # 9. complete? join the pieces in order and hand the message back
        if len(row["pieces"]) == count:
            del self.rows[key]
            data = b"".join(row["pieces"][i] for i in range(count))
            return orig_type, data
        return None
 



def unpack(data):
    if len(data) < HEADER_SIZE:
        return None
    magic, ver_type, worker_id, task_id, attempt, plen, crc = struct.unpack(
        HEADER_FMT, data[:HEADER_SIZE])
    if magic != MAGIC:
        return None
    version, msg_type = ver_type >> 4, ver_type & 0x0F
    if version != PROTOCOL_VERSION or msg_type not in VALID_TYPES:
        return None
    if plen > MAX_PAYLOAD or len(data) != HEADER_SIZE + plen:
        return None
    payload = data[HEADER_SIZE:]
    if zlib.crc32(data[:CRC_OFFSET] + payload) & 0xFFFFFFFF != crc:
        return None
    return msg_type, worker_id, task_id, attempt, payload


def pack_task(start, length):
    return struct.pack("!II", start, length)  #server packs to worker

def unpack_task(payload):
    if len(payload) != 8:
        return None
    return struct.unpack("!II", payload) # worker receives from server (start, length)

def pack_result(found, found_number):
    return struct.pack("!BI", found, found_number)  #worker sends to server (found, found_number)

def unpack_result(payload):
    if len(payload) != 5:
        return None
    return struct.unpack("!BI", payload)  # server receives from worker (found, found_number)



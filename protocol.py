import struct
import zlib

PROTOCOL_NAME = "TDRP"
PROTOCOL_VERSION = 1
MAGIC = 0xA7
MAX_PAYLOAD = 512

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

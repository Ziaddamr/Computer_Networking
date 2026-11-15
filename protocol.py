import struct
import zlib

PROTOCOL_NAME = "TDRP"
PROTOCOL_VERSION = 1

# Message types
WORKER_JOIN   = 0
HEARTBEAT     = 1
TASK_DISPATCH = 2
TASK_RESULT   = 3
ACK_RESULT    = 4

# version+type (1 byte), worker_id (1), task_id (2), attempt (1), length (2), crc32 (4)
HEADER_FMT = "!BBHBHI"
HEADER_SIZE = struct.calcsize(HEADER_FMT)   

def pack(msg_type, worker_id, task_id, attempt, payload=b""):
    ver_type = (PROTOCOL_VERSION << 4) | msg_type
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    return struct.pack(HEADER_FMT, ver_type, worker_id, task_id,
                       attempt, len(payload), crc) + payload

def unpack(data):
    if len(data) < HEADER_SIZE:
        return None                     
    ver_type, worker_id, task_id, attempt, plen, crc = struct.unpack(HEADER_FMT, data[:HEADER_SIZE])
    version, msg_type = ver_type >> 4, ver_type & 0x0F
    if version != PROTOCOL_VERSION:
        return None                      
    payload = data[HEADER_SIZE:HEADER_SIZE + plen]
    if len(payload) != plen or zlib.crc32(payload) & 0xFFFFFFFF != crc:
        return None                      
    return msg_type, worker_id, task_id, attempt, payload


def pack_task(start, length):
    return struct.pack("!II", start, length)    #server packs to worker

def unpack_task(payload):
    return struct.unpack("!II", payload)        # worker receives from server (start, length)


def pack_result(found, found_number):
    return struct.pack("!BI", found, found_number)     #worker sends to server (found, found_number)


def unpack_result(payload):
    return struct.unpack("!BI", payload)        # server receives from worker (found, found_number)



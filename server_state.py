"""server_state.py - data held by the Command Hub (tasks, workers, counters)."""

from dataclasses import dataclass, field


class Task:
    def __init__(self, task_id, start, length):
        self.id = task_id
        self.start = start
        self.length = length
        self.attempts = 0            # TASK_DISPATCH packets sent for this task
        self.last_worker = None      # worker id of the most recent dispatch
        self.done = False
        self.first_dispatch = None
        self.sent = {}               # attempt number -> (dispatch time, worker id)
        self.completed_at = None
        self.completed_by = None
        self.found = None
        self.number = None
        self.dup_results = 0
        self.reassigned = False


class Worker:
    def __init__(self, worker_id, addr, now):
        self.id = worker_id
        self.addr = addr
        self.last_seen = now
        self.alive = True
        self.inflight = {}           # task_id -> [Task, dispatched_at, deadline] (up to --window)
        self.busy_since = None       # set while the worker has at least one task in flight
        self.idle_since = None       # None until the run starts / while dead
        self.idle_total = 0.0
        self.busy_total = 0.0
        self.consec_timeouts = 0
        self.tasks_done = 0


@dataclass
class Metrics:
    reassigned_tasks: set = field(default_factory=set)  # unique tasks sent to a 2nd+ worker
    reassign_events: int = 0
    dispatch_retransmits: int = 0    # re-dispatch to the SAME worker
    task_timeouts: int = 0
    dup_results_dropped: int = 0
    bad_packets: int = 0
    pkts_sent: int = 0
    pkts_recv: int = 0

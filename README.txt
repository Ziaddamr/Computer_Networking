TDRP - Task Dispatch & Result Protocol (CSE361 Project 2: RJDAP, Phase 2)
=========================================================================

Demo video: <PASTE VIDEO LINK HERE>
(access: anyone with the link can view)

TDRP is our UDP protocol for sending computing tasks from one server (Command
Hub) to a pool of workers and collecting the results exactly once, even when
packets are lost, delayed or duplicated, or a worker crashes. The full
specification is in "TDRP RFC.pdf".


1. Requirements
---------------
- Python 3.8 or newer. The protocol, server and workers use only the Python
  standard library.
- matplotlib, only for the graphs of plot_results.py (pip install matplotlib,
  or on Ubuntu: sudo apt install python3-matplotlib). Tables work without it.
- For the network experiments: Linux with root (sudo), iproute2 (ip, tc with
  netem) and tcpdump. On Ubuntu: sudo apt install iproute2 tcpdump
- Tested on: Linux (WSL2, Ubuntu 26.04, kernel 6.18, Python 3.14,
  iproute2 6.19) for all experiments; Windows for the baseline, the tests
  and the demo.


2. Files
--------
protocol.py            header format (12 bytes, struct "!BBBHBHI"), message
                       types, pack/unpack, payload helpers, fragmentation
                       (split_payload, Reassembler)
server.py              Command Hub: registers workers, dispatches tasks, ACKs
                       results, adaptive timeouts, reassignment
server_state.py        task / worker / metrics state used by the server
server_report.py       writes server_summary.csv, server_tasks_*.csv,
                       server_workers_*.csv at the end of a run
rto.py                 adaptive timeout (Jacobson/Karels, as in RFC 6298)
worker.py              compute node: joins, sends heartbeats, computes tasks,
                       returns results, resends them until ACKed
logger.py              CSV packet logging used by server and worker
run_baseline.py / .sh  runs the Baseline (LAN) scenario on localhost
run_experiments.sh     runs every test scenario with real netem (Linux)
netem_setup.sh         builds the test network (2 namespaces + veth pair) and
                       applies / removes netem
analyze_logs.py        metrics + PASS/FAIL for one run folder
plot_results.py        min / median / max tables and graphs over all runs
test_fragmentation.py  tests for split_payload and Reassembler (11 tests)
demo_fragmentation.py  fragmentation + loss recovery over a real UDP socket
results/               one folder per experiment run (see section 5)
plots/                 tables and graphs made by plot_results.py
TDRP RFC.pdf           protocol specification (Mini-RFC)


3. Quick start: Baseline on localhost
-------------------------------------
Windows:   python run_baseline.py
Linux:     bash run_baseline.sh   (or: python3 run_baseline.py)

This starts 1 server and 4 workers on localhost (UDP port 9999), runs 1000
tasks and prints PASS/FAIL. Expected:

    tasks_completed        1000
    duplicate_executions   0
    BASELINE PASS

Run by hand (separate terminals):

    python server.py --host 127.0.0.1
    python worker.py                          (4 times, one per terminal)
    python worker.py <server_ip> <port>       (worker on another machine)

Useful server options: --tasks N, --window N (tasks in flight per worker,
default 2), --timeout S (minimum timeout, default 0.2), --max-rto S (default
2.0), --worker-timeout S (silence before a worker is dead, default 3.0),
--label NAME and --out-dir DIR (where the CSV reports go).
Worker option: --die-after N (crash test: exit without answering the task
after N computed tasks). Run "python server.py -h" for all options.


4. Network experiments (Linux, needs root)
------------------------------------------
One command runs a scenario set, 5 runs each (seeds 42-46), 1000 tasks:

    sudo bash run_experiments.sh             the 4 required scenarios
    sudo bash run_experiments.sh sweep       loss 0 / 5 / 10 / 15 / 20 %
    sudo bash run_experiments.sh delays      delay 50 / 100 / 150 ms
    sudo bash run_experiments.sh all         everything (45 runs, about 10 min)
    sudo bash run_experiments.sh loss10      one scenario
    sudo RUNS=1 TASKS=200 bash run_experiments.sh loss10 delay150   quick check

("bash ..." works whether or not the scripts are marked executable, e.g. in
WSL from the Windows folder /mnt/c/... or after a clone made on Windows.)

Test network: the server runs in namespace tdrp_srv (10.77.0.1, veth_srv),
the 4 workers in namespace tdrp_wrk (10.77.0.2, veth_wrk), joined by a veth
pair. netem on veth_srv affects only server -> worker packets, so the delay
scenario delays only the server's outbound traffic.

netem command list (S = the run's seed; every run saves its exact commands
in netem.txt):

  Baseline      none
  Worker crash  none; worker 1 is started with --die-after 100
  Loss N %      ip netns exec tdrp_srv tc qdisc add dev veth_srv root netem loss N% seed S
                ip netns exec tdrp_wrk tc qdisc add dev veth_wrk root netem loss N% seed S
  Delay N ms    ip netns exec tdrp_srv tc qdisc add dev veth_srv root netem delay Nms seed S
  Remove        ip netns exec tdrp_srv tc qdisc del dev veth_srv root
                ip netns exec tdrp_wrk tc qdisc del dev veth_wrk root

The same by hand:

    sudo bash netem_setup.sh up                       create the test network
    sudo bash netem_setup.sh apply srv delay 150ms    server -> workers
    sudo bash netem_setup.sh apply both loss 10%      both directions
    sudo bash netem_setup.sh status                   show addresses and qdiscs
    sudo bash netem_setup.sh clear                    remove netem
    sudo bash netem_setup.sh down                     remove the test network

Windows has no tc netem; Clumsy can add loss and delay for development, but
all reported results use Linux tc netem.

Settings (environment variables): RUNS=5 TASKS=1000 SEED0=42 PCAPS=2
DIE_AFTER=TASKS/10. NETEM_DRY=1 skips tc (for machines without netem) and
saves to results_dry/ so it can never be mixed up with real results.


5. Output of a run
------------------
results/<scenario>_<YYYYMMDD_HHMMSS>_seed<N>/
    server_summary.csv          totals: completion time, reassigned tasks,
                                duplicate results dropped, timeouts, ...
    server_tasks_<label>.csv    one row per task (attempts, worker, latency)
    server_workers_<label>.csv  one row per worker (tasks, idle_ms, busy_ms)
    server_packets_<label>.csv  every packet the server sent / received
    worker_<id>.csv             every packet each worker sent / received
    netem.txt                   exact tc command(s) used, or "none"
    run_info.txt                seed, date, git commit, kernel, OS, Python, tc
    analysis.txt                PASS/FAIL from analyze_logs.py
    capture.pcap                tcpdump on veth_srv (first 2 runs of each
                                scenario)

Packet log columns: t_rel_s, epoch_s, direction (SEND / RECV / RECV_BAD /
NOTE), peer, msg_type, worker_id, task_id, attempt, payload_len, note.

Check one run:        python analyze_logs.py <run folder> 1000 --scenario loss
Tables and graphs:    python plot_results.py results --out plots

plots/ then holds summary_table.md / .csv (median and min-max over the runs
of each scenario), runs.csv (one row per run), loss_vs_<metric>.png,
delay_vs_<metric>.png and scenarios.png.


6. Results (45 runs, 9 scenarios x 5 seeds, 1000 tasks, real netem)
-------------------------------------------------------------------
All 45 runs completed 1000/1000 tasks, no result was counted twice, and
every run passed its acceptance criterion. Median (min - max):

  Scenario      Completion (s)          Reassigned    Duplicates dropped
  Baseline       2.29 ( 2.09 -  2.78)    0             0 (0 - 5)
  Worker crash   2.11 ( 2.01 -  2.72)    4 (4 - 5)     0
  Loss 5 %       4.33 ( 3.80 -  5.75)   31 (26 - 36)   52 (45 - 61)
  Loss 10 %      9.43 ( 8.37 -  9.98)   43 (32 - 47)  105 (97 - 113)
  Loss 15 %     16.92 (12.41 - 17.65)   46 (45 - 58)  178 (162 - 181)
  Loss 20 %     26.79 (24.72 - 32.46)   49 (45 - 62)  240 (224 - 262)
  Delay 50 ms    6.87 ( 6.85 -  6.94)    0             0
  Delay 100 ms  13.22 (13.20 - 13.41)    0            15 (8 - 25)
  Delay 150 ms  19.49 (19.45 - 19.73)    0            16 (14 - 20)

Full tables and graphs: plots/. Discussion: "TDRP RFC.pdf", sections
"Experimental Evaluation Plan" and "Example Use Case Walkthrough".


7. Fragmentation test and demo
------------------------------
    python test_fragmentation.py     11 tests, expected "11/11 tests passed"
    python demo_fragmentation.py     sends a 2000-byte message as 4 FRAGMENT
                                     packets, drops one, and shows the
                                     resend filling the gap

To capture the demo (start this first, in a second terminal):
    Linux:    sudo tcpdump -i lo -w frag_demo.pcap udp port 9100
    Windows:  Wireshark -> "Adapter for loopback traffic capture",
              filter: udp.port == 9100


8. Packet capture of the baseline
---------------------------------
    Linux:    sudo tcpdump -i lo -w baseline.pcap udp port 9999
    Windows:  Wireshark -> "Adapter for loopback traffic capture",
              filter: udp.port == 9999
Start the capture, then run the baseline in another terminal.
run_experiments.sh captures its runs automatically (capture.pcap).

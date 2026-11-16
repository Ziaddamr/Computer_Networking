TDRP - Task Dispatch & Result Protocol (CSE361 Project 2: RJDAP, Phase 1)
=========================================================================
 
Demo video (5 min): <PASTE VIDEO LINK HERE>
(access: anyone with the link can view)
 
 
1. Requirements
---------------
- Python 3.8 or newer
- No external libraries (only the Python standard library)
- Tested on: Windows <version> and Linux/WSL <version>   <- fill in after testing
 
 
2. Files
--------
protocol.py       header format, pack/unpack, message types
server.py         Command Hub: registers workers, dispatches tasks, ACKs results
worker.py         compute node: joins, computes tasks, returns results
logger.py         CSV packet logging used by server and worker
run_baseline.py   runs the Baseline (LAN) scenario automatically
run_baseline.sh   same, for Linux (calls run_baseline.py)
analyze_logs.py   computes metrics from the logs and prints PASS/FAIL
logs/             raw packet logs of the latest run
results/          one folder per baseline run (logs + summary.csv + pcap)
 
 
3. Run the Baseline test (automatic)
------------------------------------
Windows:   python run_baseline.py
Linux:     ./run_baseline.sh      (or: python3 run_baseline.py)
 
This starts 1 server and 4 workers on localhost (UDP port 9999), runs 1000
tasks, then prints a summary. Expected result:
 
    tasks_completed        1000
    duplicate_executions   0
    BASELINE PASS
 
Output is saved in results/baseline_<date>_<time>_seed42/
 
 
4. Run manually (separate terminals)
------------------------------------
python server.py
python worker.py                      (run 4 times, one per terminal)
python worker.py <server_ip> <port>   (worker on another machine)
 
Then analyze the logs:
python analyze_logs.py logs
 
 
5. Logs
-------
Every packet sent/received is logged as CSV:
time_ms, dir, type, worker_id, task_id, attempt, bytes, note
logs/server.csv and logs/worker_<id>.csv
 
 
6. Packet capture
-----------------
Linux:    sudo tcpdump -i lo -w results/baseline_run1.pcap udp port 9000
Windows:  Wireshark -> "Adapter for loopback traffic capture",
          filter: udp.port == 9000
Start the capture, then run the baseline in another terminal.
 
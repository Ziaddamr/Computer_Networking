#!/usr/bin/env bash
# run_experiments.sh - run the TDRP test scenarios with real netem (Linux, needs root).
#
# Every run: 1 server + 4 workers in two network namespaces (see netem_setup.sh), its own folder
#   results/<scenario>_<YYYYMMDD_HHMMSS>_seed<N>/
#     server_summary.csv, server_tasks_<label>.csv, server_workers_<label>.csv   (server.py --out-dir)
#     server_packets_*.csv, worker_*.csv                                         (packet logs)
#     netem.txt      exact tc command(s) used, or "none"   (read by plot_results.py)
#     run_info.txt   everything needed to repeat the run (seed, git commit, OS, Python, ...)
#     analysis.txt   PASS/FAIL from analyze_logs.py
#     capture.pcap   tcpdump on the server side (first $PCAPS runs of each scenario)
# At the end it runs plot_results.py -> plots/ (tables + graphs).
#
# Usage:
#   sudo ./run_experiments.sh                       the 4 required scenarios x 5 runs
#   sudo ./run_experiments.sh loss10 delay150       chosen scenarios
#   sudo ./run_experiments.sh sweep                 loss sweep: baseline loss5 loss10 loss15 loss20
#   sudo ./run_experiments.sh delays                delay sweep: delay50 delay100 delay150
#   sudo ./run_experiments.sh all                   everything above
#   sudo RUNS=2 TASKS=200 ./run_experiments.sh      quick check
#
# Scenarios (from the project description):
#   baseline   no netem
#   crash      worker 1 started with --die-after $DIE_AFTER: it exits abruptly holding a task
#   lossN      netem loss N% on BOTH directions (results and ACKs can both be lost)
#   delayN     netem delay Nms on server -> workers only ("server outbound")
#
# Settings (environment variables): RUNS=5 TASKS=1000 SEED0=42 PCAPS=2 DIE_AFTER=TASKS/10
#   NETEM_DRY=1  skip tc (machines without netem): loss/delay runs are then NOT impaired and are
#                saved under results_dry/ so they can never be mixed up with real results.

set -uo pipefail
cd "$(dirname "$0")" || exit 1

RUNS=${RUNS:-5}
TASKS=${TASKS:-1000}
SEED0=${SEED0:-42}
PCAPS=${PCAPS:-2}
DIE_AFTER=${DIE_AFTER:-$((TASKS / 10))}   # worker 1 crashes after a tenth of the tasks
PY=${PYTHON:-python3}
PORT=9999
WORKERS=4
NS_SRV=tdrp_srv; NS_WRK=tdrp_wrk; IP_SRV=10.77.0.1; DEV_SRV=veth_srv
OUT=results
[[ "${NETEM_DRY:-0}" == "1" ]] && OUT=results_dry

if [[ $EUID -ne 0 ]]; then echo "run as root: sudo $0 $*" >&2; exit 1; fi

REQUIRED="baseline crash loss10 delay150"
SWEEP="baseline loss5 loss10 loss15 loss20"
DELAYS="delay50 delay100 delay150"
args=("$@"); [[ ${#args[@]} -eq 0 ]] && args=(required)
scenarios=()
for a in "${args[@]}"; do
    case "$a" in
        required) scenarios+=($REQUIRED) ;;
        sweep)    scenarios+=($SWEEP) ;;
        delays)   scenarios+=($DELAYS) ;;
        all)      scenarios+=($REQUIRED $SWEEP $DELAYS) ;;
        baseline|crash|loss[0-9]*|delay[0-9]*) scenarios+=("$a") ;;
        *) echo "unknown scenario: $a" >&2; exit 1 ;;
    esac
done
# drop repeats, keep order
mapfile -t scenarios < <(printf '%s\n' "${scenarios[@]}" | awk '!seen[$0]++')

has_seed_option=""   # set on first netem use: does this tc accept "seed N"?

# netem_for <scenario> <seed>: apply netem, print the command(s) for netem.txt
netem_for() {
    local sc=$1 seed=$2 where args
    case "$sc" in
        baseline|crash) echo "none"; return ;;
        loss*)  where=both; args="loss ${sc#loss}%" ;;
        delay*) where=srv;  args="delay ${sc#delay}ms" ;;
    esac
    if [[ -z "$has_seed_option" ]]; then
        if NETEM_DRY=0 bash ./netem_setup.sh apply srv loss 0% seed 1 >/dev/null 2>&1; then
            has_seed_option=yes
        else
            has_seed_option=no
        fi
        bash ./netem_setup.sh clear >/dev/null
    fi
    [[ "$has_seed_option" == "yes" ]] && args="$args seed $seed"
    bash ./netem_setup.sh apply "$where" $args | grep '^ip netns'
}

bash ./netem_setup.sh up >/dev/null || { echo "could not create namespaces" >&2; exit 1; }
trap 'bash ./netem_setup.sh clear >/dev/null 2>&1; bash ./netem_setup.sh down >/dev/null 2>&1' EXIT

commit=$(git rev-parse --short HEAD 2>/dev/null || echo unknown)
echo "TDRP experiments: ${scenarios[*]} | $RUNS run(s) each, $TASKS tasks, commit $commit"
[[ "$OUT" == results_dry ]] && echo "NETEM_DRY=1: netem NOT applied, output goes to $OUT/"
mkdir -p "$OUT"
failures=0

for sc in "${scenarios[@]}"; do
    for ((r = 0; r < RUNS; r++)); do
        seed=$((SEED0 + r))
        run="$OUT/${sc}_$(date +%Y%m%d_%H%M%S)_seed${seed}"
        mkdir -p "$run"

        # 1. network conditions
        bash ./netem_setup.sh clear >/dev/null
        netem=$(netem_for "$sc" "$seed") || { echo "netem failed for $sc" >&2; exit 1; }
        if [[ "$OUT" == results_dry && "$netem" != none ]]; then
            echo "dry-run (not applied)" > "$run/netem.txt"
        else
            echo "$netem" > "$run/netem.txt"
        fi

        # 2. packet capture on the server side
        tcpdump_pid=""
        if (( r < PCAPS )); then
            ip netns exec "$NS_SRV" tcpdump -i "$DEV_SRV" -U -w "$run/capture.pcap" "udp port $PORT" \
                >/dev/null 2>&1 &
            tcpdump_pid=$!
            sleep 0.5
        fi

        # 3. server, then 4 workers
        start=$(date +%s.%N)
        ip netns exec "$NS_SRV" "$PY" server.py --host "$IP_SRV" --port "$PORT" --tasks "$TASKS" \
            --label "$sc" --out-dir "$run" --log-dir "$run" --max-runtime 600 \
            > "$run/server_stdout.txt" 2>&1 &
        server_pid=$!
        sleep 0.5
        worker_pids=()
        for ((w = 1; w <= WORKERS; w++)); do
            extra=()
            [[ "$sc" == crash && $w -eq 1 ]] && extra=(--die-after "$DIE_AFTER")
            ip netns exec "$NS_WRK" "$PY" worker.py "$IP_SRV" "$PORT" --log-dir "$run" "${extra[@]}" \
                > "$run/worker${w}_stdout.txt" 2>&1 &
            worker_pids+=($!)
        done

        # 4. wait for the server to finish, then clean up
        wait "$server_pid"
        sleep 0.5
        kill "${worker_pids[@]}" 2>/dev/null
        wait "${worker_pids[@]}" 2>/dev/null
        if [[ -n "$tcpdump_pid" ]]; then kill -INT "$tcpdump_pid"; wait "$tcpdump_pid" 2>/dev/null; fi
        bash ./netem_setup.sh clear >/dev/null
        took=$(awk -v a="$start" -v b="$(date +%s.%N)" 'BEGIN{print b - a}')

        # 5. record how to repeat it, and check the result
        {
            echo "scenario:    $sc"
            echo "seed:        $seed"
            echo "date:        $(date -Iseconds)"
            echo "git commit:  $commit"
            echo "tasks:       $TASKS, workers: $WORKERS"
            [[ "$sc" == crash ]] && echo "crash:       worker 1 started with --die-after $DIE_AFTER"
            echo "netem:"; echo "$netem" | sed 's/^/  /'
            [[ "$OUT" == results_dry ]] && echo "NOTE: NETEM_DRY=1, netem was NOT applied"
            echo "kernel:      $(uname -r)"
            echo "os:          $(. /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-unknown}")"
            echo "python:      $("$PY" --version 2>&1)"
            echo "tc:          $(tc -V 2>&1 | head -1)"
        } > "$run/run_info.txt"
        "$PY" analyze_logs.py "$run" "$TASKS" --scenario "${sc%%[0-9]*}" > "$run/analysis.txt" 2>&1
        verdict=$([[ $? -eq 0 ]] && echo PASS || echo FAIL)
        [[ $verdict == FAIL ]] && failures=$((failures + 1))
        done_tasks=$(tail -1 "$run/server_summary.csv" 2>/dev/null | cut -d, -f4)
        printf '%-42s %5.1f s  tasks %s/%s  %s%s\n' "$(basename "$run")" "$took" "${done_tasks:-?}" \
            "$TASKS" "$verdict" "${tcpdump_pid:+  (pcap)}"
    done
done

# files were created by root: give them back to the user who ran sudo
[[ -n "${SUDO_USER:-}" ]] && chown -R "$SUDO_USER": "$OUT"

echo
"$PY" plot_results.py "$OUT" --out "plots${OUT#results}" || true
[[ -n "${SUDO_USER:-}" && -d "plots${OUT#results}" ]] && chown -R "$SUDO_USER": "plots${OUT#results}"
echo
echo "$failures run(s) FAILED"
exit $(( failures > 0 ))

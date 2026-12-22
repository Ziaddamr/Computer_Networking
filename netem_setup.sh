#!/usr/bin/env bash
# netem_setup.sh - test network for TDRP experiments (Linux, needs root).
#
# Builds two network namespaces joined by a virtual cable (veth pair):
#
#     tdrp_srv (server)  10.77.0.1  veth_srv  <==========>  veth_wrk  10.77.0.2  tdrp_wrk (4 workers)
#
# netem on veth_srv affects packets leaving the SERVER (server -> workers);
# netem on veth_wrk affects packets leaving the WORKERS (workers -> server).
# That is how "delay 150ms (server outbound)" hits only one direction, which netem on lo cannot do.
#
# Usage:
#   sudo ./netem_setup.sh up                        create namespaces + veth pair
#   sudo ./netem_setup.sh down                      remove them
#   sudo ./netem_setup.sh apply srv  delay 150ms    netem on server -> workers
#   sudo ./netem_setup.sh apply wrk  loss 10%       netem on workers -> server
#   sudo ./netem_setup.sh apply both loss 10%       netem in both directions
#   sudo ./netem_setup.sh clear                     remove netem from both ends
#   sudo ./netem_setup.sh status                    show namespaces, addresses and qdiscs
#
# Set NETEM_DRY=1 to print the tc commands without running them (for machines without netem).

set -euo pipefail

NS_SRV=tdrp_srv
NS_WRK=tdrp_wrk
DEV_SRV=veth_srv
DEV_WRK=veth_wrk
IP_SRV=10.77.0.1
IP_WRK=10.77.0.2

need_root() {
    if [[ $EUID -ne 0 ]]; then echo "run as root: sudo $0 $*" >&2; exit 1; fi
}

up() {
    down 2>/dev/null || true
    ip netns add "$NS_SRV"
    ip netns add "$NS_WRK"
    ip link add "$DEV_SRV" type veth peer name "$DEV_WRK"
    ip link set "$DEV_SRV" netns "$NS_SRV"
    ip link set "$DEV_WRK" netns "$NS_WRK"
    ip -n "$NS_SRV" addr add "$IP_SRV/24" dev "$DEV_SRV"
    ip -n "$NS_WRK" addr add "$IP_WRK/24" dev "$DEV_WRK"
    for ns in "$NS_SRV" "$NS_WRK"; do ip -n "$ns" link set lo up; done
    ip -n "$NS_SRV" link set "$DEV_SRV" up
    ip -n "$NS_WRK" link set "$DEV_WRK" up
    echo "up: $NS_SRV ($IP_SRV) <-> $NS_WRK ($IP_WRK)"
}

down() {
    ip netns del "$NS_SRV" 2>/dev/null || true     # deleting a namespace also deletes its veth end
    ip netns del "$NS_WRK" 2>/dev/null || true
}

# tc_cmd <ns> <dev> <netem args...>: print the command, then run it unless NETEM_DRY=1
tc_cmd() {
    local ns=$1 dev=$2; shift 2
    echo "ip netns exec $ns tc qdisc add dev $dev root netem $*"
    if [[ "${NETEM_DRY:-0}" != "1" ]]; then
        ip netns exec "$ns" tc qdisc add dev "$dev" root netem "$@"
    fi
}

apply() {
    local where=$1; shift
    clear >/dev/null
    case "$where" in
        srv)  tc_cmd "$NS_SRV" "$DEV_SRV" "$@" ;;
        wrk)  tc_cmd "$NS_WRK" "$DEV_WRK" "$@" ;;
        both) tc_cmd "$NS_SRV" "$DEV_SRV" "$@"; tc_cmd "$NS_WRK" "$DEV_WRK" "$@" ;;
        *)    echo "apply: first argument must be srv, wrk or both" >&2; exit 1 ;;
    esac
}

clear() {
    ip netns exec "$NS_SRV" tc qdisc del dev "$DEV_SRV" root 2>/dev/null || true
    ip netns exec "$NS_WRK" tc qdisc del dev "$DEV_WRK" root 2>/dev/null || true
    echo "netem cleared"
}

status() {
    ip netns list
    for pair in "$NS_SRV:$DEV_SRV" "$NS_WRK:$DEV_WRK"; do
        ns=${pair%%:*}; dev=${pair##*:}
        echo "--- $ns"
        ip -n "$ns" -brief addr show dev "$dev" 2>/dev/null || echo "(not set up)"
        ip netns exec "$ns" tc qdisc show dev "$dev" 2>/dev/null || true
    done
}

need_root "$@"
cmd=${1:-}; shift || true
case "$cmd" in
    up|down|clear|status) "$cmd" ;;
    apply) apply "$@" ;;
    *) sed -n '2,22p' "$0"; exit 1 ;;
esac

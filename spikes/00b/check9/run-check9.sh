#!/usr/bin/env bash
# shellcheck disable=SC2016,SC2094,SC2317
# Proof 0B M5, from m1-notoolchain. Use a disposable clipper-0b guest.
# 9.1 SIGKILL at each named boundary: fired markers, outbox/journal snapshots, host acks and replay verdicts.
# 9.2 Expiry after a lost reply: pending/recovered dumps for live-worker lookup, takeover lookup and no receipt.
# 9.3 Digest conflict: private socket response and journal snapshots around the conflicting request.
# 9.4 Gateway outage: native feed, offline strategy fills and final replay through the terminal head.
# 9.5 Terminal repair: sealed journal and stale app.db, then snapshots after two gateway starts.
# 9.6 Seal: 30 rolled-back mutation attempts on the real sealed journal with a fill.
# 9.7 ext4 ENOSPC: allocated reserve, terminal timeline and handled app.db write refusal.
# 9.8 Hard power cuts: prepare/approval ledgers, active-commit coverage, integrity and replay.
# 9.9 Engine probe and stdio MCP, grant-bearing CLI and controller halt cases.
set -Eeuo pipefail

usage() {
    echo "Usage: $0 <debs_dir> <evidence_dir> [--only 9.x,...] [--iterations N]" >&2
    exit 2
}

(( $# >= 2 )) || usage
HERE=$(cd -- "$(dirname -- "$0")" && pwd)
DEBS=$(realpath -- "$1")
EV=$(realpath -m -- "$2")
shift 2
ONLY=9.1,9.2,9.3,9.4,9.5,9.6,9.7,9.8,9.9
ITERATIONS=30
while (( $# )); do
    (( $# >= 2 )) || usage
    case $1 in
        --only) ONLY=$2 ;;
        --iterations) ITERATIONS=$2 ;;
        *) usage ;;
    esac
    shift 2
done
[[ $ONLY =~ ^9\.[1-9](,9\.[1-9])*$ && $ITERATIONS =~ ^[1-9][0-9]*$ ]] || usage

VERSION=0.0.5
RUNTIME=clipper-runtime-$VERSION
PACKAGES=("${RUNTIME}_${VERSION}_amd64.deb" "clipper_${VERSION}_amd64.deb")
for package in "${PACKAGES[@]}"; do
    if [[ ! -r $DEBS/$package ]]; then
        echo "Missing package $DEBS/$package" >&2
        exit 2
    fi
done
# Preserve every failed run, including a partially received SSH acknowledgement frame.
mkdir -p -- "$EV"
if [[ -e $EV/check9-run.log || -e $EV/check9-results.txt ]]; then
    echo "Use a fresh evidence directory: $EV" >&2
    exit 2
fi
RESULTS=$EV/check9-results.txt
: > "$RESULTS"
exec > >(tee "$EV/check9-run.log") 2>&1

export LC_ALL=C
HOST=clipper-0b
VM_DIR=$HOME/vms/$HOST
VIRSH=(virsh -c qemu:///session)
SSH=(ssh -F "$VM_DIR/ssh_config" -o BatchMode=yes -o ConnectTimeout=5 -o ControlMaster=no
     -o ControlPath=none -o ServerAliveInterval=2 -o ServerAliveCountMax=3 -T)
PY=/opt/clipper/$VERSION/venv/bin/python
REMOTE=/home/clipper/check9
LOAD=("$PY" -I "$REMOTE/load9.py")
PROBE=("$PY" -I "$REMOTE/probe9.py")
CONFIG=/home/clipper/.config/clipper
STATE=/home/clipper/.local/state/clipper
DATA=/home/clipper/.local/share/clipper
DROPIN=/home/clipper/.config/systemd/user/clipper.service.d/90-check9.conf
MOUNT=/mnt/check9-data
FILL=$MOUNT/check9-fill

note() { printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
fail() { note "FAIL: $*"; return 1; }
result() { printf 'RESULT %s %s %s\n' "$1" "$2" "$3" | tee -a "$RESULTS"; }
quote() { printf '%q ' "$@"; }
py() { python3 -E -B "$@"; }
guest() { timeout 240 "${SSH[@]}" -l clipper "$HOST" "$@"; }
observer() { timeout 75 "${SSH[@]}" -l observer "$HOST" "$@"; }
asc() { observer "$(quote sudo -n -u clipper -H -- "$@")"; }
root() { observer "$(quote sudo -n -- "$@")"; }
uctl() { asc env "XDG_RUNTIME_DIR=/run/user/$CLIPPER_UID" systemctl --user "$@"; }
probe() { asc "${PROBE[@]}" "$@"; }

wait_until() {
    local limit=$1 description=$2 start=$SECONDS
    shift 2
    note "Waiting up to ${limit}s for $description"
    until "$@"; do
        if (( SECONDS - start >= limit )); then
            fail "timed out waiting for $description"
            return 1
        fi
        sleep 0.4
    done
}

save() {
    local file=$1
    shift
    note "Saving ${file#"$EV/"}"
    "$@" > "$file"
}

json() {
    py -c 'import json, sys; d = json.load(sys.stdin); print(eval(sys.argv[1]))' "$1"
}

assert_json() {
    local code=$1
    shift
    py -c 'import json, sys; from pathlib import Path
files = [json.loads(Path(path).read_bytes()) for path in sys.argv[2:]]
exec(sys.argv[1])' "$code" "$@"
}

ssh_ready() { observer true </dev/null >/dev/null 2>&1; }
gateway_ready() {
    asc clipper hello </dev/null 2>/dev/null | json "d.get('http_status') == 200 and d['body']['runtime'] == '$VERSION'" |
        grep -qx True
}
start_gateway() {
    note 'Starting clipper.service and checking its native socket'
    if uctl is-failed --quiet clipper.service; then uctl reset-failed clipper.service; fi
    uctl start clipper.service || return 1
    wait_until 45 'the gateway native socket' gateway_ready
}
stop_gateway() {
    note 'Stopping only clipper.service with systemctl, leaving worker units and the controller running'
    uctl stop clipper.service
}

setup() {
    local state
    note 'Restoring the check 8 baseline m1-notoolchain'
    state=$("${VIRSH[@]}" domstate "$HOST")
    if [[ $state != 'shut off' ]]; then
        "${VIRSH[@]}" destroy "$HOST"
    fi
    NAME=$HOST "$HERE/../vm/snapshot.sh" "$VM_DIR" revert m1-notoolchain
    save "$EV/disks.xml" "${VIRSH[@]}" dumpxml "$HOST"
    py - "$EV/disks.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1])
cache = {disk.find('target').attrib['dev']: disk.find('driver').get('cache')
         for disk in root.findall('./devices/disk') if disk.get('device') == 'disk'}
print('Disk cache modes:', cache)
if any(cache.get(dev) != 'none' for dev in ('vda', 'vdb')):
    sys.exit('vda and vdb must both use cache=none')
PY
    "${VIRSH[@]}" start "$HOST"
    wait_until 180 'initial guest SSH' guest true
    note 'Staging check 9 tools and installing both 0.0.5 packages'
    guest "mkdir -p -m 0700 $REMOTE"
    for file in "$DEBS/${PACKAGES[0]}" "$DEBS/${PACKAGES[1]}" "$HERE/probe9.py" "$HERE/load9.py"; do
        guest "cat > $REMOTE/$(basename -- "$file")" < "$file"
    done
    save "$EV/package-sha256.txt" sha256sum "$DEBS/${PACKAGES[0]}" "$DEBS/${PACKAGES[1]}"
    guest "sudo -n apt-get install -y $REMOTE/${PACKAGES[0]} $REMOTE/${PACKAGES[1]}"
    note 'Provisioning the test-only observer and enabling clipper lingering'
    guest 'bash -se' <<'GUEST'
if ! id observer >/dev/null 2>&1; then sudo -n useradd -m -s /bin/bash observer; fi
printf '%s\n' 'observer ALL=(ALL) NOPASSWD:ALL' | sudo -n tee /etc/sudoers.d/observer >/dev/null
sudo -n chmod 0440 /etc/sudoers.d/observer
sudo -n install -d -m 0700 -o observer -g observer /home/observer/.ssh
sudo -n install -m 0600 -o observer -g observer ~/.ssh/authorized_keys /home/observer/.ssh/authorized_keys
sudo -n loginctl enable-linger clipper
GUEST
    CLIPPER_UID=$(asc id -u)
    [[ $CLIPPER_UID =~ ^[0-9]+$ ]]
    save "$EV/guest-versions.txt" observer 'uname -r; grep ^PRETTY_NAME /etc/os-release; dpkg-query -W clipper "clipper-runtime-*" systemd cosmic-session libwebkit2gtk-4.1-0; loginctl show-user clipper -p Linger'
    if [[ -f $HERE/../evidence/m0/reference-host-versions.txt ]]; then
        cp "$HERE/../evidence/m0/reference-host-versions.txt" "$EV/reference-host-versions.txt"
    fi
    note 'Saving the baseline spike config and setting Restart=no for deterministic gateway crashes'
    if asc test -f "$CONFIG/spike.json"; then asc cp -p "$CONFIG/spike.json" "$REMOTE/baseline-spike.json"; fi
    CONFIG_SAVED=1
    asc mkdir -p "${DROPIN%/*}"
    printf '[Service]\nRestart=no\n' | asc bash -c 'cat > "$1"' bash "$DROPIN"
    uctl daemon-reload
    uctl show clipper.service -p Restart --value | grep -qx no
    start_gateway
    save "$EV/writer-settings.json" probe writer-settings
    assert_json 's, = files
for name in ("app.db", "journal"):
    assert s[name] == {"journal_mode": "wal", "synchronous": 2}, s' "$EV/writer-settings.json"
}

# Keep stdin open to a single SSH login per case. Commands run in that login and return through a
# side file read by observer. Only load9 stdout uses the SSH stdout stream, directly to the host.
controller() {
    local fifo=$D/controller.in
    CTL_DIR=$REMOTE/${D##*/}
    asc mkdir -p "$CTL_DIR"
    mkfifo "$fifo"
    exec 9<> "$fifo"
    "${SSH[@]}" -l clipper "$HOST" 'exec bash --noprofile --norc -s' \
        < "$fifo" 9>&- > "$D/acks.jsonl" &
    CTL_PID=$!
    note "Started controller SSH pid $CTL_PID"
    {
        printf 'exec 3>&1\n'
        printf 'start_load() { %s "$@" </dev/null >&3 & load_pid=$!; }\n' "$(quote "${LOAD[@]}")"
        printf '%s\n' 'stop_load() { if [[ -n ${load_pid:-} ]]; then kill "$load_pid" 2>/dev/null || :; wait "$load_pid" 2>/dev/null || :; unset load_pid; fi; }'
        printf 'start_pin() { %s pin-app "$1" </dev/null & pin_pid=$!; }\n' "$(quote "${PROBE[@]}")"
        printf '%s\n' 'stop_pin() { if [[ -n ${pin_pid:-} ]]; then kill "$pin_pid" 2>/dev/null || :; wait "$pin_pid" 2>/dev/null || :; unset pin_pid; fi; }'
        printf "trap 'stop_load; stop_pin' EXIT\n"
    } >&9
    save "$D/controller.json" agent clipper whoami
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["kind"] == "human" and r["body"]["login_state"] == "active", r
assert r["body"]["login"], r' "$D/controller.json"
    LOGIN=$(json "d['body']['login']" < "$D/controller.json")
}

agent() {
    local reply status
    reply=$CTL_DIR/reply-$(date +%s%N)
    printf '{ %s; } > %q; rc=$?; printf "%%s\\n" "$rc" > %q; mv %q %q\n' \
        "$(quote "$@")" "$reply.out" "$reply.tmp" "$reply.tmp" "$reply.done" >&9
    wait_until 55 "controller command $*" asc test -f "$reply.done" </dev/null
    status=$(asc cat "$reply.done" </dev/null)
    asc cat "$reply.out" </dev/null
    return "$status"
}

configure() {
    local rate=$1 ttl=$2 budget=$3
    note "Configuring strategy rate ${rate}/s, fill delay 0.2s, dispatch TTL ${ttl}s, storage budget ${budget}s"
    printf '{"strategy_orders_per_second":%s,"strategy_fill_after":0.2,"dispatch_ttl_seconds":%s,"storage_budget_seconds":%s}\n' \
        "$rate" "$ttl" "$budget" |
        atomic_config spike.json
}

atomic_config() {
    asc bash -ec 'umask 077; mkdir -p "$1"; tmp=$(mktemp "$1/.check9.XXXXXX"); cat > "$tmp"; mv -f "$tmp" "$1/$2"' \
        bash "$CONFIG" "$1"
}

arm() {
    note "Arming $1 (skip=${2:-0})"
    asc rm -f "$CONFIG/killpoints.fired.json"
    printf '{"name":"%s","skip":%d}\n' "$1" "${2:-0}" | atomic_config killpoints.json
}

pid_of() { uctl show "$1" -p MainPID --value; }
unit_down() {
    local status
    status=$(uctl show "$1" -p ActiveState --value) || return 1
    [[ $status == inactive || $status == failed ]]
}

marker_ready() {
    asc cat "$CONFIG/killpoints.fired.json" 2>/dev/null |
        json "d.get('name') == '$1' and 'pid' in d and 'time' in d" 2>/dev/null | grep -qx True
}

fired() {
    local boundary=$1 unit=$2 pid=$3 file=$4
    wait_until 30 "$boundary to fire" marker_ready "$boundary"
    save "$D/$file.json" asc cat "$CONFIG/killpoints.fired.json"
    wait_until 25 "$unit to exit" unit_down "$unit"
    if [[ $pid == auto ]]; then
        pid=$(uctl show "$unit" -p ExecMainPID --value)
    fi
    [[ $(json "d['pid']" < "$D/$file.json") == "$pid" ]] || fail "marker PID differs from killed $unit pid $pid"
    if [[ $unit == clipper.service ]]; then
        save "$D/$file-unit.txt" uctl show "$unit" -p Result -p ExecMainCode -p ExecMainStatus
        grep -qx 'ExecMainStatus=9' "$D/$file-unit.txt"
    fi
}

state_matches() {
    probe progress "$SID" 2>/dev/null | json "$1" 2>/dev/null | grep -qx True
}

new_session() {
    local rate=${1:-0} ttl=${2:-8}
    local duration=${3:-600}
    configure "$rate" "$ttl" "${4:-30}"
    controller
    save "$D/session-start.json" agent clipper session start --seconds "$duration"
    SID=$(json "d['body']['session']" < "$D/session-start.json")
    [[ $SID =~ ^[a-f0-9]{12}$ ]]
    WORKER=clipper-session-$SID.service
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["launch"]["systemd_run_rc"] == 0, r' "$D/session-start.json"
    note "Session $SID, controller login $LOGIN, worker $WORKER"
    wait_until 35 "$SID to become running" state_matches "d['status'] == 'running' and d['intents'] == ['running']"
}

ack_with_receipt() { grep -q '"receipt":{' "$D/acks.jsonl"; }

seed_load() {
    agent start_load "$SID" "$@"
    wait_until 25 'at least one host acknowledgement with a receipt' ack_with_receipt
    wait_until 20 'a committed fill' state_matches "d['fills'] > 0"
}

controller_stop() {
    note "Requesting the controller's stop of $SID"
    save "$D/stop-reply.json" agent clipper session stop "$SID"
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["ended"], r' "$D/stop-reply.json"
}

private_stop() {
    note "Asking worker $SID to stop via its private socket while the gateway is down"
    save "$D/private-stop.json" agent "${PROBE[@]}" worker-call "$SID" stop "$LOGIN"
}

kill_worker() {
    note "SIGKILL to $WORKER"
    uctl kill -s SIGKILL "$WORKER"
    wait_until 25 "$WORKER to exit" unit_down "$WORKER"
}

settled() {
    wait_until 65 'a sealed journal, app.db repair, outbox settlement and publication catch-up' state_matches \
        "d['head']['sealed'] and d['status'].startswith('ended:') and d['intents'] == ['ended'] and d['pending'] == 0 and d['publish_head'] == (d['head']['last_event_id'] or 0)"
}

dump() { save "$D/$1.json" probe dump "$SID"; }

verify() {
    local extra=()
    if [[ -f $D/target-load.jsonl ]]; then extra+=(--ledger "$D/target-load.jsonl"); fi
    if [[ ${POWER_CASE:-0} == 1 ]]; then extra+=(--allow-partial-tail --require-prepare); fi
    save "$D/integrity.json" probe integrity
    if ! save "$D/verdict.json" py "$HERE/invariants.py" --dump "$D/recovered.json" --ledger "$D/acks.jsonl" \
        --integrity "$D/integrity.json" --require-ack "${extra[@]}"; then
        cat "$D/verdict.json"
        return 1
    fi
    note 'Recovery invariants passed'
}

recover_and_verify() {
    settled
    dump recovered
    verify
}

# Stage one approval at a committed gateway boundary, with the restart held until expiry.
stage_expired() {
    local boundary=$1 worker=$2 receipt=$3 gateway_pid
    seed_load --count 1
    agent stop_load
    gateway_pid=$(pid_of clipper.service)
    arm "$boundary"
    save "$D/target-load.jsonl" agent "${LOAD[@]}" "$SID" --count 1
    fired "$boundary" clipper.service "$gateway_pid" staged-fired
    dump staged
    TARGET=$(json "[r['command_id'] for r in d['app']['outbox'] if r['state'] == 'pending'][0]" < "$D/staged.json")
    assert_json 's, = files
assert sum(r["state"] == "pending" for r in s["app"]["outbox"]) == 1' "$D/staged.json"
    EXPIRY=$(json "next(r['dispatch_expiry'] for r in d['app']['outbox'] if r['command_id'] == '$TARGET')" < "$D/staged.json")
    if [[ $worker == gone ]]; then kill_worker; fi
    note "Holding gateway down through guest dispatch expiry $EXPIRY for $TARGET ($worker worker, receipt=$receipt)"
    asc "$PY" -I -c 'import sys,time; time.sleep(max(0, float(sys.argv[1])-time.time()) + 0.3)' "$EXPIRY"
    dump expired-before-restart
    assert_json "s, = files
row, = [r for r in s['app']['outbox'] if r['command_id'] == '$TARGET']
assert row['attempts'] == $receipt and row['state'] == 'pending', row
assert sum(r['command_id'] == '$TARGET' for r in s['journal']['commands']) == $receipt, s['journal']['commands']" \
        "$D/expired-before-restart.json"
}

assert_lookup() {
    local has_receipt=$1
    assert_json "s, = files
row, = [r for r in s['app']['outbox'] if r['command_id'] == '$TARGET']
assert row['attempts'] == $has_receipt and row['receipt']['lookup'] is True, row
assert row['state'] == ('receipted' if $has_receipt else 'expired_undelivered'), row
assert (row['receipt']['receipt'] is not None) == bool($has_receipt), row" "$D/recovered.json"
}

boundary_case() {
    local boundary=$1 unit expected_pid cancel_order='' delay=0
    case $boundary in
        gw_in_publish_txn|gw_after_publish_read)
            publication_boundary "$boundary"
            assert_boundary "$boundary"
            return
            ;;
        gw_after_takeover_terminal|wk_after_terminal_commit)
            repair_case "$boundary"
            assert_boundary "$boundary"
            return
            ;;
    esac
    # Give live-worker gateway retries time to redeliver. Dead workers settle through expiry.
    if [[ $boundary == gw_after_receipt_reply || $boundary == gw_after_outbox_commit ]]; then
        new_session 0 30
    else
        new_session
    fi
    if [[ $boundary == gw_after_expiry_lookup ]]; then
        stage_expired gw_after_receipt_reply alive 1
        arm "$boundary"
        note 'Starting gateway to reach the armed expiry-lookup boundary'
        uctl start clipper.service
        fired "$boundary" clipper.service auto fired
        dump after-kill
        start_gateway
        wait_until 30 'expiry settlement with the original worker' state_matches "d['pending'] == 0"
        controller_stop
        recover_and_verify
        assert_boundary "$boundary"
        return
    fi

    # Complete the seed, then send exactly one candidate capable of firing the armed hook.
    seed_load --count 1
    wait_until 20 'the seed outbox to settle' state_matches "d['pending'] == 0"
    if [[ $boundary == wk_after_cancel_ack_commit ]]; then
        submit_order cancel-target
        cancel_order=$SUBMITTED-o
        wait_working "$cancel_order"
    fi
    dump before-arm
    unit=clipper.service
    if [[ $boundary == wk_* ]]; then unit=$WORKER; fi
    expected_pid=$(pid_of "$unit")
    [[ $expected_pid =~ ^[1-9][0-9]*$ ]]
    arm "$boundary"
    if [[ -n $cancel_order ]]; then
        save "$D/cancel-reply.json" agent clipper session cancel "$SID" "$cancel_order"
    else
        case $boundary in
            gw_after_receipt_reply) delay=600 ;; # Leave the receipt at received until the restart.
            wk_after_dispatch_commit|wk_after_fill_commit) delay=2 ;; # Allow the approval reply to reach the host.
        esac
        save "$D/target-load.jsonl" agent "${LOAD[@]}" "$SID" --count 1 --delay "$delay"
    fi
    fired "$boundary" "$unit" "$expected_pid" fired
    dump after-kill
    if [[ $unit == clipper.service ]]; then
        start_gateway
        wait_until 30 'pending approval to settle on the surviving worker' state_matches "d['pending'] == 0"
        if [[ $boundary == gw_after_outbox_commit ]]; then
            TARGET=$(json "next(r['command_id'] for r in d['app']['outbox'] if r['state'] == 'pending')" < "$D/after-kill.json")
            wait_until 20 'one fill from the replayed command' state_matches "d['order_status'].get('$TARGET-o') == 'filled'"
        fi
        controller_stop
    fi
    recover_and_verify
    assert_boundary "$boundary"
}

assert_boundary() {
    if ! save "$D/boundary-verdict.json" py "$HERE/boundaries9.py" "$1" "$D"; then
        cat "$D/boundary-verdict.json"
        return 1
    fi
}

# End the worker while offline so the pending batch has a fixed journal prefix even during startup.
publication_boundary() {
    local boundary=$1 head
    new_session 12
    seed_load --count 1
    stop_gateway
    head=$(probe progress "$SID" | json "d['publish_head']")
    wait_until 20 'unpublished events while the gateway is down' state_matches "(d['head']['last_event_id'] or 0) > $head"
    private_stop
    wait_until 20 'the offline worker to exit' unit_down "$WORKER"
    dump before-arm
    save "$D/publication-backlog.json" probe publication-backlog
    assert_json "backlog, = files
assert list(backlog) == ['$SID'] and backlog['$SID'], backlog" "$D/publication-backlog.json"
    arm "$boundary"
    uctl start clipper.service
    fired "$boundary" clipper.service auto fired
    dump after-kill
    start_gateway
    recover_and_verify
}

# Keep preparation and approval replies together with the associated order evidence.
prepare_order() {
    local label=$1
    shift
    save "$D/$label-prepare.json" agent clipper session order "$SID" "$@"
    APPROVAL=$(json "d['body']['approval_id']" < "$D/$label-prepare.json")
}

submit_order() {
    local label=$1
    shift
    prepare_order "$label" "$@"
    save "$D/$label-approve.json" agent clipper session approve "$SID" "$APPROVAL"
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["worker"]["receipt"]["status"] == "received", r' "$D/$label-approve.json"
    SUBMITTED=$(json "d['body']['command_id']" < "$D/$label-approve.json")
}

wait_working() {
    wait_until 20 "working order $1" state_matches "d['order_status'].get('$1') == 'working'"
}

assert_cancelled() {
    local order=$1
    assert_json "r, s = files
j = s['journal']
cid = r['body']['command_id']
cmd, = [c for c in j['commands'] if c['command_id'] == cid]
assert (cmd['reason'], cmd['kind'], cmd['status'], cmd['order_id']) == ('controller_cancel', 'cancel', 'cancelled', '$order'), cmd
event, = [e for e in j['events'] if e['id'] == cmd['resolving_event']]
assert event['kind'] == 'order_cancelled' and event['payload']['order_id'] == '$order', event
assert [o['status'] for o in j['orders'] if o['order_id'] == '$order'] == ['cancelled']" \
        "$D/cancel-reply.json" "$D/recovered.json"
}

expiry_case() {
    local mode=$1 boundary=gw_after_receipt_reply receipt=1 worker=alive worker_pid
    new_session 0 12
    if [[ $mode == no-receipt ]]; then boundary=gw_after_outbox_commit; receipt=0; fi
    if [[ $mode == takeover ]]; then worker=gone; fi
    worker_pid=$(pid_of "$WORKER")
    stage_expired "$boundary" "$worker" "$receipt"
    start_gateway
    if [[ $worker == alive ]]; then
        wait_until 30 'lookup on the still-running worker' state_matches "d['pending'] == 0 and d['status'] == 'running'"
        [[ $(pid_of "$WORKER") == "$worker_pid" ]]
        dump lookup-before-stop
        controller_stop
    fi
    recover_and_verify
    assert_lookup "$receipt"
    if [[ $worker == gone ]]; then
        assert_json 's, = files
assert s["journal"]["head"]["terminal"]["written_by"] == "service-takeover"' "$D/recovered.json"
    fi
}

conflict_case() {
    local cid refused_cid
    new_session
    seed_load --count 1
    dump before-conflict
    cid=$(json "d['app']['outbox'][0]['command_id']" < "$D/before-conflict.json")
    save "$D/conflict-reply.json" probe worker-call "$SID" conflict "$cid"
    dump after-conflict
    assert_json 'before, reply, after = files
cid = reply["command_id"]
assert reply["generation_mismatch"]["error"] == "generation_mismatch", reply
assert reply["wrong_controller"]["error"] == "not_controller_login", reply
assert reply["reply"]["error"] == "conflict" and reply["reply"]["command_id"] == cid, reply
assert reply["reply"]["journaled"] is True, reply
assert reply["changed_digest"] != reply["original_digest"], reply
assert before["app"]["outbox"] == after["app"]["outbox"]
assert before["journal"]["commands"] == after["journal"]["commands"]
assert before["journal"]["orders"] == after["journal"]["orders"]
for s, count in ((before, 0), (after, 1)):
    events = [e["payload"] for e in s["journal"]["events"] if e["kind"] == "command_conflict"]
    assert len(events) == count, events
    if events:
        assert events[0] == {"command_id": cid, "digest": reply["changed_digest"],
                             "existing_digest": reply["original_digest"]}, events' \
        "$D/before-conflict.json" "$D/conflict-reply.json" "$D/after-conflict.json"
    save "$D/refused-cancel.json" agent clipper session cancel "$SID" "$cid-missing"
    refused_cid=$(json "d['body']['command_id']" < "$D/refused-cancel.json")
    save "$D/refused-replay.json" probe worker-call "$SID" replay "$refused_cid"
    save "$D/sealed-conflict.json" agent "${PROBE[@]}" worker-call "$SID" sealed-conflict "$cid"
    recover_and_verify
    assert_json "cancel, replay, sealed, s = files
refusal = cancel['body']['worker']
reply = sealed['reply']
assert cancel['http_status'] == 200 and refusal['error'] == 'order_not_working', refusal
assert refusal['receipt']['status'] == 'refused' and refusal['receipt']['refusal_reason'] == refusal['error'], refusal
assert replay['duplicate'] and replay['receipt'] == refusal['receipt'] and replay['error'] == refusal['error'], replay
rows = {row['command_id']: row for row in s['app']['outbox']}
assert rows['$refused_cid']['state'] == 'refused' and rows['$refused_cid']['attempts'] == 1
assert sealed['stop']['ended'] and sealed['stop']['sealed'], sealed
assert (reply['error'], reply['command_id'], reply['journaled'], reply['detail']) == (
    'conflict', '$cid', False, 'journal_sealed'), reply
assert sum(e['kind'] == 'command_conflict' for e in s['journal']['events']) == 1" \
        "$D/refused-cancel.json" "$D/refused-replay.json" "$D/sealed-conflict.json" "$D/recovered.json"
}

# Page the public native feed by publish_seq, even when a strategy made more than one page.
feed() {
    local label=$1 cursor=0 size page next
    while :; do
        page=$D/$label-after-$cursor.json
        save "$page" asc clipper session published "$SID" --after "$cursor" --limit 64
        size=$(json "len(d['body']['events'])" < "$page")
        if (( size < 64 )); then return; fi
        next=$(json "d['body']['events'][-1]['publish_seq']" < "$page")
        (( next > cursor )) || fail "native feed cursor did not advance past $cursor"
        cursor=$next
    done
}

outage_case() {
    local offline_fills worker_pid
    new_session 12
    seed_load --count 1
    worker_pid=$(pid_of "$WORKER")
    wait_until 20 'a visible journal prefix on the native feed' state_matches "d['publish_head'] > 0"
    feed feed-before
    stop_gateway
    dump gateway-down
    offline_fills=$(json "len(d['journal']['cash'])" < "$D/gateway-down.json")
    wait_until 25 'five more strategy fills with the gateway down' state_matches "d['fills'] >= $offline_fills + 5"
    [[ $(pid_of "$WORKER") == "$worker_pid" ]]
    private_stop
    assert_json 'r, = files
assert r["ended"], r' "$D/private-stop.json"
    dump ended-offline
    assert_json 'before, end = files
assert end["journal"]["head"]["sealed"] and end["app"]["sessions"][0]["terminal"] is None
assert before["app"]["published"] == end["app"]["published"]
assert before["app"]["publication_heads"] == end["app"]["publication_heads"]
events = end["journal"]["events"][len(before["journal"]["events"]):]
assert sum(e["kind"] == "order_filled" and e["payload"]["actor"] == "strategy" for e in events) >= 5' \
        "$D/gateway-down.json" "$D/ended-offline.json"
    start_gateway
    recover_and_verify
    feed feed-recovered
    py - "$D" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
dump = json.loads((root / 'recovered.json').read_bytes())
expected = dump['app']['published']
for label in ('feed-before', 'feed-recovered'):
    pages = sorted(root.glob(f'{label}-after-*.json'), key=lambda p: int(p.stem.rsplit('-', 1)[1]))
    events = []
    for path in pages:
        reply = json.loads(path.read_bytes())
        assert reply['http_status'] == 200, reply
        assert int(path.stem.rsplit('-', 1)[1]) == (events[-1]['publish_seq'] if events else 0)
        events.extend(reply['body']['events'])
    assert events == expected[:len(events)], label
    if label == 'feed-recovered':
        assert events == expected, label
        assert reply['body']['head'] == dump['journal']['head']['last_event_id']
        # Oracle: the sealed journal captured while the gateway was down, not the recovered views.
        offline = json.loads((root / 'ended-offline.json').read_bytes())['journal']['events']
        assert dump['journal']['events'][:len(offline)] == offline, 'recovered journal lost offline commits'
        feed = [(e['event_id'], e['kind'], e['payload']) for e in events]
        assert feed[:len(offline)] == [(e['id'], e['kind'], e['payload']) for e in offline], \
            'native feed differs from the sealed offline journal'
        ids = [e['event_id'] for e in events]
        assert len(ids) == len(set(ids)), 'an event was published twice'
        print(json.dumps({'offline_events': len(offline), 'feed_events': len(events)}))
PY
}

repair_case() {
    local boundary=$1 worker_pid gateway_pid
    new_session
    seed_load --count 1
    dump before-terminal
    case $boundary in
        wk_after_terminal_commit)
            worker_pid=$(pid_of "$WORKER")
            stop_gateway
            arm "$boundary"
            private_stop
            fired "$boundary" "$WORKER" "$worker_pid" fired
            ;;
        gw_after_takeover_terminal)
            gateway_pid=$(pid_of clipper.service)
            arm "$boundary"
            kill_worker
            fired "$boundary" clipper.service "$gateway_pid" fired
            ;;
    esac
    dump before-repair
    assert_json 's, = files
assert len(s["journal"]["terminal"]) == len(s["journal"]["seal"]) == 1
assert s["app"]["sessions"][0]["terminal"] is None and not s["app"]["session_terminal_heads"]
assert s["app"]["session_intents"][0]["state"] == "running"' \
        "$D/before-repair.json"
    start_gateway
    settled
    dump first-repair
    note 'Restarting gateway a second time and comparing durable rows and timestamps'
    uctl restart clipper.service
    wait_until 45 'the restarted native socket' gateway_ready
    recover_and_verify
    assert_json "before, first, second = files
assert before['journal']['terminal'] == first['journal']['terminal']
assert before['journal']['seal'] == first['journal']['seal']
assert first['app'] == second['app'] and first['journal'] == second['journal']
t = second['journal']['head']['terminal']
assert (t['written_by'], t['status']) == ('worker', 'stopped') if '$boundary'.startswith('wk_') else (t['written_by'], t['status']) == ('service-takeover', 'interrupted')" \
        "$D/before-repair.json" "$D/first-repair.json" "$D/recovered.json"
}

seal_case() {
    new_session
    seed_load --count 1
    controller_stop
    recover_and_verify
    save "$D/seal-attempts.json" probe seal-attempts "$SID"
    assert_json 'from collections import Counter
s, = files
assert s["target"] == "real sealed journal" and s["unchanged"], s
assert len(s["tables"]) == 10 and "seal" in s["tables"], s
assert Counter((r["table"], r["operation"]) for r in s["attempts"]) == Counter(
    (table, op) for table in s["tables"] for op in ("INSERT", "UPDATE", "DELETE")), s
assert all(r["error"] == "journal sealed" and r["code"] == "SQLITE_CONSTRAINT_TRIGGER" for r in s["attempts"]), s' \
        "$D/seal-attempts.json"
}

mount_pressure_disk() {
    local layout=$1 workers type mounts
    stop_gateway
    workers=$(uctl list-units 'clipper-session-*.service' --state=running,activating,deactivating --no-legend --plain)
    [[ -z $workers ]] || fail "worker units still using the original databases: $workers"
    type=$(root blkid -s TYPE -s LABEL -o export /dev/vdb)
    grep -qx 'TYPE=ext4' <<< "$type"
    grep -qx 'LABEL=clipper-data' <<< "$type"
    mounts=$(observer "$(quote lsblk -nro MOUNTPOINTS /dev/vdb)")
    [[ -z $mounts ]] || fail "/dev/vdb is already mounted: $mounts"
    local path
    for path in "$MOUNT" "$STATE" "$DATA"; do
        if root mountpoint -q -- "$path"; then fail "$path is already a mountpoint"; fi
    done
    PRESSURE=1
    note "Mounting /dev/vdb for the $layout layout"
    root mkdir -p "$MOUNT"
    asc mkdir -p "$DATA" "$STATE"
    root mount /dev/vdb "$MOUNT"
    # The filler is allocated as clipper (see fill_disk), so clipper must own the mount root.
    root chown clipper:clipper "$MOUNT"
    root install -d -o clipper -g clipper -m 0700 "$MOUNT/${D##*/}" "$MOUNT/${D##*/}/data"
    if [[ $layout == shared ]]; then
        PRESSURE_STATE=$MOUNT/${D##*/}/state
    else
        PRESSURE_STATE=$REMOTE/pressure-state-${D##*/}
    fi
    asc mkdir -m 0700 "$PRESSURE_STATE"
    if asc test -f "$STATE/runtime.json"; then
        asc cp "$STATE/runtime.json" "$PRESSURE_STATE/runtime.json"
    fi
    root mount --bind "$MOUNT/${D##*/}/data" "$DATA"
    root mount --bind "$PRESSURE_STATE" "$STATE"
    save "$D/mounts.txt" root findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS --mountpoint "$DATA"
    root findmnt -o TARGET,SOURCE,FSTYPE,OPTIONS --mountpoint "$STATE" >> "$D/mounts.txt"
    save "$D/space-initial.txt" asc df -B1 "$DATA" "$STATE"
    local data_device state_device
    data_device=$(asc stat -c %d "$DATA")
    state_device=$(asc stat -c %d "$STATE")
    if [[ $layout == shared ]]; then [[ $data_device == "$state_device" ]]; else [[ $data_device != "$state_device" ]]; fi
    start_gateway
}

fill_disk() {
    # Allocate as clipper so ext4's root-only reserve cannot hide ENOSPC from the workload.
    # Descend to one filesystem block when the kernel declines a larger fallocate.
    asc "$PY" -I - "$FILL" "${1:-0}" "${2:-0}" <<'PY'
import errno
import json
import os
import select
import sys
import time
from pathlib import Path

path = Path(sys.argv[1])
pid, budget = int(sys.argv[2]), float(sys.argv[3])
def pidfd_open(target):
    # python-build-standalone omits os.pidfd_open (built against older glibc headers); use the syscall.
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(target)
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    fd = libc.syscall(434, target, 0)  # SYS_pidfd_open on x86_64
    if fd < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return fd


worker = pidfd_open(pid) if pid else None
start = time.time()
stat = os.statvfs(path.parent)
block = stat.f_frsize
before = stat.f_bavail * block
fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
allocated = 0
try:
    step = 64 * 1024 * 1024
    while True:
        available = os.statvfs(path.parent).f_bavail * block
        size = max(block, min(step, available))
        try:
            os.posix_fallocate(fd, allocated, size)
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            if size == block:
                break
            step = max(block, (size // (2 * block)) * block)
        else:
            allocated += size
    os.fsync(fd)
    stat = os.fstat(fd)
    full = time.monotonic()
    evidence = {'error': 'ENOSPC', 'available_before': before,
                'available_after': os.statvfs(path.parent).f_bavail * block,
                'allocated_bytes': stat.st_blocks * 512, 'seconds': time.time() - start}
    if worker is not None:
        # Keep the filesystem full while observing process exit. The budget starts at the
        # worker's first failed write, which can follow our first ENOSPC by a polling interval.
        grace = 6
        exited = bool(select.select([worker], [], [], budget + grace)[0])
        evidence.update(worker_pid=pid, worker_exited=exited, storage_budget_seconds=budget,
                        observation_grace_seconds=grace, observed_exit_after_enospc=time.monotonic() - full)
    print(json.dumps(evidence))
finally:
    os.close(fd)
    if worker is not None:
        os.close(worker)
PY
}

native_pressure_state() {
    asc clipper sessions | py -c 'import json, sys
body = json.load(sys.stdin)
assert body["http_status"] == 200
row, = [r for r in body["body"] if r["session"] == sys.argv[1]]
print(json.dumps({k: row[k] for k in ("session", "status", "terminal", "journal")}))' "$SID"
}

pressure_observed() {
    native_pressure_state > "$D/native-under-pressure.json" &&
        json "d['journal'].get('sealed', False) or d['status'] == 'finalization_pending'" \
            < "$D/native-under-pressure.json" | grep -qx True
}

app_write_pressure() {
    note 'Pinning an app.db read snapshot to prevent WAL frame reuse during the app.db write test'
    agent start_pin "$CTL_DIR/app-pin-ready"
    wait_until 10 'an established app.db read snapshot' asc test -f "$CTL_DIR/app-pin-ready"
    save "$D/app-fill-disk.json" fill_disk
    save "$D/prepare-under-pressure.json" agent "${LOAD[@]}" "$SID" --prepare-only --count 256 --interval 0
    assert_json 'r, = files
assert r["prepare_statuses"].get("503") == 1, r
assert r["failure"] == {"http_status": 503, "error": "storage_failure", "retryable": True}, r' \
        "$D/prepare-under-pressure.json"
    note 'Freeing disk space and dropping the app.db WAL reader'
    asc rm -- "$FILL"
    agent stop_pin
    save "$D/prepare-after-pressure.json" agent "${LOAD[@]}" "$SID" --prepare-only --count 1 --interval 0
    assert_json 'r, = files
assert r["prepare_statuses"] == {"200": 1} and r["failure"] is None, r' "$D/prepare-after-pressure.json"
}

stop_pressure_watch() {
    if [[ -z $WATCH_PID ]]; then return 0; fi
    asc touch "$CTL_DIR/stop-pressure-watch" || return 1
    if ! wait_until 12 'the terminal timeline to finish' pid_gone "$WATCH_PID"; then
        kill "$WATCH_PID" 2>/dev/null || :
    fi
    local rc=0
    wait "$WATCH_PID" || rc=$?
    WATCH_PID=
    return "$rc"
}

assert_pressure_timeline() {
    py - "$D/pressure-timeline.jsonl" <<'PY_PRESSURE'
import json, sys
from pathlib import Path

samples = [json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]
observed = [row for row in samples if row.get('http_status') == 200]
assert observed and observed[0]['status'] == 'running' and not observed[0]['api_journal']['sealed'], observed[:1]
ended = []
for row in observed:
    if row['status'].startswith('ended:') or row['terminal'] is not None:
        term, journal = row['terminal'], row.get('journal')
        assert term and row['status'] == f"ended:{term['status']}", row
        assert journal and journal['sealed'] and journal['terminal'] == term, row
        assert row['api_journal']['sealed'] and row['api_journal']['terminal'] == term, row
        assert term['t'] <= row['observed_at'], row
        ended.append(term)
assert ended and all(term == ended[0] for term in ended), ended
print(json.dumps({'samples': len(samples), 'successful_reads': len(observed), 'ended_reads': len(ended)}))
PY_PRESSURE
}

pressure_case() {
    local layout=$1 budget=10 worker_pid
    mount_pressure_disk "$layout"
    new_session 40 8 600 "$budget"
    seed_load --count 1
    wait_until 15 'at least five strategy fills before allocating the filler' state_matches "d['fills'] >= 6"
    dump before-pressure
    assert_json 's, = files
assert s["journal"]["reserve"]["allocated_bytes"] >= 8 * 1024 * 1024, s["journal"]["reserve"]
assert not s["journal"]["head"]["sealed"]' "$D/before-pressure.json"
    note 'Streaming native session and journal observations before filling the filesystem'
    probe watch-terminal "$SID" "$CTL_DIR/stop-pressure-watch" > "$D/pressure-timeline.jsonl" &
    WATCH_PID=$!
    wait_until 10 'the first terminal timeline sample' test -s "$D/pressure-timeline.jsonl"
    note 'Allocating ext4 blocks to ENOSPC while the worker is committing strategy fills'
    worker_pid=$(pid_of "$WORKER")
    [[ $worker_pid =~ ^[1-9][0-9]*$ ]]
    save "$D/fill-disk.json" fill_disk "$worker_pid" "$budget"
    assert_json 'r, = files
assert r["worker_exited"], r
assert r["observed_exit_after_enospc"] <= r["storage_budget_seconds"] + r["observation_grace_seconds"], r' \
        "$D/fill-disk.json"
    wait_until 35 'a committed seal or API finalization_pending under pressure' pressure_observed
    dump under-pressure
    save "$D/space-under-pressure.txt" asc df -B1 "$DATA" "$STATE"
    assert_json 'before, api, s = files
j = s["journal"]
assert not j["reserve"]["exists"], j["reserve"]
assert not api["terminal"] or (api["journal"]["sealed"] and api["terminal"] == api["journal"]["terminal"]), api
if not api["journal"].get("sealed"):
    assert api["status"] == "finalization_pending" and api["terminal"] is None, api
if not j["head"]["sealed"]:
    assert s["app"]["sessions"][0]["terminal"] is None and not s["app"]["session_terminal_heads"]
assert len(j["cash"]) >= len(before["journal"]["cash"])' \
        "$D/before-pressure.json" "$D/native-under-pressure.json" "$D/under-pressure.json"
    note 'Freeing ext4 blocks and waiting for repair and publication'
    asc rm -- "$FILL"
    save "$D/space-after-free.txt" asc df -B1 "$DATA" "$STATE"
    settled
    dump after-free
    assert_json 's, = files
j = s["journal"]
# Same boot and controller stayed logged in. Reboot and logout take precedence when present.
assert not any(e["kind"] == "logout_observed" for e in j["events"]), j["head"]
assert j["head"]["terminal"]["reason"] == "storage_full", j["head"]' "$D/after-free.json"
    wait_until 10 'a terminal observation after recovery' grep -q '"status": "ended:' "$D/pressure-timeline.jsonl"
    stop_pressure_watch
    save "$D/pressure-timeline-verdict.json" assert_pressure_timeline
    if [[ $layout == shared ]]; then app_write_pressure; fi
    recover_and_verify
}

engine_halt_case() {
    local file
    note 'Copying and running the check 9.9 engine probe in the installed runtime'
    asc mkdir -p "$REMOTE/halt"
    for file in "$HERE"/halt/*; do
        [[ -f $file ]] || continue
        asc bash -ec 'cat > "$1"' bash "$REMOTE/halt/${file##*/}" < "$file"
    done
    local status=0
    save "$D/engine-halt.json" asc "$PY" -I "$REMOTE/halt/run_halt.py" || status=$?
    note "Engine probe exit status $status"
    assert_json 'r, = files
assert r["status"] == "PASS", r' "$D/engine-halt.json"
}

hold_worker_socket() {
    local socket=/run/user/$CLIPPER_UID/clipper/sessions/$SID.sock
    HELD_SOCKET=${socket%.sock}.check9-held
    note "Holding the gateway's worker socket path for $SID while the worker keeps its lease"
    asc bash -ec 'test -S "$1"; test ! -e "$2"; mv -T -- "$1" "$2"' bash "$socket" "$HELD_SOCKET"
}

restore_worker_socket() {
    local socket=${HELD_SOCKET%.check9-held}.sock
    note "Restoring the worker socket for $SID"
    asc bash -ec 'if test -S "$1"; then test ! -e "$2"; mv -T -- "$1" "$2"; fi' bash "$HELD_SOCKET" "$socket" || return 1
    HELD_SOCKET=
}

blocked_approval() {
    local label=$1
    shift
    prepare_order "$label" "$@"
    save "$D/$label-approve.json" agent clipper session approve "$SID" "$APPROVAL"
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["worker"]["error"] == "worker_unreachable", r
assert r["body"]["worker"].get("receipt") is None, r' "$D/$label-approve.json"
    SUBMITTED=$(json "d['body']['command_id']" < "$D/$label-approve.json")
}

halt_via() {
    local transport=$1 client=$2 reason=$3
    case $transport in
        mcp-stdio) agent "${PROBE[@]}" mcp-halt "$SID" "$client" "$reason" ;;
        mcp-cli) agent clipper --as-mcp "$client" session halt "$SID" --reason "$reason" ;;
        human-cli) agent clipper session halt "$SID" --reason "$reason" ;;
    esac
}

halt_service_case() {
    local transport=$1 working cancel_target queued absent queued_approval hold_approval strategy_before
    local reason=check9-risk halt_actor halt_login
    new_session 8 120
    seed_load --count 1
    if [[ $transport == human-cli ]]; then
        halt_actor=human:$CLIPPER_UID
        halt_login="'$LOGIN'"
    else
        halt_actor=mcp:check9-halt
        halt_login=None
        HALT_GRANTS=1
        note 'Creating check 9 MCP grants using the CLI guest token files'
        agent clipper mcp grant --client check9-halt --scopes paper:halt >/dev/null
        agent clipper mcp grant --client check9-read --scopes workspace:read >/dev/null
        save "$D/scope-denial.json" halt_via "$transport" check9-read "$reason" || [[ $? == 1 ]]
        assert_json 'r, = files
assert r["http_status"] == 403 and r["body"]["error"] == "missing_scope" and r["body"]["scope"] == "paper:halt", r' \
            "$D/scope-denial.json"
        dump after-scope-denial
        assert_json 'r, = files
assert not r["app"]["session_halts"] and not any(e["kind"] == "halted" for e in r["journal"]["events"])' \
            "$D/after-scope-denial.json"
    fi
    submit_order cancel-target
    cancel_target=$SUBMITTED-o
    wait_working "$cancel_target"
    submit_order live-fill --fill-after 45
    working=$SUBMITTED-o
    wait_working "$working"
    hold_worker_socket
    blocked_approval queued --delay 600
    queued=$SUBMITTED
    queued_approval=$APPROVAL
    blocked_approval absent
    absent=$SUBMITTED
    note "Delivering queued command $queued directly on the held socket, leaving $absent undelivered"
    save "$D/held-receipt.json" probe worker-call "$SID" replay-held "$queued"
    dump pre-halt
    assert_json "receipt, s = files
j = s['journal']
assert receipt['receipt']['command_id'] == '$queued' and receipt['receipt']['status'] == 'received', receipt
assert any(r['actor'] == 'strategy' for r in j['commands']), 'strategy did not run before halt'
working = {o['order_id']: o['status'] for o in j['orders']}
assert working.get('$working') == working.get('$cancel_target') == 'working', working
rows = {r['command_id']: r for r in s['app']['outbox']}
assert all(rows[cid]['state'] == 'pending' for cid in ('$queued', '$absent'))
assert not any(r['command_id'] == '$absent' for r in j['commands'])
assert not any(o['command_id'] == '$queued' for o in j['orders'])" "$D/held-receipt.json" "$D/pre-halt.json"

    note "Halting $SID through $transport as $halt_actor"
    save "$D/halt-reply.json" halt_via "$transport" check9-halt "$reason"
    if [[ $transport == mcp-stdio ]]; then
        assert_json 'denied, allowed = files
for result, principal in ((denied, "mcp:check9-read"), (allowed, "mcp:check9-halt")):
    assert result["transport"] == "stdio" and "halt_session" in result["tools"] and result["principal"] == principal, result' \
            "$D/scope-denial.json" "$D/halt-reply.json"
    fi
    dump halt-latched
    assert_json "r, s = files
assert r['http_status'] == 200 and r['body']['halted'] and not r['body']['applied'], r
gate, = s['app']['session_halts']
assert gate['actor'] == '$halt_actor' and gate['login'] == $halt_login, gate
assert gate['reason'] == '$reason' and gate['halt_event'] is None, gate
assert {r['command_id'] for r in s['app']['outbox'] if r['state'] == 'pending' and r['halt_pending']} == {'$queued', '$absent'}" \
        "$D/halt-reply.json" "$D/halt-latched.json"
    restore_worker_socket
    wait_until 25 'the worker halt and its pending receipt lookups' state_matches "d['halt_event'] is not None and d['pending'] == 0"
    dump halted
    save "$D/halted-outbox.json" asc clipper session outbox "$SID"
    assert_json "before, after = files
old = {r['command_id']: r for r in before['app']['outbox']}
rows = {r['command_id']: r for r in after['app']['outbox']}
events = {e['id']: e for e in after['journal']['events']}
gate, = after['app']['session_halts']
halt = events[gate['halt_event']]
assert halt['kind'] == 'halted' and halt['payload'] == {
    'actor': '$halt_actor', 'login': $halt_login, 'reason': '$reason', 'operation_id': gate['operation_id']}, halt
missing = rows['$absent']
kept = rows['$queued']
assert missing['state'] == 'expired_by_halt' and missing['updated'] < missing['dispatch_expiry'], missing
assert missing['receipt']['lookup'] is True and missing['receipt']['receipt'] is None, missing
assert kept['state'] == 'receipted' and kept['receipt']['lookup'] is True, kept
assert kept['receipt']['receipt']['status'] == 'withdrawn', kept
assert all(rows[cid]['attempts'] == old[cid]['attempts'] for cid in ('$queued', '$absent'))
cmd, = [c for c in after['journal']['commands'] if c['command_id'] == '$queued']
withdrawal = events[cmd['resolving_event']]
assert cmd['status'] == 'withdrawn' and withdrawal['kind'] == 'withdrawn_by_halt', withdrawal
assert withdrawal['payload'] == {'command_id': '$queued', 'halt_event': halt['id']}, withdrawal" \
        "$D/halt-latched.json" "$D/halted.json"

    prepare_order while-halted --fill-after 0.2
    hold_approval=$APPROVAL
    save "$D/halted-approve.json" agent clipper session approve "$SID" "$hold_approval" || [[ $? == 1 ]]
    assert_json 'r, = files
assert r["http_status"] == 409 and r["body"]["error"] == "halted", r' "$D/halted-approve.json"
    save "$D/cancel-reply.json" agent clipper session cancel "$SID" "$cancel_target"
    wait_until 20 'the controller cancel acknowledgement while halted' state_matches "d['order_status'].get('$cancel_target') == 'cancelled'"
    save "$D/non-controller-reenable.json" guest "clipper session reenable $SID" || [[ $? == 1 ]]
    assert_json "r, = files
assert r['http_status'] == 403 and r['body']['error'] == 'not_controller', r
assert r['body']['caller_login'] and r['body']['controller_login'] == '$LOGIN' and r['body']['caller_login'] != '$LOGIN', r" \
        "$D/non-controller-reenable.json"
    wait_until 55 'the working order to fill while halted' state_matches "d['order_status'].get('$working') == 'filled'"
    dump before-reenable
    strategy_before=$(json "sum(c['actor'] == 'strategy' for c in d['journal']['commands'])" < "$D/before-reenable.json")
    save "$D/reenable.json" agent clipper session reenable "$SID"
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["applied"] and not r["body"]["halted"], r' "$D/reenable.json"
    save "$D/withdrawn-replay.json" probe worker-call "$SID" replay "$queued"
    save "$D/withdrawn-reapprove.json" agent clipper session approve "$SID" "$queued_approval" || [[ $? == 1 ]]
    save "$D/approve-after-reenable.json" agent clipper session approve "$SID" "$hold_approval"
    assert_json 'r, = files
assert r["http_status"] == 200 and r["body"]["worker"]["receipt"]["status"] == "received", r' "$D/approve-after-reenable.json"
    wait_until 20 'strategy receipt after re-enable' state_matches "d['strategy_receipts'] > $strategy_before"
    controller_stop
    recover_and_verify
    assert_cancelled "$cancel_target"
    save "$D/lifecycle.json" probe lifecycle "$SID"
    save "$D/final-outbox.json" asc clipper session outbox "$SID"
    assert_json "before, enabled, replay, reapprove, s = files
j = s['journal']
assert not s['app']['session_halts']
halt, = [e for e in j['events'] if e['kind'] == 'halted']
reenabled, = [e for e in j['events'] if e['kind'] == 'reenabled']
assert reenabled['id'] == enabled['body']['worker']['event_id'] and reenabled['payload']['login'] == '$LOGIN', reenabled
assert reenabled['payload']['actor'] == 'human:$CLIPPER_UID', reenabled
gate, = before['app']['session_halts']
assert gate['halt_event'] == halt['id'] and gate['reenable_id'] is None, gate
approval, = [a for a in before['app']['approvals'] if a['approval_id'] == '$hold_approval']
assert approval['state'] == 'pending' and approval['command_id'] is None, approval
fills = [e for e in j['events'] if e['kind'] == 'order_filled' and e['payload']['order_id'] == '$working']
assert len(fills) == 1 and halt['id'] < fills[0]['id'] < reenabled['id'], fills
assert any(o['order_id'] == '$working' and o['status'] == 'filled' for o in before['journal']['orders'])
cancel, = [e for e in j['events'] if e['kind'] == 'order_cancelled' and e['payload']['order_id'] == '$cancel_target']
assert halt['id'] < cancel['id'] < reenabled['id'], cancel
strategy = [c['received_event'] for c in j['commands'] if c['actor'] == 'strategy']
assert any(eid < halt['id'] for eid in strategy) and any(eid > reenabled['id'] for eid in strategy)
assert not any(halt['id'] < eid < reenabled['id'] for eid in strategy), strategy
assert replay['duplicate'] is True and replay['receipt']['command_id'] == '$queued' and replay['receipt']['status'] == 'withdrawn', replay
assert reapprove['http_status'] == 409 and reapprove['body']['error'] == 'approval_consumed' and reapprove['body']['command_id'] == '$queued', reapprove
assert not any(o['command_id'] == '$queued' for o in j['orders'])
assert [c['status'] for c in j['commands'] if c['command_id'] == '$queued'] == ['withdrawn']" \
        "$D/before-reenable.json" "$D/reenable.json" "$D/withdrawn-replay.json" "$D/withdrawn-reapprove.json" "$D/recovered.json"
}

timing() { printf '%s\t%s\n' "$1" "$(date +%s.%N)" >> "$D/timings.tsv"; }

record_power_activity() {
    py - "$HERE" "$D" <<'PY_ACTIVITY'
import json, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from invariants import ledger

root = Path(sys.argv[2])
timings = dict(line.split() for line in (root / 'timings.tsv').read_text().splitlines())
sample = json.loads((root / 'commit-sample.json').read_bytes())
sent = float(timings['commit_sample_requested'])
received = float(timings['commit_sample_received'])
requested = float(timings['destroy_requested'])
# Estimate the guest clock at destroy from the bracket around the pre-cut stat/query.
midpoint = (sent + received) / 2
cut_guest_time = sample['guest_time'] + requested - midpoint
uncertainty = (received - sent) / 2
acks = list(ledger(root / 'acks.jsonl', True, []))
# Count only complete approval/receipt frames definitely emitted before the destroy request.
# The observation window approximates a cut during sustained commits, not an in-flight fsync trace.
recent = [a for a in acks if a.get('receipt') and
          uncertainty <= cut_guest_time - a['time'] <= 1.0 + uncertainty]
event = sample['last_order_event']
event_age = cut_guest_time - event['t'] if event else None
sample_age = requested - midpoint
# Direct evidence, independent of the clock estimate: the host ledger's last complete frame is 'sent', written after
# a write request (prepare or approve, both of which commit) was fully written to the service socket, with no reply
# or 'request_closed' after it. That shows a delivered write awaiting its reply, not an fsync in flight.
last = acks[-1] if acks else None
outstanding = last if last and last.get('event') == 'sent' else None
active = (outstanding is not None and bool(recent) and 0 <= sample_age <= 1.5 and sample['journal_wal_bytes'] > 0
          and event_age is not None and 0 <= event_age <= 1.5)
print(json.dumps({'active_commit_window': active, 'outstanding_request_at_cut': outstanding,
                  'recent_receipt_acks': len(recent),
                  'receipt_sequences': [a['sequence'] for a in recent], 'cut_guest_time_estimate': cut_guest_time,
                  'clock_estimate_uncertainty_seconds': uncertainty, 'sample_age_seconds': sample_age,
                  'last_order_event_age_seconds': event_age, 'sample': sample}, indent=2))
PY_ACTIVITY
}

summarize_power_activity() {
    py - "$EV" "$ITERATIONS" <<'PY_SUMMARY'
import json, sys
from pathlib import Path

root, iterations = Path(sys.argv[1]), int(sys.argv[2])
active, inactive, missing = [], [], []
for n in range(1, iterations + 1):
    case = f'9.8-iteration-{n:03d}'
    path = root / case / 'commit-activity.json'
    try:
        activity = json.loads(path.read_bytes())['active_commit_window']
    except (OSError, ValueError, KeyError):
        missing.append(case)
        continue
    if activity:
        active.append(case)
    else:
        inactive.append(case)
passed = 5 * len(active) >= 4 * iterations
print(json.dumps({'iterations': iterations, 'active_commit_windows': len(active), 'required_fraction': 0.8,
                  'active': active, 'inactive': inactive, 'missing': missing, 'pass': passed}, indent=2))
sys.exit(not passed)
PY_SUMMARY
}

power_case() {
    local delay boot cut_at
    POWER_CASE=1
    timing case_started
    save "$D/boot-before.txt" observer 'cat /proc/sys/kernel/random/boot_id'
    # Flush harness setup (observer key, unit drop-ins, check9 files) before any cut. Without it, --only 9.8 cut
    # within a minute of provisioning and lost the observer's authorized_keys to ext4 delayed allocation (run 5).
    # Load writes start after this, so their durability still rests on the product's own fsyncs.
    root sync
    new_session 15 8
    delay=$(py -c 'import random; print(round(random.SystemRandom().uniform(3, 15), 3))')
    printf '%s\n' "$delay" > "$D/planned-delay-seconds.txt"
    note "Starting the acknowledgement stream and budgeting ${delay}s until virsh destroy"
    timing load_requested
    cut_at=$(py -c 'import sys, time; print(time.monotonic() + float(sys.argv[1]))' "$delay")
    # --mark-sends writes a 'sent' frame once each write request is on the service socket (Codex review 4: the old
    # 'sending' frame preceded the version preflight). No pause between requests: in run 4 all 7 cuts without an
    # outstanding request followed an 'approved' frame, consistent with the old 10 ms sleep.
    agent start_load "$SID" --interval 0 --mark-sends
    timing load_confirmed
    py -c 'import sys, time; time.sleep(max(0, float(sys.argv[1]) - time.monotonic() - 0.5))' "$cut_at"
    timing commit_sample_requested
    save "$D/commit-sample.json" probe commit-sample "$SID"
    timing commit_sample_received
    py -c 'import sys, time; time.sleep(max(0, float(sys.argv[1]) - time.monotonic()))' "$cut_at"
    # Keep the load running until QEMU is killed. mtime comes from the host that receives the stream.
    py - "$D/acks.jsonl" <<'PY_LOAD'
import sys, time
from pathlib import Path
ledger = Path(sys.argv[1])
assert ledger.read_bytes().count(b'"receipt":{') >= 2, 'fewer than two host receipts before the power cut'
assert time.time() - ledger.stat().st_mtime < 2.5, 'acknowledgement stream stalled before the power cut'
PY_LOAD
    note 'Hard power-off with virsh destroy'
    timing destroy_requested
    BOOT_RECOVERY=1
    "${VIRSH[@]}" destroy "$HOST"
    timing destroy_finished
    # The SSH logger can continue to drain buffered, complete frames after QEMU exits.
    wait_until 20 'the controller SSH stream to close after power loss' controller_gone
    if wait "$CTL_PID"; then note 'Power cut SSH command exited zero'; else note "Power cut SSH exit status $?"; fi
    CTL_PID=
    exec 9>&-
    timing ack_stream_closed
    save "$D/commit-activity.json" record_power_activity
    note "Recent activity window: $(json "d['active_commit_window']" < "$D/commit-activity.json")"
    note 'Booting the guest after the hard power-off'
    timing boot_requested
    "${VIRSH[@]}" start "$HOST"
    timing virsh_started
    wait_until 180 'guest SSH after hard power-off' ssh_ready
    timing ssh_ready
    BOOT_RECOVERY=0
    save "$D/boot-after.txt" observer 'cat /proc/sys/kernel/random/boot_id'
    boot=$(< "$D/boot-after.txt")
    [[ $boot != "$(< "$D/boot-before.txt")" ]] || fail 'guest boot ID did not change'
    start_gateway
    timing gateway_ready
    settled
    timing takeover_and_replay_settled
    dump recovered
    verify
    assert_json 's, = files
j = s["journal"]
t = j["head"]["terminal"]
assert (t["status"], t["reason"], t["written_by"]) == ("interrupted", "reboot", "service-takeover"), t
assert any(e["kind"] == "order_filled" and e["payload"]["actor"] == "strategy" for e in j["events"]), "no strategy fills"' \
        "$D/recovered.json"
    timing checks_finished
}

pid_gone() { ! kill -0 "$1" 2>/dev/null; }
controller_gone() { pid_gone "$CTL_PID"; }

unmount_pressure_disk() {
    note 'Removing filler and restoring data/state mounts'
    stop_gateway || return 1
    if root mountpoint -q "$MOUNT"; then
        asc rm -f -- "$FILL" || return 1
    fi
    local path
    for path in "$STATE" "$DATA"; do
        if root mountpoint -q "$path"; then root umount -- "$path" || return 1; fi
    done
    if root mountpoint -q "$MOUNT"; then
        root rm -rf -- "$MOUNT/${D##*/}" || return 1
        root umount -- "$MOUNT" || return 1
    fi
    if [[ $PRESSURE_STATE == "$REMOTE"/pressure-state-* ]]; then
        asc rm -rf -- "$PRESSURE_STATE" || return 1
    fi
}

case_cleanup() {
    local rc=$1 state
    trap - EXIT ERR
    set +e
    if (( BOOT_RECOVERY )); then
        state=$("${VIRSH[@]}" domstate "$HOST")
        if [[ $state == 'shut off' ]]; then "${VIRSH[@]}" start "$HOST"; fi
        wait_until 180 'guest SSH for power-cut cleanup' ssh_ready || return 90
    fi
    if ! ssh_ready; then
        wait_until 25 'guest SSH for case cleanup' ssh_ready || return 90
    fi
    if (( rc != 0 )) && asc test -f "$CONFIG/killpoints.fired.json"; then
        save "$D/last-marker-on-failure.json" asc cat "$CONFIG/killpoints.fired.json"
    fi
    if (( rc != 0 )) && [[ -n $SID ]]; then
        note "Saving available failure evidence for $SID before cleanup"
        dump failure-dump
        uctl show clipper.service "$WORKER" -p ActiveState -p Result -p MainPID -p ExecMainStatus > "$D/failure-units.txt"
    fi
    asc rm -f "$CONFIG/killpoints.json" || rc=1
    stop_pressure_watch || rc=1
    if [[ -n $HELD_SOCKET ]]; then restore_worker_socket || rc=1; fi
    if (( HALT_GRANTS )); then
        note 'Revoking the check 9 MCP grants'
        asc clipper mcp revoke --client check9-halt >/dev/null || rc=1
        asc clipper mcp revoke --client check9-read >/dev/null || rc=1
    fi
    if [[ -n $CTL_PID ]]; then
        if kill -0 "$CTL_PID" 2>/dev/null; then
            printf 'exit\n' >&9
            exec 9>&-
            if ! wait_until 8 'controller logout' controller_gone; then kill "$CTL_PID"; fi
        fi
        wait "$CTL_PID" 2>/dev/null
    fi
    if [[ -n $WORKER ]]; then
        if ! unit_down "$WORKER"; then
            note "Stopping leftover worker unit $WORKER"
            uctl stop "$WORKER" || unit_down "$WORKER" || return 90
            wait_until 30 "worker unit $WORKER to stop" unit_down "$WORKER" || return 90
        fi
    fi
    rm -f -- "$D/controller.in"
    if (( PRESSURE )); then unmount_pressure_disk || return 90; fi
    if ! gateway_ready; then start_gateway || return 90; fi
    return "$rc"
}

# Start cases outside of an if-condition so Bash's errexit remains effective inside each case.
run_case() {
    local name=$1 pid
    shift
    (
        D=$EV/$name
        mkdir -p "$D"
        SID='' WORKER='' CTL_PID='' CTL_DIR='' PRESSURE_STATE='' POWER_CASE=0 PRESSURE=0 BOOT_RECOVERY=0
        HELD_SOCKET='' HALT_GRANTS=0 WATCH_PID=''
        trap 'note "Case failed at line $LINENO (status $?)"' ERR
        trap 'case_cleanup "$?"; exit "$?"' EXIT
        trap 'exit 143' TERM
        note "Beginning $name"
        asc rm -f "$CONFIG/killpoints.fired.json"
        "$@"
    ) &
    pid=$!
    ACTIVE_CASE=$pid
    if wait "$pid"; then CASE_RC=0; else CASE_RC=$?; fi
    ACTIVE_CASE=
    note "Case $name exit status $CASE_RC"
    if (( CASE_RC == 90 )); then VM_UNUSABLE=1; fi
}

run_group_case() {
    if (( VM_UNUSABLE )); then GROUP_FAILED=1; return; fi
    run_case "$@"
    if (( CASE_RC )); then GROUP_FAILED=1; fi
}

section() {
    local id=$1 item i label
    GROUP_FAILED=0
    SECTION_DETAIL=
    case $id in
        9.1)
            for item in "${BOUNDARIES[@]}"; do run_group_case "9.1-$item" boundary_case "$item"; done
            ;;
        9.2)
            for item in live takeover no-receipt; do run_group_case "9.2-$item" expiry_case "$item"; done
            ;;
        9.3) run_group_case 9.3-conflict conflict_case ;;
        9.4) run_group_case 9.4-outage outage_case ;;
        9.5)
            for item in wk_after_terminal_commit gw_after_takeover_terminal; do
                run_group_case "9.5-$item" repair_case "$item"
            done
            ;;
        9.6) run_group_case 9.6-seal seal_case ;;
        9.7)
            for item in data shared; do run_group_case "9.7-$item" pressure_case "$item"; done
            ;;
        9.8)
            local failed_iterations=0
            for (( i=1; i<=ITERATIONS; i++ )); do
                printf -v label '9.8-iteration-%03d' "$i"
                run_group_case "$label" power_case
                if (( VM_UNUSABLE || CASE_RC )); then failed_iterations=$((failed_iterations + 1)); fi
            done
            if ! save "$EV/9.8-activity-summary.json" summarize_power_activity; then GROUP_FAILED=1; fi
            # Report case failures too: run 4's line showed only the activity count and hid 30 verdict failures.
            SECTION_DETAIL="$failed_iterations/$ITERATIONS iterations failed; $(json "d['active_commit_windows']" < "$EV/9.8-activity-summary.json")/$ITERATIONS active commit windows (80% required)"
            ;;
        9.9)
            run_group_case 9.9-engine engine_halt_case
            for item in mcp-stdio mcp-cli human-cli; do
                run_group_case "9.9-$item" halt_service_case "$item"
            done
            ;;
    esac
}

finish() {
    local rc=$?
    trap - EXIT
    set +e
    if (( ! ${SETUP_COMPLETE:-0} )); then
        local id
        for id in 9.1 9.2 9.3 9.4 9.5 9.6 9.7 9.8 9.9; do
            if [[ ,$ONLY, == *,$id,* ]]; then result FAIL "$id" 'setup failed, see check9-run.log'; fi
        done
    fi
    if [[ -n ${CLIPPER_UID:-} ]] && ssh_ready; then
        note 'Removing the restart override, test configuration and killpoint files'
        if [[ ${CONFIG_SAVED:-0} == 1 ]]; then
            if asc test -f "$REMOTE/baseline-spike.json"; then
                asc mv -- "$REMOTE/baseline-spike.json" "$CONFIG/spike.json" || rc=1
            else
                asc rm -f "$CONFIG/spike.json" || rc=1
            fi
            asc rm -f "$DROPIN" "$CONFIG/killpoints.json" "$CONFIG/killpoints.fired.json" || rc=1
            uctl daemon-reload || rc=1
        fi
    fi
    exit "$rc"
}

cancel_run() {
    trap '' INT TERM
    if [[ -n ${ACTIVE_CASE:-} ]]; then
        note 'Interrupted; waiting for the active case to release its VM resources'
        kill -TERM "$ACTIVE_CASE" 2>/dev/null || :
        wait "$ACTIVE_CASE" || :
    fi
    exit 130
}

trap finish EXIT
trap cancel_run INT TERM
setup
# Extract the literal call sites from this source tree so a new boundary fails visibly if its recipe needs updating.
mapfile -t BOUNDARIES < <(py - "$HERE/../src/clipper_spike" <<'PY'
import ast, sys
from pathlib import Path
names = set()
for path in Path(sys.argv[1]).glob('*.py'):
    for node in ast.walk(ast.parse(path.read_text())):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'killpoint'
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            names.add(node.args[0].value)
print('\n'.join(sorted(names)))
PY
)
if [[ -z ${BOUNDARIES[0]:-} ]]; then fail 'could not find killpoint call sites'; fi
printf '%s\n' "${BOUNDARIES[@]}" > "$EV/boundaries.txt"
SETUP_COMPLETE=1
VM_UNUSABLE=0
FAILED=0
for id in 9.1 9.2 9.3 9.4 9.5 9.6 9.7 9.8 9.9; do
    [[ ,$ONLY, == *,$id,* ]] || continue
    if (( VM_UNUSABLE )); then
        result FAIL "$id" 'VM unavailable or unsafe to continue after cleanup failure'
        FAILED=1
        continue
    fi
    section "$id"
    if (( GROUP_FAILED )); then
        result FAIL "$id" "${SECTION_DETAIL:+$SECTION_DETAIL. }See case evidence and check9-run.log"
        FAILED=1
    else
        result PASS "$id" "${SECTION_DETAIL:-all selected cases passed}"
    fi
done
exit "$FAILED"

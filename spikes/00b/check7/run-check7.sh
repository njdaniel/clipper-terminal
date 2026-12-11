#!/usr/bin/env bash
# Proof 0B check 7 (lifecycle), driven from the host against the clipper-0b guest.
#   ./run-check7.sh <debs_dir> <evidence_dir>
# Starts from m1-notoolchain, installs clipper 0.0.3 + clipper-runtime-0.0.3 (+ strace), logs `clipper` in on
# seat0 and runs 7.1-7.8. Windows are closed with real keystrokes (Super+Q) through the VM console; tray menu
# items are activated over the tray's com.canonical.dbusmenu interface, as the panel does; the native
# confirmation dialog is answered with real keystrokes. Raw output: <evidence_dir>/check7-run.log.
# Revision 2 (after the independent review): lease identity includes a nonce (inode reuse, 7.6d); negative controls
# for "lease not held by the worker" (7.4n3) and "InvocationID never recorded" (7.5c); the shell runs in a scope,
# as a desktop launches it, so 7.3's "no webview process left" is the shell's own behaviour; 7.7 asserts no restart
# from the lifecycle log and acknowledges the outcome dialog; 7.8 captures the system journal of the shutdown.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); VM=$HERE/../vm
DEBS=$(realpath "$1"); EV=$(realpath "$2"); mkdir -p "$EV"
LOG=$EV/check7-run.log; : > "$LOG"; : > "$EV/check7-results.txt"
C=qemu:///session
SSH=(ssh -F "$HOME/vms/clipper-0b/ssh_config" -o BatchMode=yes -o ConnectTimeout=5)
V=${CLIPPER_V:-0.0.3}   # regression runs on later packages: CLIPPER_V=0.0.5
PY=/opt/clipper/$V/venv/bin/python
P="$PY ~/check7/probe7.py"
ST='~/.local/state/clipper'
SD='/home/clipper/.local/share/clipper/sessions'
g() { "${SSH[@]}" clipper-0b "$@"; }
step() { printf '\n######## %s  [%s]\n' "$*" "$(date -u +%H:%M:%S)" | tee -a "$LOG"; }
run() { printf '$ %s\n' "$*" >> "$LOG"; g "set -o pipefail; $*" 2>&1 | tee -a "$LOG"; return "${PIPESTATUS[0]}"; }
result() { printf 'RESULT %-6s %s\n' "$1" "$2" | tee -a "$LOG" "$EV/check7-results.txt"; }
check() { local id=$1 desc=$2; shift 2; if "$@" >>"$LOG" 2>&1; then result PASS "$id $desc"; else result FAIL "$id $desc"; fi; }
j() { python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))" "$@"; }   # j file expr
save() { local f=$1; shift; g "$@" > "$EV/$f" 2>&1; }                                                    # save file cmd
waitssh() { for _ in $(seq 1 80); do g true 2>/dev/null && return 0; sleep 3; done; return 1; }
waitoff() { for _ in $(seq 1 60); do [ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] && return 0; sleep 3; done; return 1; }
svc_up() { g 'for i in $(seq 1 60); do clipper hello >/dev/null 2>&1 && exit 0; sleep 0.5; done; exit 1'; }
spid() { g 'systemctl --user show clipper.service -p MainPID --value'; }
evcount() { g "grep -c '\"event\": \"$1\"' $ST/lifecycle.log || true"; }
lastev() { g "grep '\"event\": \"$1\"' $ST/lifecycle.log | grep '\"$2\"' | tail -1"; }        # lastev event session
waitev() { for _ in $(seq 1 "${3:-60}"); do [ -n "$(lastev "$1" "$2")" ] && return 0; sleep 1; done; return 1; }
newsess() { g "$GC clipper session start $*" | python3 -c "import json,sys; print(json.load(sys.stdin)['body']['session'])"; }
lastid() { g "$P journal $1" | python3 -c "import json,sys; print(json.load(sys.stdin)['last_event']['id'] or 0)"; }
wpid() { g "systemctl --user show clipper-session-$1.service -p MainPID --value"; }
prop() { g "systemctl --user show $1 -p $2 --value"; }      # one property at a time: show prints in its own order
epoch() { g 'clipper hello' | python3 -c "import json,sys; print(json.load(sys.stdin)['body']['epoch'])"; }
# A scope runs the command with the CALLER's environment (ssh: no DISPLAY), not the user manager's as a service
# would, so the desktop variables are imported from the manager explicitly (run 3 lost the shell to this).
GENV='--setenv=GDK_BACKEND=x11 --setenv=XDG_SESSION_ID=$(loginctl list-sessions --no-legend | awk "/clipper +seat0/{print \$1}") $(systemctl --user show-environment | grep -E "^(DISPLAY|WAYLAND_DISPLAY|XAUTHORITY|DBUS_SESSION_BUS_ADDRESS)=" | sed "s/^/--setenv=/")'
# Since M4 (0.0.4) the creating login controls a session and its logout ends it. A one-shot SSH command is its own
# login, so session start/launch/end run as a user-manager service in the graphical login (attributed via its display,
# as in check 8.0), which outlives them.
GC="systemd-run --user -P -q --collect $GENV"
glogin() {   # log in at the greeter; the seat0 login is the controller of the sessions started through $GC
  for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q greeter' && break; sleep 3; done
  sleep 3; "$VM/login.sh"
  for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q "clipper *seat0"' && break; sleep 3; done
}
SCOPE_N=0
shell_start() { SCOPE_N=$((SCOPE_N + 1)); g "rm -f $ST/webview-report.json; true"
                run "setsid -f systemd-run --user --scope --unit=clipper-shell-check7-$SCOPE_N $GENV /usr/bin/clipper-shell </dev/null >>\$HOME/check7/shell-stderr.log 2>&1; sleep 1; systemctl --user show clipper-shell-check7-$SCOPE_N.scope -p Id,ActiveState"; }
shell_wait_report() { for _ in $(seq 1 75); do g "test -s $ST/webview-report.json" && break; sleep 1; done
                      g "cat $ST/webview-report.json" > "$EV/$1.json" 2>/dev/null; "$VM/shot.sh" "$EV/$1.png"; test -s "$EV/$1.json"; }
shpid() { g 'pgrep -x clipper-shell | head -1'; }
sev() { g "grep '\"event\":\"$1\"' $ST/shell-events.jsonl | tail -1"; }

step "0. guest: m1-notoolchain + clipper $V + strace, graphical login"
[ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] || { virsh -c $C destroy clipper-0b >/dev/null; waitoff; }
"$VM/snapshot.sh" ~/vms/clipper-0b revert m1-notoolchain
virsh -c $C start clipper-0b >/dev/null && waitssh || { echo "FATAL: guest did not come up" | tee -a "$LOG" >&2; exit 1; }
run 'mkdir -p ~/check7'
for d in "$DEBS/clipper-runtime-${V}_${V}_amd64.deb" "$DEBS/clipper_${V}_amd64.deb" "$HERE/probe7.py"; do
  scp -q -F "$HOME/vms/clipper-0b/ssh_config" "$d" clipper-0b:check7/; done
sha256sum "$DEBS/clipper-runtime-${V}_${V}_amd64.deb" "$DEBS/clipper_${V}_amd64.deb" | sed "s#$DEBS/##" | tee -a "$LOG"
run "sudo apt-get update -q >/dev/null 2>&1; sudo apt-get install -y -q \$HOME/check7/clipper-runtime-${V}_${V}_amd64.deb \$HOME/check7/clipper_${V}_amd64.deb strace 2>&1 | tail -2"
run "dpkg-query -W -f='\${Package} \${Version}\n' clipper clipper-runtime-$V libwebkit2gtk-4.1-0 systemd; uname -r; grep PRETTY /etc/os-release; $PY -c 'import sqlite3; print(\"sqlite\", sqlite3.sqlite_version)'"
glogin
sleep 8
# COSMIC's first-run setup window and the screen reader it enables would take keyboard focus: close both
run 'pkill -f cosmic-initial-setup; pkill -x orca; sleep 1; loginctl list-sessions --no-legend'
run 'mkdir -p -m 0700 ~/.config/clipper && echo "{\"launch_timeout_seconds\": 15, \"allow_faults\": true}" > ~/.config/clipper/spike.json && cat ~/.config/clipper/spike.json; clipper service start'; svc_up
run 'clipper hello'

step "A. work in progress: a backtest job and a paper session; the shell"
JOB=$(g 'clipper job start --seconds 3600' | python3 -c "import json,sys; print(json.load(sys.stdin)['body']['job_id'])")
S1=$(newsess --seconds 3600)
echo "job=$JOB session S1=$S1" | tee -a "$LOG"
shell_start; shell_wait_report 7.0-webview-report
SHELL1=$(shpid); echo "shell pid $SHELL1" | tee -a "$LOG"
save 7.0-tray.json "$P tray"

step "7.2 close the last window while a job runs (real Super+Q, twice: main, then detached)"
"$VM/keys.py" key KEY_LEFTMETA KEY_Q; sleep 2; "$VM/shot.sh" "$EV/7.2-after-first-close.png"
"$VM/keys.py" key KEY_LEFTMETA KEY_Q; sleep 2; "$VM/shot.sh" "$EV/7.2-after-second-close.png"
run "grep window_close_requested $ST/shell-events.jsonl"
g "grep window_close_requested $ST/shell-events.jsonl" > "$EV/7.2-close-events.jsonl"
B1=$(g "$P beat $JOB" | python3 -c "import json,sys; print(json.load(sys.stdin)['iterations'])"); E1=$(lastid "$S1")
sleep 10
B2=$(g "$P beat $JOB" | python3 -c "import json,sys; print(json.load(sys.stdin)['iterations'])"); E2=$(lastid "$S1")
save 7.2-tray-after.json "$P tray"
run "pgrep -a clipper-shell; systemctl --user show clipper-job-$JOB.service clipper-session-$S1.service -p Id,ActiveState"
echo "job iterations $B1 -> $B2; S1 last event $E1 -> $E2" | tee -a "$LOG"
check 7.2 "closing the last window (both closed by Super+Q) hides it; the shell process and its tray stay; the job and the session keep running" \
  python3 - "$EV/7.2-close-events.jsonl" "$EV/7.2-tray-after.json" "$SHELL1" "$(shpid)" "$B1" "$B2" "$E1" "$E2" <<'EOF'
import json, sys
ev = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
labels = [e["detail"]["label"] for e in ev]
tray = json.load(open(sys.argv[2]))
ok = (set(labels) >= {"main", "detached"} and ev[-1]["detail"]["still_visible"] == [] and
      sys.argv[3] == sys.argv[4] and tray["clipper"] and tray["clipper"]["pid"] == int(sys.argv[3]) and
      int(sys.argv[6]) > int(sys.argv[5]) and int(sys.argv[8]) > int(sys.argv[7]))
print("7.2 detail:", labels, ev[-1]["detail"], "tray pid", tray["clipper"] and tray["clipper"]["pid"])
sys.exit(0 if ok else 1)
EOF

step "7.1 second launch: focuses the existing instance over session D-Bus"
run 'busctl --user list --no-legend | grep SingleInstance'
DBUS_OWNER=$(g 'busctl --user list --no-legend | awk "/SingleInstance/{print \$2}"')
SECOND=$(g "systemd-run --user --wait --collect --unit=clipper-shell-second $GENV /usr/bin/clipper-shell --second-launch 2>&1")
echo "$SECOND" | tee -a "$LOG"
sleep 2; "$VM/shot.sh" "$EV/7.1-after-second-launch.png"
sev second_launch_focused_existing > "$EV/7.1-event.json"; cat "$EV/7.1-event.json" | tee -a "$LOG"
NSHELL=$(g 'pgrep -c -x clipper-shell')
check 7.1 "second launch exits 0 and the existing instance (owner of the SingleInstance D-Bus name) shows and focuses its window" \
  python3 - "$EV/7.1-event.json" "$SHELL1" "$DBUS_OWNER" "$NSHELL" "$SECOND" <<'EOF'
import json, sys
e = json.load(open(sys.argv[1])); d = e["detail"]
ok = (e["shell_pid"] == int(sys.argv[2]) == int(sys.argv[3]) and sys.argv[4] == "1" and
      "code=exited/status=0" in sys.argv[5] and
      d["before"]["visible"] is False and d["after"]["visible"] is True and d["after"]["focused"] is True and
      "--second-launch" in d["argv"])
sys.exit(0 if ok else 1)
EOF

step "7.3 kill -9 the shell, reopen"
g 'clipper hello' > "$EV/7.3-hello-before.json"
SPID_B=$(spid); JOBINV_B=$(prop clipper-job-$JOB.service InvocationID)
S1INV_B=$(prop clipper-session-$S1.service InvocationID); S1PID_B=$(wpid "$S1")
E1=$(lastid "$S1")
run "pgrep -u clipper -a WebKit; kill -9 $SHELL1; sleep 5; systemctl --user show clipper-shell-check7-1.scope -p ActiveState,Result; pgrep -a clipper-shell; pgrep -u clipper -a WebKit || echo 'no WebKit processes left'"
LEFT=$(g 'pgrep -u clipper -c WebKit' || true)
g 'clipper hello' > "$EV/7.3-hello-after-kill.json"
SPID_A=$(spid); JOBINV_A=$(prop clipper-job-$JOB.service InvocationID),$(prop clipper-job-$JOB.service ActiveState)
S1INV_A=$(prop clipper-session-$S1.service InvocationID),$(prop clipper-session-$S1.service ActiveState); S1PID_A=$(wpid "$S1")
sleep 2; E2=$(lastid "$S1")
shell_start; shell_wait_report 7.3-webview-report-reopened
g "grep bearer_issued $ST/auth.log | tail -1" > "$EV/7.3-auth-reattach.json"
echo "service pid $SPID_B -> $SPID_A; job $JOBINV_B -> $JOBINV_A; S1 $S1INV_B/$S1PID_B -> $S1INV_A/$S1PID_A; events $E1 -> $E2; WebKit left: ${LEFT:-0}" | tee -a "$LOG"
check 7.3 "kill -9 of the shell leaves the service (same PID, epoch), the job and the session (same InvocationID, PID) untouched, leaves no webview process; the reopened shell reattaches (same epoch, rotated bearer)" \
  test "$SPID_B" = "$SPID_A" -a "$JOBINV_A" = "$JOBINV_B,active" -a "$S1INV_A" = "$S1INV_B,active" -a "$S1PID_B" = "$S1PID_A" \
       -a "$E2" -gt "$E1" -a "${LEFT:-0}" = 0 -a \
       "$(j "$EV/7.3-hello-before.json" "d['body']['epoch']")" = "$(j "$EV/7.3-hello-after-kill.json" "d['body']['epoch']")" -a \
       "$(j "$EV/7.3-webview-report-reopened.json" "(d['page']['steps']['rest_read']['status'], d['page']['bootstrap']['epoch'])")" = "(200, '$(j "$EV/7.3-hello-before.json" "d['body']['epoch']")')" -a \
       "$(j "$EV/7.3-auth-reattach.json" "bool(d['rotated_previous'])")" = True
SHELL2=$(shpid)

step "7.4 restart the service with a live worker: adoption checks InvocationID, lease and generation"
S1PID_B=$(wpid "$S1"); E1=$(lastid "$S1"); EPOCH_B=$(epoch)
run 'systemctl --user restart clipper.service'; svc_up
SPID_A=$(spid); sleep 2; E2=$(lastid "$S1")
lastev adopted "$S1" > "$EV/7.4-adopted.json"; cat "$EV/7.4-adopted.json" | tee -a "$LOG"
EPOCH_A=$(epoch)
echo "epoch $EPOCH_B -> $EPOCH_A; worker pid $S1PID_B -> $(wpid "$S1"); events $E1 -> $E2" | tee -a "$LOG"
check 7.4 "the restarted service adopts the live worker: InvocationID matches, lease held, worker reports the intent's generation; worker untouched and still committing" \
  test "$(j "$EV/7.4-adopted.json" "(d['service_pid'], d['invocation_ok'], d['lease_held'], d['lease_path'], d['unit_main_pid'] in d['lease_holders'], d['generation_ok'], d['worker_generation'], d['worker_peer_pid'] == d['unit_main_pid'])")" = "($SPID_A, True, True, 'ok', True, True, 1, True)" \
       -a "$(wpid "$S1")" = "$S1PID_B" -a "$E2" -gt "$E1" -a -n "$EPOCH_A" -a "$EPOCH_A" != "$EPOCH_B"

step "7.4n negative controls: a tampered intent (InvocationID, then generation) is fenced, never adopted or taken over"
INV=$(g "systemctl --user show clipper-session-$S1.service -p InvocationID --value")
run "systemctl --user stop clipper.service; $P tamper $S1 invocation_id 00000000000000000000000000000000; systemctl --user start clipper.service"; svc_up
lastev adoption_refused "$S1" > "$EV/7.4n-invocation.json"; cat "$EV/7.4n-invocation.json" | tee -a "$LOG"
SEALED1=$(g "$P journal $S1" | python3 -c "import json,sys; print(len(json.load(sys.stdin)['seal']))")
run "systemctl --user stop clipper.service; $P tamper $S1 invocation_id $INV; $P tamper $S1 generation 2; systemctl --user start clipper.service"; svc_up
lastev adoption_refused "$S1" > "$EV/7.4n-generation.json"; cat "$EV/7.4n-generation.json" | tee -a "$LOG"
SEALED2=$(g "$P journal $S1" | python3 -c "import json,sys; print(len(json.load(sys.stdin)['seal']))")
run "systemctl --user stop clipper.service; $P tamper $S1 generation 1; systemctl --user start clipper.service"; svc_up
NADOPT=$(lastev adopted "$S1" | python3 -c "import json,sys; print(json.load(sys.stdin)['service_pid'])")
check 7.4n "tampered InvocationID refused (the unit's and the worker's InvocationID both differ from the intent; lease and generation fine); the worker is fenced, not taken over" \
  test "$(j "$EV/7.4n-invocation.json" "(d['failed'], d['lease_held'], d['generation_ok'])")" = "(['invocation_ok', 'worker_invocation_ok'], True, True)" -a "$SEALED1" = 0
check 7.4n2 "tampered generation refused (generation_ok only); no takeover while fenced; the restored intent is adopted by the next service" \
  test "$(j "$EV/7.4n-generation.json" "(d['failed'], d['invocation_ok'], d['lease_held'], d['worker_generation'])")" = "(['generation_ok'], True, True, 1)" \
       -a "$SEALED1" = 0 -a "$SEALED2" = 0 -a "$NADOPT" = "$(spid)" -a "$(wpid "$S1")" = "$S1PID_B"

step "7.4n3 negative control: the worker runs and answers, but does not hold its lease: adoption refused (lease_held)"
SL=$(newsess --seconds 3600 --fault drop_lease_after_start); sleep 4; echo "SL=$SL" | tee -a "$LOG"
run 'systemctl --user restart clipper.service'; svc_up
lastev adoption_refused "$SL" > "$EV/7.4n3-adoption.json"; cat "$EV/7.4n3-adoption.json" | tee -a "$LOG"
check 7.4n3 "a live worker that answers with the right generation and InvocationID but holds no flock is refused on lease_held alone (no holder in /proc/locks)" \
  test "$(j "$EV/7.4n3-adoption.json" "(d['failed'], d['lease_path'], d['lease_holders'], d['invocation_ok'], d['generation_ok'])")" = "(['lease_held'], 'ok', [], True, True)"
run "systemctl --user stop clipper-session-$SL.service"; sleep 3

step "7.5a intent stuck in starting (worker hangs before taking the lease): unit stopped, then takeover"
S2=$(newsess --seconds 3600 --fault hang_before_lease); echo "S2=$S2" | tee -a "$LOG"
save 7.5a-intent-while-starting.json "$P session $S2"
waitev takeover "$S2" 60
run "grep '$S2' $ST/lifecycle.log"
g "grep '$S2' $ST/lifecycle.log" > "$EV/7.5a-lifecycle.jsonl"
save 7.5a-journal.json "$P journal $S2"
check 7.5a "stuck 'starting' (no journal generation) past the launch timeout: the unit is stopped first, then takeover writes 'interrupted' (launch_timeout) under the lease" \
  python3 - "$EV/7.5a-lifecycle.jsonl" "$EV/7.5a-journal.json" "$EV/7.5a-intent-while-starting.json" <<'EOF'
import json, sys
ev = [json.loads(l) for l in open(sys.argv[1])]; names = [e["event"] for e in ev]
jn = json.load(open(sys.argv[2])); st = json.load(open(sys.argv[3]))
i_stuck, i_stop, i_tk = names.index("intent_stuck_starting"), names.index("stuck_unit_stopped"), names.index("takeover")
tk = ev[i_tk]
ok = (st["intents"][0]["state"] == "starting" and i_stuck < i_stop < i_tk and ev[i_stop]["after_stop"] == "inactive" and
      tk["reason"] == "launch_timeout" and tk["unit_active_state"] == "inactive" and tk["lease_acquired"] and
      tk["journal_generation"] is None and jn["generations"] == [] and
      [(t["status"], t["reason"], t["written_by"]) for t in jn["terminal"]] == [("interrupted", "launch_timeout", "service-takeover")] and
      len(jn["seal"]) == 1)
sys.exit(0 if ok else 1)
EOF

step "7.5b the service dies between the launch intent and the unit request: the next service takes over"
NR_B=$(g 'systemctl --user show clipper.service -p NRestarts --value')
g "$GC clipper session start --seconds 3600 --fault crash_after_intent" > "$EV/7.5b-cli.json" 2>&1; cat "$EV/7.5b-cli.json" | tee -a "$LOG"
svc_up; sleep 3
S3=$(g "grep fault_crash_after_intent $ST/lifecycle.log | tail -1" | python3 -c "import json,sys; print(json.load(sys.stdin)['session'])")
NR_A=$(g 'systemctl --user show clipper.service -p NRestarts --value')
lastev takeover "$S3" > "$EV/7.5b-takeover.json"; cat "$EV/7.5b-takeover.json" | tee -a "$LOG"
save 7.5b-journal.json "$P journal $S3"
check 7.5b "a launch lost with the service (intent 'starting', no unit) is taken over by the restarted service as 'interrupted' (launch_lost); the CLI got a typed error" \
  test "$(j "$EV/7.5b-cli.json" "d['error']")" = service_disconnected -a "$NR_A" -gt "$NR_B" -a \
       "$(j "$EV/7.5b-takeover.json" "(d['reason'], d['intent_state'], d['intent_invocation_id'], d['service_pid'])")" = "('launch_lost', 'starting', None, $(spid))" -a \
       "$(j "$EV/7.5b-journal.json" "[(t['status'], t['written_by']) for t in d['terminal']]")" = "[('interrupted', 'service-takeover')]"

step "7.5c the service dies after the unit request, before recording the InvocationID: filled from the journal, then adopted"
g "$GC clipper session start --seconds 3600 --fault crash_after_unit_request" > "$EV/7.5c-cli.json" 2>&1; cat "$EV/7.5c-cli.json" | tee -a "$LOG"
svc_up; sleep 4
SC=$(g "grep fault_crash_after_unit_request $ST/lifecycle.log | tail -1" | python3 -c "import json,sys; print(json.load(sys.stdin)['session'])")
echo "SC=$SC" | tee -a "$LOG"
lastev invocation_filled_from_journal "$SC" > "$EV/7.5c-filled.json"; cat "$EV/7.5c-filled.json" | tee -a "$LOG"
run 'systemctl --user restart clipper.service'; svc_up
lastev adopted "$SC" > "$EV/7.5c-adopted.json"; cat "$EV/7.5c-adopted.json" | tee -a "$LOG"
check 7.5c "a running unit whose InvocationID was never recorded is promoted with the InvocationID from the journal (equal to the unit's), and the next service adopts it" \
  test "$(j "$EV/7.5c-cli.json" "d['error']")" = service_disconnected -a \
       "$(j "$EV/7.5c-filled.json" "d['invocation_id'] == d['unit_invocation_id'] != None")" = True -a \
       "$(j "$EV/7.5c-adopted.json" "(d['invocation_ok'], d['lease_held'], d['generation_ok'], d['worker_invocation_ok'])")" = "(True, True, True, True)"
run "$GC clipper session end $SC | head -4"

step "7.6a the lease descriptor is O_CLOEXEC: exec'd children never hold it; an un-exec'd fork that shares it cannot act as holder"
S4=$(newsess --seconds 3600 --fault children); sleep 5; echo "S4=$S4" | tee -a "$LOG"
save 7.6a-fdinfo.json "$P fdinfo $(wpid "$S4")"
save 7.6a-journal.json "$P journal $S4"
cat "$EV/7.6a-fdinfo.json" >> "$LOG"
check 7.6a "worker's session fds have O_CLOEXEC (fdinfo); exec'd children (close_fds False and True) see no lease fd; an un-exec'd fork shares the locked descriptor - it fails the startup check and cannot take a fresh lease, but keeps the lock alive while it lives (so workers never fork without exec, and the unit's cgroup is stopped whole)" \
  python3 - "$EV/7.6a-fdinfo.json" "$EV/7.6a-journal.json" "$SD/$S4.lock" <<'EOF'
import json, sys
fds = json.load(open(sys.argv[1])); jn = json.load(open(sys.argv[2]))
probe = next(e["payload"] for e in jn["special_events"] if e["kind"] == "children_probe")
lease = [f for f in fds if f["target"] == sys.argv[3]]
ok = (len(lease) == 1 and lease[0]["O_CLOEXEC"] and all(f["O_CLOEXEC"] for f in fds) and
      probe["exec_close_fds_false"]["lease_descriptors_seen"] == [] and probe["exec_close_fds_true"]["lease_descriptors_seen"] == [] and
      any(f["target"] == sys.argv[3] for f in probe["fork_without_exec"]["inherited"]) and
      probe["fork_without_exec"]["startup_check"] == "inherited_descriptor" and probe["fork_without_exec"]["acquire"] == "lease_held")
sys.exit(0 if ok else 1)
EOF
run "$GC clipper session end $S4 | head -12"

step "7.6b a worker that inherits a lease descriptor, a symlinked lock path and a missing lock path are all refused"
read -r S5 LID < <(g "$GC clipper session start --seconds 120 --no-launch" | python3 -c "import json,sys; b=json.load(sys.stdin)['body']; print(b['session'], '%d:%d' % tuple(b['lease']))")
LID=$(g "$P session $S5" | python3 -c "import json,sys; d=json.load(sys.stdin)['session']; print('%d:%d:%s' % (d['lease_dev'], d['lease_ino'], d['lease_nonce']))")
echo "S5=$S5 lease=${LID%:*}:<nonce>" | tee -a "$LOG"
W="$PY -I -m clipper_spike.session_worker $S5 1 $LID {}"   # M4+: arg 4 is the worker's JSON config; {} needs no quoting inside bash -c '...' (defaults apply)
run "systemd-run --user --wait --collect --quiet --unit=clipper-c7-inherited bash -c 'exec 7<>$SD/$S5.lock; exec $W'; echo rc=\$?"
RC_INH=$(g "systemd-run --user --wait --collect --quiet --unit=clipper-c7-inherited2 bash -c 'exec 7<>$SD/$S5.lock; exec $W' >/dev/null 2>&1; echo \$?")
run "mv $SD/$S5.lock $SD/$S5.lock.orig && ln -s $S5.lock.orig $SD/$S5.lock && ls -l $SD/$S5.lock"
RC_SYM=$(g "systemd-run --user --wait --collect --quiet --unit=clipper-c7-symlink $W >/dev/null 2>&1; echo \$?")
run "mv $SD/$S5.lock $SD/$S5.lock.symlink-aside"
RC_MIS=$(g "systemd-run --user --wait --collect --quiet --unit=clipper-c7-missing $W >/dev/null 2>&1; echo \$?")
g "grep '\"$S5\"' $ST/worker.log" > "$EV/7.6b-worker-log.jsonl"; cat "$EV/7.6b-worker-log.jsonl" >> "$LOG"
save 7.6b-journal-after-refusals.json "$P journal $S5"
run "mv $SD/$S5.lock.orig $SD/$S5.lock && $GC clipper session launch $S5 | head -5"; sleep 4
save 7.6b-journal-after-launch.json "$P journal $S5"
echo "rc inherited=$RC_INH symlink=$RC_SYM missing=$RC_MIS" | tee -a "$LOG"
check 7.6b "refused before any journal write: inherited descriptor (rc 65), symlink at the lock path (O_NOFOLLOW, rc 66), missing lock path (rc 66, never re-created); the proper launch then runs" \
  python3 - "$EV/7.6b-worker-log.jsonl" "$EV/7.6b-journal-after-refusals.json" "$EV/7.6b-journal-after-launch.json" "$RC_INH" "$RC_SYM" "$RC_MIS" <<'EOF'
import json, sys
refusals = [json.loads(l)["reason"] for l in open(sys.argv[1]) if '"worker_refused"' in l]
before, after = json.load(open(sys.argv[2])), json.load(open(sys.argv[3]))
ok = (sys.argv[4:7] == ["65", "66", "66"] and refusals.count("inherited_descriptor") >= 2 and
      "lease_path_replaced" in refusals and "lease_missing" in refusals and before["generations"] == [] and
      before["events_by_kind"] == {} and [g["generation"] for g in after["generations"]] == [1])
sys.exit(0 if ok else 1)
EOF
run "$GC clipper session end $S5 | head -5"

step "7.7 'Stop service' from the tray: native confirmation; Cancel changes nothing; confirmed, it admits no new work, drains, reports, exits"
S7=$(newsess --seconds 3600); sleep 3; echo "S7=$S7" | tee -a "$LOG"
run 'echo "{\"launch_timeout_seconds\": 15, \"allow_faults\": true, \"drain_hold_seconds\": 8}" > ~/.config/clipper/spike.json'
SPID_B=$(spid); NR_B=$(g 'systemctl --user show clipper.service -p NRestarts --value')
save 7.7-tray-click-1.json "$P tray-click 'Stop service…'"; sleep 2; "$VM/shot.sh" "$EV/7.7-confirmation-dialog.png"
"$VM/keys.py" key KEY_ESC; sleep 2
sev stop_service_confirmation > "$EV/7.7-cancel.json"; cat "$EV/7.7-cancel.json" | tee -a "$LOG"
SPID_C=$(spid); DRAINS_C=$(evcount drain_started)
save 7.7-tray-click-2.json "$P tray-click 'Stop service…'"; sleep 2; "$VM/shot.sh" "$EV/7.7-confirmation-dialog-2.png"
"$VM/keys.py" key KEY_ENTER; sleep 2
g 'clipper job start --seconds 60' > "$EV/7.7-job-during-drain.json" 2>&1
g 'clipper session start --seconds 60' > "$EV/7.7-session-during-drain.json" 2>&1
cat "$EV/7.7-job-during-drain.json" "$EV/7.7-session-during-drain.json" | tee -a "$LOG"
for _ in $(seq 1 90); do [ "$(g 'systemctl --user show clipper.service -p ActiveState --value')" = inactive ] && break; sleep 1; done
STARTS_EXIT=$(evcount service_started)
sleep 2; "$VM/shot.sh" "$EV/7.7-outcome-dialog.png"; "$VM/keys.py" key KEY_ENTER
sleep 10   # the shell stays open: it must not restart the stopped service
STARTS_LATER=$(evcount service_started)
run 'systemctl --user show clipper.service -p ActiveState,Result,NRestarts,ExecMainStatus'
NR_A=$(g 'systemctl --user show clipper.service -p NRestarts --value'); echo "NRestarts before drain $NR_B, 10 s after exit $NR_A" | tee -a "$LOG"; ACT=$(prop clipper.service ActiveState),$(prop clipper.service Result)
g "cat $ST/drain-report.json" > "$EV/7.7-drain-report.json"
sev stop_service_confirmation > "$EV/7.7-confirm.json"; sev stop_service_report > "$EV/7.7-shell-report.json"
cat "$EV/7.7-shell-report.json" | tee -a "$LOG"
save 7.7-journal-S1.json "$P journal $S1"; save 7.7-journal-S7.json "$P journal $S7"
run "systemctl --user show clipper-job-$JOB.service clipper-session-$S1.service clipper-session-$S7.service -p Id,ActiveState; pgrep -a clipper-shell"
sev stop_service_report_acknowledged > "$EV/7.7-ack.json"
check 7.7 "Cancel leaves the service untouched; confirmed, new work is refused (service_draining), the backtest is cancelled, each paper session ends through its end procedure ('drained' by the worker, sealed), the outcome is shown to the user and the service exits and is not restarted" \
  python3 - "$EV" "$SPID_B" "$SPID_C" "$DRAINS_C" "$STARTS_EXIT" "$STARTS_LATER" "$ACT" "$JOB" "$S1" "$S7" "$SHELL2" <<'EOF'
import json, sys, os
ev = sys.argv[1]; L = lambda f: json.load(open(os.path.join(ev, f)))
spid_b, spid_c, drains_c, starts_exit, starts_later, act, job, s1, s7, shell2 = sys.argv[2:]
rep, sh = L("7.7-drain-report.json"), L("7.7-shell-report.json")
sess = {p["session"]: p for p in rep["paper_sessions"]}
def drained(s):
    j = L(f"7.7-journal-{s}.json")
    return [(t["status"], t["written_by"]) for t in j["terminal"]] == [("drained", "worker")] and len(j["seal"]) == 1
ok = (L("7.7-cancel.json")["detail"]["confirmed"] is False and spid_b == spid_c and drains_c == "0" and
      L("7.7-confirm.json")["detail"]["confirmed"] is True and
      L("7.7-job-during-drain.json")["body"]["error"] == "service_draining" and
      L("7.7-session-during-drain.json")["body"]["error"] == "service_draining" and
      [b["job_id"] for b in rep["backtests_cancelled"]] == [job] and set(sess) == {s1, s7} and
      rep["outcome"] == "drained" and sh["detail"]["outcome"] == "drained" and int(sh["shell_pid"]) == int(shell2) and
      drained("S1") and drained("S7") and
      all(p["drained"] for p in rep["paper_sessions"]) and L("7.7-ack.json")["event"] == "stop_service_report_acknowledged" and
      act == "inactive,success" and starts_exit == starts_later)   # no service start after the drain's exit
sys.exit(0 if ok else 1)
EOF

step "7.6c a lock path replaced under a running worker: refused by adoption and by takeover; no terminal state is reported"
run 'echo "{\"launch_timeout_seconds\": 15, \"allow_faults\": true}" > ~/.config/clipper/spike.json; clipper service start'; svc_up
S6=$(newsess --seconds 3600); sleep 3; echo "S6=$S6" | tee -a "$LOG"
run "ls -i $SD/$S6.lock; cp $SD/$S6.lock $SD/$S6.lock.new && mv $SD/$S6.lock.new $SD/$S6.lock; ls -i $SD/$S6.lock"; sleep 3
run 'systemctl --user restart clipper.service'; svc_up
lastev adoption_refused "$S6" > "$EV/7.6c-adoption.json"; cat "$EV/7.6c-adoption.json" | tee -a "$LOG"
run "systemctl --user kill -s SIGKILL clipper-session-$S6.service"; sleep 5
lastev takeover_refused "$S6" > "$EV/7.6c-takeover.json"; cat "$EV/7.6c-takeover.json" | tee -a "$LOG"
save 7.6c-journal.json "$P journal $S6"; save 7.6c-session.json "$P session $S6"
check 7.6c "replaced lock path: the worker records it; adoption is refused (lease_held false: lease_path_replaced); after the worker dies takeover is refused (lease_path_replaced); the session stays fenced, journal unsealed, no terminal reported" \
  python3 - "$EV/7.6c-adoption.json" "$EV/7.6c-takeover.json" "$EV/7.6c-journal.json" "$EV/7.6c-session.json" <<'EOF'
import json, sys
a, t, j, s = (json.load(open(f)) for f in sys.argv[1:5])
ok = (a["failed"] == ["lease_held"] and a["lease_path"] == "lease_path_replaced" and a["invocation_ok"] and a["generation_ok"] and
      t["refusal"] == "lease_path_replaced" and t["unit_active_state"] == "inactive" and
      "lease_path_replaced" in j["events_by_kind"] and j["terminal"] == [] and j["seal"] == [] and
      s["session"]["status"] == "takeover_blocked:lease_path_replaced" and s["session"]["terminal"] is None)
sys.exit(0 if ok else 1)
EOF

# 7.6d runs after 7.7: it leaves a session quarantined on purpose (lease_path_replaced), which the drain rightly
# refuses to count as drained (run 4 evidence: m3-run4, outcome drained_with_interruptions).
step "7.6d lock path re-created (inode possibly reused) or replaced by another session's lock: refused by the nonce"
read -r SA LIDA < <(g "$GC clipper session start --seconds 120 --no-launch" | python3 -c "import json,sys; b=json.load(sys.stdin)['body']; print(b['session'], '%d:%d' % tuple(b['lease']))")
read -r SB LIDB < <(g "$GC clipper session start --seconds 120 --no-launch" | python3 -c "import json,sys; b=json.load(sys.stdin)['body']; print(b['session'], '%d:%d' % tuple(b['lease']))")
echo "SA=$SA ($LIDA) SB=$SB ($LIDB)" | tee -a "$LOG"
REUSED=no
for _ in 1 2 3 4 5 6; do   # delete and re-create; ext4 often hands back the freed inode number
  NEWINO=$(g "rm -f -- '${SD:?}/${SA:?}.lock' && touch '${SD:?}/${SA:?}.lock' && stat -c %i '${SD:?}/${SA:?}.lock'")
  [ "$NEWINO" = "${LIDA#*:}" ] && { REUSED=yes; break; }
done
echo "recorded inode ${LIDA#*:}, re-created inode $NEWINO, reused=$REUSED" | tee -a "$LOG"
run "$GC clipper session launch $SA | head -6"; sleep 4
save 7.6d-session-A.json "$P session $SA"; save 7.6d-journal-A.json "$P journal $SA"
g "grep '\"$SA\"' $ST/worker.log" > "$EV/7.6d-worker-log-A.jsonl"
run "mv '${SD:?}/${SB:?}.lock' '${SD:?}/${SA:?}.lock'; systemctl --user show clipper-session-$SA.service -p ActiveState"
SAW="$PY -I -m clipper_spike.session_worker $SA 1 $(j "$EV/7.6d-session-A.json" "'%d:%d:%s' % (d['session']['lease_dev'], d['session']['lease_ino'], d['session']['lease_nonce'])") {}"
RC_MV=$(g "systemd-run --user --wait --collect --quiet --unit=clipper-c7-moved $SAW >/dev/null 2>&1; echo \$?")
g "grep '\"$SA\"' $ST/worker.log" > "$EV/7.6d-worker-log-A.jsonl"; cat "$EV/7.6d-worker-log-A.jsonl" >> "$LOG"
echo "reused=$REUSED rc after mv=$RC_MV" | tee -a "$LOG"
check 7.6d "a re-created lock file (inode number reused: $REUSED) and another session's lock moved over the path are both refused (lease_path_replaced) before any journal write; with inode reuse the nonce is what refuses it" \
  python3 - "$EV/7.6d-worker-log-A.jsonl" "$EV/7.6d-journal-A.json" "$REUSED" "$RC_MV" <<'EOF'
import json, sys
ref = [json.loads(l) for l in open(sys.argv[1]) if '"worker_refused"' in l]
j = json.load(open(sys.argv[2]))
reused = sys.argv[3] == "yes"
ok = (len(ref) == 2 and all(r["reason"] == "lease_path_replaced" for r in ref) and j["generations"] == [] and
      sys.argv[4] == "66" and (not reused or "nonce" in ref[0]["detail"]))
print("7.6d refusals:", [r["detail"] for r in ref])
sys.exit(0 if ok else 1)
EOF

step "7.8 orderly reboot (D34) with two sessions: one whose stop procedure completes, one that overruns TimeoutStopSec"
# D34 (overview §4 amended): an orderly reboot runs the stop procedure; when it completes the worker's own clean
# terminal stands ('stopped', system_shutdown) and the next start only repairs app.db. A stop that overruns
# TimeoutStopSec is SIGKILLed; the next start takes over and records 'interrupted' (reboot). (7.8o)
S8=$(newsess --seconds 3600); S8O=$(newsess --seconds 3600 --fault stop_overrun); sleep 6
echo "S8=$S8 (completes) S8O=$S8O (overruns)" | tee -a "$LOG"
E_B=$(lastid "$S8"); EO_B=$(lastid "$S8O"); BOOT_B=$(g 'cat /proc/sys/kernel/random/boot_id'); T_R=$(g 'date +%s')
run "systemctl --user show clipper-session-$S8.service clipper-session-$S8O.service -p Id,ActiveState,TimeoutStopUSec; systemctl show user@\$(id -u).service -p TimeoutStopUSec"
run 'sudo systemctl reboot' || true
BOOT_A=$BOOT_B
for _ in $(seq 1 60); do sleep 5; BOOT_A=$(g 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null) && [ -n "$BOOT_A" ] && [ "$BOOT_A" != "$BOOT_B" ] && break; done
[ "$BOOT_A" != "$BOOT_B" ] || { echo "FATAL: guest did not come back" | tee -a "$LOG"; exit 1; }
# the whole shutdown, from just before the reboot request (pass-2 review: tail -n would miss a long stop)
g "sudo journalctl -b -1 -o short-iso --no-pager --since @$((T_R - 5))" > "$EV/7.8-shutdown-system-journal.log"
g "journalctl --user -b -1 -o short-iso --no-pager --since @$((T_R - 5))" > "$EV/7.8-shutdown-user-journal.log"
cat "$EV/7.8-shutdown-user-journal.log" "$EV/7.8-shutdown-system-journal.log" | grep -E "clipper-session-($S8|$S8O)" | sort -u | tee "$EV/7.8-session-units-shutdown.log" | tee -a "$LOG"
save 7.8-intent-before-start.json "$P session $S8"; save 7.8o-intent-before-start.json "$P session $S8O"
run "systemctl --user show clipper.service clipper-session-$S8.service -p Id,ActiveState,LoadState"
run 'clipper service start'; svc_up; sleep 3
lastev takeover "$S8" > "$EV/7.8-takeover.json"; lastev takeover_repair_only "$S8" > "$EV/7.8-takeover-repair-only.json"
lastev takeover "$S8O" > "$EV/7.8o-takeover.json"
cat "$EV/7.8-takeover-repair-only.json" "$EV/7.8o-takeover.json" | tee -a "$LOG"
g "grep -E 'stop_context|worker_terminal|fault_stop_overrun' $ST/worker.log | grep -E '$S8|$S8O'" > "$EV/7.8-worker-stop.jsonl"; cat "$EV/7.8-worker-stop.jsonl" | tee -a "$LOG"
save 7.8-journal.json "$P journal $S8"; save 7.8o-journal.json "$P journal $S8O"; save 7.8-integrity.json "$P integrity"
save 7.8-session-after-start.json "$P session $S8"; save 7.8o-session-after-start.json "$P session $S8O"
lastev takeover_refused "$S6" > "$EV/7.8-S6-still-refused.json"
echo "boot $BOOT_B -> $BOOT_A; last events before reboot: S8 $E_B, S8O $EO_B" | tee -a "$LOG"
check 7.8 "orderly reboot, stop procedure completes (D34): SIGTERM from the stopping system; the worker writes its clean terminal ('stopped', system_shutdown) and seals before the reboot; the next start only repairs app.db (no takeover) to ended:stopped; every pre-reboot event kept; databases pass integrity_check" \
  python3 - "$EV/7.8-intent-before-start.json" "$EV/7.8-takeover.json" "$EV/7.8-takeover-repair-only.json" "$EV/7.8-journal.json" \
            "$EV/7.8-session-after-start.json" "$EV/7.8-integrity.json" "$EV/7.8-worker-stop.jsonl" "$E_B" "$BOOT_B" "$BOOT_A" "$S8" <<'EOF'
import json, sys
a = sys.argv
i = json.load(open(a[1])); took = open(a[2]).read().strip(); r = json.load(open(a[3])); j = json.load(open(a[4]))
after = json.load(open(a[5])); integ = json.load(open(a[6])); e_b = int(a[8]); s8 = a[11]
ws = [json.loads(l) for l in open(a[7]) if l.strip()]
ctx = [w for w in ws if w["event"] == "stop_context" and w.get("session") == s8]
ok = (a[9] != a[10] and i["intents"][0]["state"] == "running" and i["intents"][0]["boot_id"] == a[9] and
      ctx and ctx[-1]["system"] == "stopping" and
      [(x["status"], x["reason"], x["written_by"]) for x in j["terminal"]] == [("stopped", "system_shutdown", "worker")] and
      j["terminal"][0]["last_event_id"] >= e_b and len(j["seal"]) == 1 and
      took == "" and r["terminal"]["status"] == "stopped" and r["unit_active_state"] == "inactive" and
      after["session"]["status"] == "ended:stopped" and set(integ.values()) == {"ok"})
print("7.8:", {"stop_context": ctx[-1] if ctx else None, "terminal": j["terminal"], "repair": r.get("event"), "after": after["session"]["status"]})
sys.exit(0 if ok else 1)
EOF
# Run 7 finding: on Ubuntu/Pop the systemd package's user@.service.d/timeout.conf sets the USER MANAGER's
# TimeoutStopSec=5, so on an orderly reboot the user manager is SIGKILLed (with every process left in it) after
# 5 s, before a unit's own TimeoutStopSec=30 can fire. Either kill counts as the overrun; which one is recorded.
check 7.8o "orderly reboot, stop procedure overruns its budget (D34): the worker began its stop (event committed) and was SIGKILLed with no terminal - by the unit's TimeoutStopSec or, first, by the user manager's own stop timeout; the next start takes over and records 'interrupted' (reboot) under the lease, every pre-reboot event kept, databases pass integrity_check" \
  python3 - "$EV/7.8o-intent-before-start.json" "$EV/7.8o-takeover.json" "$EV/7.8o-journal.json" "$EV/7.8o-session-after-start.json" \
            "$EV/7.8-integrity.json" "$EV/7.8-session-units-shutdown.log" "$EO_B" "$BOOT_B" "$S8O" \
            "$EV/7.8-worker-stop.jsonl" "$EV/7.8-shutdown-system-journal.log" <<'EOF'
import json, re, sys
a = sys.argv
i, t, j, after, integ = (json.load(open(f)) for f in a[1:6]); units = open(a[6]).read(); eo_b = int(a[7]); s = a[9]
fault_ev = j["events_by_kind"].get("fault_stop_overrun", 0)
ws = [json.loads(l) for l in open(a[10]) if l.strip()]
wpid = next((w["pid"] for w in ws if w["event"] == "fault_stop_overrun" and w["session"] == s), None)
system = open(a[11]).read()
by_unit = f"clipper-session-{s}.service: State 'stop-sigterm' timed out. Killing." in units
by_user_manager = bool(wpid) and re.search(rf"user@\d+\.service: Killing process {wpid} \(python\) with signal SIGKILL", system) is not None
killed = by_unit or by_user_manager
print("7.8o killed by:", "unit TimeoutStopSec" if by_unit else "user manager stop timeout" if by_user_manager else "NOT KILLED", "worker pid", wpid)
ok = (i["intents"][0]["state"] == "running" and i["intents"][0]["boot_id"] == a[8] and fault_ev == 1 and killed and
      t["reason"] == "reboot" and t["unit_active_state"] == "inactive" and t["lease_acquired"] and t["journal_generation"] == 1 and
      [(x["status"], x["reason"], x["written_by"]) for x in j["terminal"]] == [("interrupted", "reboot", "service-takeover")] and
      j["terminal"][0]["last_event_id"] == j["last_event"]["id"] and j["last_event"]["kind"] == "fault_stop_overrun" and
      j["terminal"][0]["last_event_id"] >= eo_b and len(j["seal"]) == 1 and
      after["session"]["status"] == "ended:interrupted" and set(integ.values()) == {"ok"})
print("7.8o:", {"fault_event": fault_ev, "killed_by_timeout": killed, "terminal": j["terminal"], "after": after["session"]["status"]})
sys.exit(0 if ok else 1)
EOF

step "7.8b hard reset (virsh reset: no SIGTERM reaches anything) with a session running; the next start takes over"
glogin   # the 7.8 reboot left only the greeter: S9 needs a live controller login
S9=$(newsess --seconds 3600); sleep 6; echo "S9=$S9" | tee -a "$LOG"
E_B=$(lastid "$S9"); BOOT_B=$(g 'cat /proc/sys/kernel/random/boot_id')
g "journalctl --user -b 0 -o short-iso --no-pager -u clipper.service -u 'clipper-session-*'" > "$EV/7.8b-user-units-boot-before-reset.log"
virsh -c $C reset clipper-0b | tee -a "$LOG"
BOOT_A=$BOOT_B
for _ in $(seq 1 60); do sleep 5; BOOT_A=$(g 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null) && [ -n "$BOOT_A" ] && [ "$BOOT_A" != "$BOOT_B" ] && break; done
[ "$BOOT_A" != "$BOOT_B" ] || { echo "FATAL: guest did not come back" | tee -a "$LOG"; exit 1; }
save 7.8b-intent-before-start.json "$P session $S9"
run 'clipper service start'; svc_up; sleep 3
lastev takeover "$S9" > "$EV/7.8b-takeover.json"; cat "$EV/7.8b-takeover.json" | tee -a "$LOG"
save 7.8b-journal.json "$P journal $S9"; save 7.8b-integrity.json "$P integrity"
echo "boot $BOOT_B -> $BOOT_A; S9 last event before reset $E_B" | tee -a "$LOG"
check 7.8b "hard reset: the intent is still 'running' with no unit; the next start takes over: 'interrupted' (reboot) under the lease, every pre-reset event seen kept, databases pass integrity_check" \
  python3 - "$EV/7.8b-intent-before-start.json" "$EV/7.8b-takeover.json" "$EV/7.8b-journal.json" "$EV/7.8b-integrity.json" "$E_B" "$BOOT_B" "$BOOT_A" <<'EOF'
import json, sys
i, t, j, integ = (json.load(open(f)) for f in sys.argv[1:5]); e_b = int(sys.argv[5])
ok = (sys.argv[6] != sys.argv[7] and i["intents"][0]["state"] == "running" and i["intents"][0]["boot_id"] == sys.argv[6] and
      t["reason"] == "reboot" and t["unit_active_state"] == "inactive" and t["lease_acquired"] and t["journal_generation"] == 1 and
      [(x["status"], x["reason"], x["written_by"]) for x in j["terminal"]] == [("interrupted", "reboot", "service-takeover")] and
      j["terminal"][0]["last_event_id"] >= e_b and len(j["seal"]) == 1 and set(integ.values()) == {"ok"})
sys.exit(0 if ok else 1)
EOF

step "evidence: logs, unit journal extracts, final listings"
g "cat $ST/lifecycle.log" > "$EV/lifecycle.log"; g "cat $ST/worker.log" > "$EV/worker.log"
g "cat $ST/shell-events.jsonl" > "$EV/shell-events.jsonl"; g "cat $ST/fence.log" > "$EV/fence.log"
g 'clipper sessions' > "$EV/sessions-final.json" 2>&1
g "journalctl --user -o short-iso -u clipper.service -u 'clipper-session-*' -u 'clipper-job-*' -u 'clipper-c7-*' -u clipper-shell-second --no-pager" > "$EV/journal-user-units-all-boots.log"
g "journalctl --user -o short-iso -b 0 -u clipper.service -u 'clipper-session-*' --no-pager" > "$EV/journal-user-units-after-reset.log"
g "cat ~/check7/shell-stderr.log" > "$EV/shell-stderr.log"
g "ls -li $SD" > "$EV/sessions-dir.txt"
echo; cat "$EV/check7-results.txt"

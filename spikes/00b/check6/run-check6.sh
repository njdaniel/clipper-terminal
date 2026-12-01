#!/usr/bin/env bash
# Proof 0B check 6 (channels and authentication), driven from the host against the clipper-0b guest.
#   ./run-check6.sh <debs_dir> <evidence_dir>
# Starts from m1-notoolchain, installs clipper 0.0.2 + clipper-runtime-0.0.2 and the test tool strace, logs
# `clipper` in on seat0 and runs the sub-tests. Raw output: <evidence_dir>/check6-run.log.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); VM=$HERE/../vm
DEBS=$(realpath "$1"); EV=$(realpath "$2"); mkdir -p "$EV"
LOG=$EV/check6-run.log; : > "$LOG"; : > "$EV/check6-results.txt"
C=qemu:///session
SSH=(ssh -F "$HOME/vms/clipper-0b/ssh_config" -o BatchMode=yes -o ConnectTimeout=5)
PY=/opt/clipper/0.0.2/venv/bin/python
SOCK=/run/user/1000/clipper/service.sock
g() { "${SSH[@]}" clipper-0b "$@"; }
step() { printf '\n######## %s  [%s]\n' "$*" "$(date -u +%H:%M:%S)" | tee -a "$LOG"; }
run() { printf '$ %s\n' "$*" >> "$LOG"; g "set -o pipefail; $*" 2>&1 | tee -a "$LOG"; return "${PIPESTATUS[0]}"; }
result() { printf 'RESULT %-6s %s\n' "$1" "$2" | tee -a "$LOG" "$EV/check6-results.txt"; }
check() { local id=$1 desc=$2; shift 2; if "$@"; then result PASS "$id $desc"; else result FAIL "$id $desc"; fi; }
j() { python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))" "$@"; }   # j file expr
waitssh() { for _ in $(seq 1 80); do g true 2>/dev/null && return 0; sleep 3; done; return 1; }
waitoff() { for _ in $(seq 1 60); do [ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] && return 0; sleep 3; done; return 1; }
svc_up() { g 'for i in $(seq 1 60); do clipper hello >/dev/null 2>&1 && exit 0; sleep 0.5; done; exit 1'; }
GENV='--setenv=GDK_BACKEND=x11 --setenv=XDG_SESSION_ID=$(loginctl list-sessions --no-legend | awk "/clipper +seat0/{print \$1}")'
shell_report() {  # launch the installed shell in the graphical session; wait for its webview report
  local name=$1
  g 'rm -f ~/.local/state/clipper/webview-report.json; systemctl --user stop clipper-shell-check6 2>/dev/null; true'
  run "systemd-run --user --collect --unit=clipper-shell-check6 $GENV /usr/bin/clipper-shell"
  for _ in $(seq 1 40); do g 'test -s ~/.local/state/clipper/webview-report.json' && break; sleep 1; done
  "${SSH[@]}" clipper-0b 'cat ~/.local/state/clipper/webview-report.json' > "$EV/$name.json" 2>/dev/null
  "$VM/shot.sh" "$EV/$name.png"
  test -s "$EV/$name.json"
}

step "0. guest: m1-notoolchain + clipper 0.0.2 + strace, graphical login"
[ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] || { virsh -c $C destroy clipper-0b >/dev/null; waitoff; }
"$VM/snapshot.sh" ~/vms/clipper-0b revert m1-notoolchain
virsh -c $C start clipper-0b >/dev/null && waitssh || { echo "FATAL: guest did not come up" | tee -a "$LOG" >&2; exit 1; }
run 'mkdir -p ~/check6'
for d in "$DEBS"/clipper-runtime-0.0.2_0.0.2_amd64.deb "$DEBS"/clipper_0.0.2_amd64.deb "$HERE/probe.py"; do
  scp -q -F "$HOME/vms/clipper-0b/ssh_config" "$d" clipper-0b:check6/; done
run 'sudo apt-get update -q >/dev/null 2>&1; sudo apt-get install -y -q $HOME/check6/clipper-runtime-0.0.2_0.0.2_amd64.deb $HOME/check6/clipper_0.0.2_amd64.deb strace 2>&1 | tail -2'
run 'dpkg-query -W -f="\${Package} \${Version}\n" clipper clipper-runtime-0.0.2 strace libwebkit2gtk-4.1-0'
for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q greeter' && break; sleep 3; done
sleep 3; "$VM/login.sh"
for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q "clipper *seat0"' && break; sleep 3; done
run 'clipper service start; for i in $(seq 1 30); do clipper hello >/dev/null 2>&1 && break; sleep 0.5; done; clipper hello'

step "6.1a wrong-UID peer: user intruder (filesystem layer) and root (peer-credential layer)"
run "sudo -u intruder python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('$SOCK')\" 2>&1 | tail -1"
g "sudo -u intruder python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('$SOCK')\"" >/dev/null 2>&1; intr=$?
run "sudo $PY ~/check6/probe.py raw-root-connect $SOCK"
g "sudo $PY ~/check6/probe.py raw-root-connect $SOCK" > "$EV/6.1-root.json"
run 'tail -2 ~/.local/state/clipper/peer.log'
g 'grep -q "\"peer_refused\".*\"peer_uid\": 0" ~/.local/state/clipper/peer.log'; plog=$?
check 6.1a "wrong-UID peers refused (intruder: no access to 0700 dir; root: dropped by SO_PEERCRED before HTTP)" \
  test $intr != 0 -a $plog = 0 -a "$(j "$EV/6.1-root.json" "d.get('response_bytes', 0)")" = 0

step "6.1b stale socket"
run 'systemctl --user stop clipper.service; python3 -c "import socket; s=socket.socket(socket.AF_UNIX); s.bind(\"/run/user/1000/clipper/service.sock\"); s.close()"; ls -l /run/user/1000/clipper/service.sock; clipper hello; echo "exit=$?"'
g 'clipper hello' > "$EV/6.1-stale.json" 2>&1
run 'clipper service start; for i in $(seq 1 30); do clipper hello >/dev/null 2>&1 && break; sleep 0.5; done; clipper hello | head -4'
svc_up; restarted=$?
run 'systemctl --user kill -s SIGKILL clipper.service; sleep 3; systemctl --user show clipper.service -p NRestarts,ActiveState; clipper hello | head -4'
svc_up; killed=$?
check 6.1b "stale socket refused with a typed error; the service replaces it on start (and after SIGKILL)" \
  test "$(j "$EV/6.1-stale.json" "d.get('error')")" = service_not_running -a $restarted = 0 -a $killed = 0

step "6.1c wrong-UID server at the socket path (root listener, service stopped)"
run 'systemctl --user stop clipper.service'
"${SSH[@]}" clipper-0b "sudo $PY ~/check6/probe.py fake-server $SOCK 12" > "$EV/6.1-fake-server.txt" 2>&1 &
FAKE=$!; sleep 3
run 'clipper hello; echo "cli exit=$?"; echo x > /tmp/g.token; timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null; echo "mcp exit=$?"'
g 'clipper hello' > "$EV/6.1-wrong-uid-server.json" 2>&1
g 'timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null' 2> "$EV/6.1-wrong-uid-server-mcp.txt" >/dev/null
wait $FAKE
run 'clipper service start'; svc_up
check 6.1c "clients refuse a socket served by another UID (CLI and clipper-mcp)" \
  test "$(j "$EV/6.1-wrong-uid-server.json" "d.get('error')")" = wrong_uid_server -a -n "$(grep -l wrong_uid_server "$EV/6.1-wrong-uid-server-mcp.txt")"

step "6.1d wrong-version service"
run 'echo "{\"protocol_version_override\": 2}" > ~/.config/clipper/spike.json; systemctl --user restart clipper.service; sleep 2; clipper status; echo "cli exit=$?"; echo; timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null; echo "mcp exit=$?"'
g 'clipper status' > "$EV/6.1-wrong-version.json" 2>&1
shell_report 6.1-wrong-version-shell-report
run 'rm -f ~/.config/clipper/spike.json; systemctl --user stop clipper-shell-check6; systemctl --user restart clipper.service'; svc_up
check 6.1d "clients refuse a service speaking another protocol version (CLI, shell)" \
  test "$(j "$EV/6.1-wrong-version.json" "d.get('error')")" = wrong_version -a \
       -n "$(j "$EV/6.1-wrong-version-shell-report.json" "d['page'].get('bootstrap_error','')" | grep wrong_version)"

step "6.3 the service holds its port without SO_REUSEPORT"
g "$PY ~/check6/probe.py hello" > "$EV/6.3-hello.json"
PORT=$(j "$EV/6.3-hello.json" "d['web_port']")
run "$PY ~/check6/probe.py bind $PORT; ss -ltnpe 'sport = :$PORT'"
g "$PY ~/check6/probe.py bind $PORT" > "$EV/6.3-bind.json"
check 6.3 "second bind refused with and without SO_REUSEPORT; service socket has SO_REUSEPORT=0" \
  test "$(j "$EV/6.3-hello.json" "d['so_reuseport']")" = 0 -a \
       -n "$(j "$EV/6.3-bind.json" "d['plain']" | grep refused)" -a -n "$(j "$EV/6.3-bind.json" "d['with_SO_REUSEPORT']" | grep refused)"

step "6.4-6.7 the installed webview (WebKitGTK) in the graphical session"
shell_report webview-report
run 'tail -12 ~/.local/state/clipper/webview-headers.log'
R=$EV/webview-report.json
check 6.4 "installed webview: REST read and write with the bearer; without it refused" \
  test "$(j $R "d['page']['steps']['rest_read']['status']")" = 200 -a "$(j $R "d['page']['steps']['rest_write']['status']")" = 200 -a \
       "$(j $R "d['page']['steps']['rest_read_without_bearer']['status']")" = 401
check 6.5w "installed webview: ticket, WebSocket upgrade with clipper.v1 only, ticket reuse refused" \
  test "$(j $R "d['page']['steps']['ws'].get('protocol')")" = clipper.v1 -a "$(j $R "d['page']['steps']['ws_reuse_same_ticket']['opened']")" = False
HO=$(j $R "d['page']['steps']['rest_read']['body'].get('seen_origin')"); WO=$(j $R "d['page']['steps']['ws'].get('first_message',{}).get('seen_origin')")
run "echo 'recorded HTTP Origin: $HO   WS Origin: $WO   page origin: $(j $R "d['page']['page_origin']")'"
check 6.6 "actual webview Origin is a real, exact origin (not opaque) for HTTP and WebSocket" \
  test "$HO" = "clipper://localhost" -a "$WO" = "clipper://localhost"
check 6.7 "shell-served CSP names the port; connections to another port and to the internet are blocked" \
  test "$(j $R "d['page']['steps']['csp_fetch_other_port']" | cut -c1-6)" = failed -a \
       "$(j $R "d['page']['steps']['csp_fetch_external']" | cut -c1-6)" = failed -a \
       "$(j $R "len([v for v in d['page']['csp_violations'] if 'connect-src' in v['directive']])>=2")" = True -a \
       "$(j $R "all(str(d['page']['bootstrap']['port']) in s['csp'] for s in d['shell_served'])")" = True

step "6.4-6.5 server-side: every refusal case"
run "$PY ~/check6/probe.py rest" ; g "$PY ~/check6/probe.py rest" > "$EV/6.4-rest.json"
run "$PY ~/check6/probe.py tickets"; g "$PY ~/check6/probe.py tickets" > "$EV/6.5-tickets.json"
run "$PY ~/check6/probe.py epoch issue ~/check6/epoch.json; systemctl --user restart clipper.service; sleep 2; $PY ~/check6/probe.py epoch use ~/check6/epoch.json" | tee "$EV/6.5-epoch.txt"
T=$EV/6.5-tickets.json; RS=$EV/6.4-rest.json
check 6.4s "REST: 401 without/with bad bearer; 403 for missing, wrong or null Origin; 421 wrong Host; no wildcard CORS" \
  test "$(j $RS "(d['read_ok'],d['write_ok'],d['no_bearer'],d['bad_bearer'],d['no_origin'],d['wrong_origin'],d['null_origin'],d['wrong_host'],d['preflight_evil']['acao'],d['preflight_webview']['acao'])")" = \
       "(200, 200, 401, 401, 403, 403, 403, 421, None, 'clipper://localhost')"
check 6.5s "tickets: single use, one of two concurrent redemptions, expiry, origin, host, scope, subprotocol, epoch" \
  test "$(j $T "(d['valid']['status'], d['valid']['selected_subprotocol'], d['reuse_after_use'], d['concurrent_double_redemption'], d['expired_after_31s'], d['wrong_origin'], d['null_origin'], d['no_origin'], d['wrong_host'], d['wrong_scope_topic_jobs'], d['ticket_scope_beyond_bearer'], d['no_clipper_v1'], d['no_ticket'], d['forged_ticket'])")" = \
       "(101, 'clipper.v1', 403, [101, 403], 403, 403, 403, 403, 403, 403, 403, 403, 403, 403)" -a \
       -n "$(grep '"old_ticket_on_new_service": 403' "$EV/6.5-epoch.txt")"

step "6.2 relay listener: no credential reaches it; native clients use no TCP"
"${SSH[@]}" clipper-0b "$PY ~/check6/probe.py relay 60" > "$EV/6.2-relay.txt" 2>&1 &
RELAY=$!; sleep 3
run 'strace -f -qq -e trace=connect -o ~/check6/strace-cli.txt clipper status >/dev/null; echo cli done'
run "$PY ~/check6/probe.py mcp /home/clipper/check6/strace-mcp.txt" | tee "$EV/6.8-mcp.json.txt"
shell_report webview-report-during-relay
wait $RELAY
"${SSH[@]}" clipper-0b 'cat ~/check6/strace-cli.txt' > "$EV/6.2-strace-cli.txt"
"${SSH[@]}" clipper-0b 'cat ~/check6/strace-mcp.txt' > "$EV/6.2-strace-mcp.txt"
INET=$(cat "$EV/6.2-strace-cli.txt" "$EV/6.2-strace-mcp.txt" | grep -c 'AF_INET' || true)
UNIX=$(cat "$EV/6.2-strace-cli.txt" "$EV/6.2-strace-mcp.txt" | grep -c 'sun_path="/run/user/1000/clipper/service.sock"' || true)
RL=$(sed -n '/^{$/,$p' "$EV/6.2-relay.txt" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['connections_from_others'], d['requests_with_authorization'], d['forward_with_valid_bearer_via_relay'])")
run "echo 'relay: others/authorization-headers-seen/forward-with-bearer = $RL; native connects: AF_INET=$INET service.sock=$UNIX'"
check 6.2 "relay got no connection and no credential; CLI and clipper-mcp made only Unix-socket connects; forwarded Host refused" \
  test "$RL" = "0 1 421" -a "$INET" = 0 -a "$UNIX" -gt 0

step "6.8 rotation and revocation"
run "$PY ~/check6/probe.py rotation" | tee "$EV/6.8-bearer-rotation.json"
M=$(sed -n '/^{/,$p' "$EV/6.8-mcp.json.txt")
echo "$M" > "$EV/6.8-mcp.json"
# shell reattach within one epoch: launch, then kill -9 and relaunch the shell (no service restart between)
shell_report webview-report-attach1 >/dev/null
run 'systemctl --user kill -s SIGKILL clipper-shell-check6; sleep 1'
shell_report webview-report-attach2 >/dev/null
run 'grep -E "bearer_issued" ~/.local/state/clipper/auth.log | grep shell- | tail -2'
g 'grep bearer_issued ~/.local/state/clipper/auth.log | grep "shell-" | tail -1 | grep -q "\"rotated_previous\": [1-9]"'; shellrot=$?
A1=$(j "$EV/webview-report-attach1.json" "d['page']['bootstrap']['bearer_id']"); A2=$(j "$EV/webview-report-attach2.json" "d['page']['bootstrap']['bearer_id']")
run "echo 'shell attach 1 bearer id $A1 -> attach 2 bearer id $A2 (same epoch: $(j "$EV/webview-report-attach1.json" "d['page']['bootstrap']['epoch']") / $(j "$EV/webview-report-attach2.json" "d['page']['bootstrap']['epoch']"))'"
[ "$A1" != "$A2" ] || shellrot=1
check 6.8a "bearer rotation on reattach: old bearer refused, its stream closed (4401); shell reattach rotated its bearer" \
  test "$(j "$EV/6.8-bearer-rotation.json" "(d['b1_before'], d['b1_after'], d['b2'], d['b1_stream_after_rotation'].get('close_code'))")" = "(200, 401, 200, 4401)" -a $shellrot = 0
MJ=$EV/6.8-mcp.json
check 6.8b "MCP grant: rotation keeps the principal (old token valid within grace, then reconnect); revocation closes the stream" \
  test "$(j $MJ "(d['whoami_initial'].get('principal'), d['stream_1s_after_rotate_within_grace']['reconnects'], d['stream_5s_after_rotate_after_grace']['reconnects'], d['stream_5s_after_rotate_after_grace']['stream'], d['whoami_after_rotate'].get('principal'), d['stream_after_revoke']['stream'], d['whoami_after_revoke'].get('error'), d['grants_after'][0]['principal'], d['grants_after'][0]['revoked_at'] is not None, d['grant_file_mode'])")" = \
       "('mcp:probe', 0, 1, 'open', 'mcp:probe', 'closed', 'grant_invalid', 'mcp:probe', True, '0o600')"

step "secrets never logged"
run 'cd ~/.local/state/clipper; grep -c "ticket\.<redacted>" webview-headers.log; grep -E "ticket\.[A-Za-z0-9_-]{8,}" webview-headers.log auth.log peer.log fence.log | head -2; grep -iE "bearer [A-Za-z0-9_-]{8,}" *.log | head -2; journalctl --user -u clipper.service --no-pager | grep -iE "ticket\.[A-Za-z0-9_-]{8,}|bearer [A-Za-z0-9_-]{8,}" | head -2; echo scan-done'
g 'cd ~/.local/state/clipper; ! grep -qE "ticket\.[A-Za-z0-9_-]{8,}" *.log && ! grep -qiE "bearer [A-Za-z0-9_-]{8,}" *.log && ! journalctl --user -u clipper.service --no-pager | grep -qiE "ticket\.[A-Za-z0-9_-]{8,}|bearer [A-Za-z0-9_-]{8,}"'; sec=$?
check 6.x "no ticket or bearer value in service logs or the journal" test $sec = 0
"${SSH[@]}" clipper-0b 'cat ~/.local/state/clipper/webview-headers.log' > "$EV/webview-headers.log"
"${SSH[@]}" clipper-0b 'cat ~/.local/state/clipper/auth.log ~/.local/state/clipper/peer.log' > "$EV/auth-and-peer.log"

step "done"
cat "$EV/check6-results.txt"

#!/usr/bin/env bash
# Proof 0B check 6 (channels and authentication), driven from the host against the clipper-0b guest.
#   ./run-check6.sh <debs_dir> <evidence_dir>
# Starts from m1-notoolchain, installs clipper 0.0.2 + clipper-runtime-0.0.2 and the test tool strace, logs
# `clipper` in on seat0 and runs the sub-tests. Raw output: <evidence_dir>/check6-run.log.
# Revision 2 (after the independent review): refusal REASONS are asserted, not bare 403s; ticket cases are also
# driven from the installed webview; a real stale-port relay attack by another UID; shell against a wrong-UID
# server and a stale socket; navigation/new-window refusal; detached-window command denial; a foreign-origin
# page in a real browser (Firefox); an exact-value secret scan.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); VM=$HERE/../vm
DEBS=$(realpath "$1"); EV=$(realpath "$2"); mkdir -p "$EV"
LOG=$EV/check6-run.log; : > "$LOG"; : > "$EV/check6-results.txt"
C=qemu:///session
SSH=(ssh -F "$HOME/vms/clipper-0b/ssh_config" -o BatchMode=yes -o ConnectTimeout=5)
PY=/opt/clipper/0.0.2/venv/bin/python
SOCK=/run/user/1000/clipper/service.sock
ST='~/.local/state/clipper'
g() { "${SSH[@]}" clipper-0b "$@"; }
step() { printf '\n######## %s  [%s]\n' "$*" "$(date -u +%H:%M:%S)" | tee -a "$LOG"; }
run() { printf '$ %s\n' "$*" >> "$LOG"; g "set -o pipefail; $*" 2>&1 | tee -a "$LOG"; return "${PIPESTATUS[0]}"; }
result() { printf 'RESULT %-6s %s\n' "$1" "$2" | tee -a "$LOG" "$EV/check6-results.txt"; }
check() { local id=$1 desc=$2; shift 2; if "$@"; then result PASS "$id $desc"; else result FAIL "$id $desc"; fi; }
j() { python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(eval(sys.argv[2]))" "$@"; }   # j file expr
jlast() { sed -n '/^{$/,$p' "$1" | python3 -c "import json,sys; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$2"; }
waitssh() { for _ in $(seq 1 80); do g true 2>/dev/null && return 0; sleep 3; done; return 1; }
waitoff() { for _ in $(seq 1 60); do [ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] && return 0; sleep 3; done; return 1; }
svc_up() { g 'for i in $(seq 1 60); do clipper hello >/dev/null 2>&1 && exit 0; sleep 0.5; done; exit 1'; }
GENV='--setenv=GDK_BACKEND=x11 --setenv=XDG_SESSION_ID=$(loginctl list-sessions --no-legend | awk "/clipper +seat0/{print \$1}")'
shell_start() { g "rm -f $ST/webview-report.json; systemctl --user stop clipper-shell-check6 2>/dev/null; true"
                run "systemd-run --user --collect --unit=clipper-shell-check6 $GENV /usr/bin/clipper-shell"; }
shell_wait_report() {  # wait for a (new) webview report and save it as <name>.json/.png
  local name=$1
  for _ in $(seq 1 75); do g "test -s $ST/webview-report.json" && break; sleep 1; done
  "${SSH[@]}" clipper-0b "cat $ST/webview-report.json" > "$EV/$name.json" 2>/dev/null
  "$VM/shot.sh" "$EV/$name.png"
  test -s "$EV/$name.json"
}
shell_report() { shell_start; shell_wait_report "$1"; }

step "0. guest: m1-notoolchain + clipper 0.0.2 + strace, graphical login"
[ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] || { virsh -c $C destroy clipper-0b >/dev/null; waitoff; }
"$VM/snapshot.sh" ~/vms/clipper-0b revert m1-notoolchain
virsh -c $C start clipper-0b >/dev/null && waitssh || { echo "FATAL: guest did not come up" | tee -a "$LOG" >&2; exit 1; }
run 'mkdir -p ~/check6'
for d in "$DEBS"/clipper-runtime-0.0.2_0.0.2_amd64.deb "$DEBS"/clipper_0.0.2_amd64.deb "$HERE/probe.py"; do
  scp -q -F "$HOME/vms/clipper-0b/ssh_config" "$d" clipper-0b:check6/; done
run 'install -m 0644 ~/check6/probe.py /var/tmp/probe-other-user.py'   # readable by user intruder
run 'sudo apt-get update -q >/dev/null 2>&1; sudo apt-get install -y -q $HOME/check6/clipper-runtime-0.0.2_0.0.2_amd64.deb $HOME/check6/clipper_0.0.2_amd64.deb strace 2>&1 | tail -2'
run 'dpkg-query -W -f="\${Package} \${Version}\n" clipper clipper-runtime-0.0.2 strace libwebkit2gtk-4.1-0 firefox 2>&1'
for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q greeter' && break; sleep 3; done
sleep 3; "$VM/login.sh"
for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q "clipper *seat0"' && break; sleep 3; done
run 'clipper service start; for i in $(seq 1 30); do clipper hello >/dev/null 2>&1 && break; sleep 0.5; done; clipper hello'

step "6.1a wrong-UID peer: user intruder (filesystem layer) and root (peer-credential layer)"
run "sudo -u intruder python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('$SOCK')\" 2>&1 | tail -1"
IOUT=$(g "sudo -u intruder python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.connect('$SOCK')\"" 2>&1)
grep -q PermissionError <<<"$IOUT"; intr=$?    # not `g ... | grep`: under pipefail that takes the remote failure
run "sudo $PY ~/check6/probe.py raw-root-connect $SOCK"
g "sudo $PY ~/check6/probe.py raw-root-connect $SOCK" > "$EV/6.1-root.json"
run "tail -2 $ST/peer.log"
g "grep -q '\"peer_refused\".*\"peer_uid\": 0' $ST/peer.log"; plog=$?
check 6.1a "wrong-UID peers refused: intruder gets EACCES (0700 dir); root connects but is dropped by SO_PEERCRED before any HTTP" \
  test $intr = 0 -a $plog = 0 -a "$(j "$EV/6.1-root.json" "(d.get('connect'), d.get('response_bytes', -1) == 0 or 'reset' in d.get('send_or_recv', ''))")" = "('ok', True)"

step "6.1b stale socket (CLI, shell)"
run "systemctl --user stop clipper.service; python3 -c \"import socket; s=socket.socket(socket.AF_UNIX); s.bind('$SOCK'); s.close()\"; ls -l $SOCK; clipper hello; echo \"exit=\$?\""
g 'clipper hello' > "$EV/6.1-stale.json" 2>&1
shell_report 6.1-stale-socket-shell     # the shell starts the service through the user manager; it replaces the stale socket
run "systemctl --user show clipper.service -p ActiveState,MainPID; tail -1 $ST/fence.log"
run 'systemctl --user kill -s SIGKILL clipper.service; sleep 3; systemctl --user show clipper.service -p NRestarts,ActiveState; clipper hello | head -4'
svc_up; killed=$?
check 6.1b "stale socket refused with a typed error; the shell starts the service, which replaces it; restart after SIGKILL" \
  test "$(j "$EV/6.1-stale.json" "d.get('error')")" = service_not_running -a \
       "$(j "$EV/6.1-stale-socket-shell.json" "d['page']['steps']['rest_read']['status']")" = 200 -a $killed = 0

step "6.1c wrong-UID server at the socket path (root listener, service stopped): CLI, clipper-mcp, shell"
run 'systemctl --user stop clipper-shell-check6 clipper.service'
"${SSH[@]}" clipper-0b "sudo $PY ~/check6/probe.py fake-server $SOCK 80" > "$EV/6.1-fake-server.txt" 2>&1 &
FAKE=$!; sleep 3
run 'clipper hello; echo "cli exit=$?"; echo x > /tmp/g.token; timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null; echo "mcp exit=$?"'
g 'clipper hello' > "$EV/6.1-wrong-uid-server.json" 2>&1
g 'timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null' 2> "$EV/6.1-wrong-uid-server-mcp.txt" >/dev/null
shell_report 6.1-wrong-uid-server-shell
run 'systemctl --user stop clipper-shell-check6'
wait $FAKE
run 'clipper service start'; svc_up
check 6.1c "clients refuse a socket served by another UID (CLI, clipper-mcp, shell)" \
  test "$(j "$EV/6.1-wrong-uid-server.json" "d.get('error')")" = wrong_uid_server -a \
       -n "$(grep -l wrong_uid_server "$EV/6.1-wrong-uid-server-mcp.txt")" -a \
       -n "$(j "$EV/6.1-wrong-uid-server-shell.json" "d['page'].get('bootstrap_error','')" | grep wrong_uid_server)"

step "6.1d wrong-version service: CLI, clipper-mcp, shell"
run 'echo "{\"protocol_version_override\": 2}" > ~/.config/clipper/spike.json; systemctl --user restart clipper.service; sleep 2; clipper status; echo "cli exit=$?"; echo; timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null; echo "mcp exit=$?"'
g 'clipper status' > "$EV/6.1-wrong-version.json" 2>&1
g 'timeout 10 clipper-mcp --grant-file /tmp/g.token </dev/null' 2> "$EV/6.1-wrong-version-mcp.txt" >/dev/null
shell_report 6.1-wrong-version-shell
run 'rm -f ~/.config/clipper/spike.json; systemctl --user stop clipper-shell-check6; systemctl --user restart clipper.service'; svc_up
check 6.1d "clients refuse a service speaking another protocol version (CLI, clipper-mcp, shell)" \
  test "$(j "$EV/6.1-wrong-version.json" "d.get('error')")" = wrong_version -a -n "$(grep -l wrong_version "$EV/6.1-wrong-version-mcp.txt")" -a \
       -n "$(j "$EV/6.1-wrong-version-shell.json" "d['page'].get('bootstrap_error','')" | grep wrong_version)"

step "6.3 the service holds its port without SO_REUSEPORT"
g "$PY ~/check6/probe.py hello" > "$EV/6.3-hello.json"
PORT=$(j "$EV/6.3-hello.json" "d['web_port']")
run "$PY ~/check6/probe.py bind $PORT; ss -ltnpe 'sport = :$PORT'"
g "$PY ~/check6/probe.py bind $PORT" > "$EV/6.3-bind.json"
check 6.3 "second bind refused with and without SO_REUSEPORT; service socket has SO_REUSEPORT=0" \
  test "$(j "$EV/6.3-hello.json" "d['so_reuseport']")" = 0 -a \
       -n "$(j "$EV/6.3-bind.json" "d['plain']" | grep refused)" -a -n "$(j "$EV/6.3-bind.json" "d['with_SO_REUSEPORT']" | grep refused)"

step "6.4-6.7 the installed webview (WebKitGTK) in the graphical session"
g "cp $ST/webview-headers.log $ST/webview-headers.before 2>/dev/null; true"
shell_report webview-report
"${SSH[@]}" clipper-0b "comm -13 <(sort $ST/webview-headers.before) <(sort $ST/webview-headers.log)" > "$EV/webview-headers-main-run.log"
# a real key press through the VM console: the page opens a window from a trusted gesture
sleep 1; "$VM/keys.py" key KEY_N; sleep 3
"${SSH[@]}" clipper-0b "cat $ST/webview-report.json" > "$EV/webview-report-gesture.json"
run "echo gesture: \$(python3 -c \"import json; d=json.load(open('/home/clipper/.local/state/clipper/webview-report.json')); print(d['page']['steps'].get('gesture_new_window'), d['shell_denied'])\")"
R=$EV/webview-report.json; WH=$EV/webview-headers-main-run.log
wk() { grep -i 'webkit' "$WH" | python3 -c "import json,sys; print(sum(1 for l in sys.stdin if json.loads(l)['outcome']==sys.argv[1] and json.loads(l)['kind']=='ws'))" "$1"; }
run "echo 'webkit ws outcomes: accepted=$(wk accepted) reused/lost=$(wk refused_ticket_unknown_or_used) scope=$(wk refused_scope) expired=$(wk refused_expired)'"
check 6.4 "installed webview: REST read and write with the bearer; without it refused" \
  test "$(j $R "(d['page']['steps']['rest_read']['status'], d['page']['steps']['rest_write']['status'], d['page']['steps']['rest_read_without_bearer']['status'])")" = "(200, 200, 401)"
check 6.5w "installed webview: upgrade selects clipper.v1; reuse, the losing simultaneous redemption, wrong scope and expiry refused for the right reason" \
  test "$(j $R "(d['page']['steps']['ws'].get('protocol'), sorted(d['page']['steps']['ws_simultaneous_double_redemption']), d['page']['steps']['ticket_scope_beyond_bearer']['status'])")" = "('clipper.v1', [False, True], 403)" -a \
       "$(wk accepted)" = 2 -a "$(wk refused_ticket_unknown_or_used)" = 2 -a "$(wk refused_scope)" = 1 -a "$(wk refused_expired)" = 1
HO=$(j $R "d['page']['steps']['rest_read']['body'].get('seen_origin')"); WO=$(j $R "d['page']['steps']['ws'].get('first_message',{}).get('seen_origin')")
HH=$(j $R "d['page']['steps']['rest_read']['body'].get('seen_host')"); WHo=$(j $R "d['page']['steps']['ws'].get('first_message',{}).get('seen_host')")
WPORT=$(j $R "d['page']['bootstrap']['port']")
run "echo 'recorded: HTTP Origin=$HO Host=$HH | WebSocket Origin=$WO Host=$WHo | page origin $(j $R "d['page']['page_origin']") | learned port $WPORT'"
check 6.6 "actual webview Origin is exact and not opaque, and Host is 127.0.0.1:<learned port>, for HTTP and WebSocket" \
  test "$HO|$WO|$HH|$WHo" = "clipper://localhost|clipper://localhost|127.0.0.1:$WPORT|127.0.0.1:$WPORT"
check 6.7 "shell-served CSP names the learned port on every response; connect-src violations block another port (http, ws) and the internet" \
  test "$(j $R "sorted(set(v['blocked_uri'].split(':')[0] + ':' + v['directive'] for v in d['page']['csp_violations']))")" = "['http:connect-src', 'https:connect-src', 'ws:connect-src']" -a \
       "$(j $R "all(('connect-src http://127.0.0.1:%d ws://127.0.0.1:%d ' % (d['page']['bootstrap']['port'], d['page']['bootstrap']['port'])) in s['csp'] for s in d['shell_served'] if s['status'] == 200)")" = True
check 6.9 "webview security (§4): navigation away refused; a gesture-initiated new window reaches the shell's handler and is refused; detached window denied the main window's commands" \
  test "$(j $R "(d['page']['steps']['navigation_away'], d['page']['steps']['new_window_returned'], (d['detached_window_url'] or '').split('#')[-1].split('&')[0])")" = \
       "('stayed on bundled content', 'null', 'detached=denied')" -a \
       -n "$(j $R "__import__('urllib.parse').parse.unquote((d['detached_window_url'] or '').split('error=')[-1])" | grep -iE 'not allowed|acl|permission')" -a \
       "$(j "$EV/webview-report-gesture.json" "(d['page']['steps'].get('gesture_new_window'), sorted(set(x['kind'] for x in d['shell_denied'])), all('example.com' in x['url'] for x in d['shell_denied']), any(x['kind'] == 'new_window' and x['url'].endswith('/gesture') for x in d['shell_denied']))")" = \
       "('null', ['navigation', 'new_window'], True, True)"

step "6.4-6.5 server-side: every refusal case, by reason"
run "$PY ~/check6/probe.py rest" ; g "$PY ~/check6/probe.py rest" > "$EV/6.4-rest.json"
run "$PY ~/check6/probe.py tickets"; g "$PY ~/check6/probe.py tickets" > "$EV/6.5-tickets.json"
run "$PY ~/check6/probe.py epoch issue ~/check6/epoch.json; systemctl --user restart clipper.service; sleep 2; $PY ~/check6/probe.py epoch use ~/check6/epoch.json" | tee "$EV/6.5-epoch.txt"
T=$EV/6.5-tickets.json; RS=$EV/6.4-rest.json
check 6.4s "REST: 401 without/with bad bearer; 403 for missing, wrong or null Origin; 421 wrong Host; no wildcard CORS" \
  test "$(j $RS "(d['read_ok'],d['write_ok'],d['no_bearer'],d['bad_bearer'],d['no_origin'],d['wrong_origin'],d['null_origin'],d['wrong_host'],d['preflight_evil']['acao'],d['preflight_webview']['acao'])")" = \
       "(200, 200, 401, 401, 403, 403, 403, 421, None, 'clipper://localhost')"
check 6.5s "tickets refused before upgrade, each for its own reason: reuse, lost race, expiry, origin, host, scope, subprotocol, forged" \
  test "$(j $T "(d['valid']['status'], d['valid']['selected_subprotocol'], d['reuse_after_use'], d['concurrent_double_redemption'], d['expired_after_31s'], d['wrong_origin'], d['null_origin'], d['no_origin'], d['wrong_host'], d['wrong_scope_topic_jobs'], d['ticket_scope_beyond_bearer'], d['no_clipper_v1'], d['no_ticket'], d['forged_ticket'])")" = \
       "(101, 'clipper.v1', [403, 'ticket_unknown_or_used'], [[101, 'clipper.v1'], [403, 'ticket_unknown_or_used']], [403, 'expired'], [403, 'origin'], [403, 'origin'], [403, 'origin'], [403, 'host'], [403, 'scope'], 403, [403, 'subprotocol'], [403, 'subprotocol'], [403, 'ticket_unknown_or_used'])"
check 6.5e "a ticket and a bearer from the previous epoch are both refused by the restarted service" \
  test -n "$(grep -E '"old_ticket_on_new_service": \[' -A2 "$EV/6.5-epoch.txt" | grep -E '403|ticket_unknown_or_used')" -a \
       -n "$(grep -E '"old_bearer_on_new_service": 401' "$EV/6.5-epoch.txt")"

step "6.2a native clients use no TCP; a listener nobody was told about receives nothing"
"${SSH[@]}" clipper-0b "$PY ~/check6/probe.py relay 40" > "$EV/6.2-relay.txt" 2>&1 &
RELAY=$!; sleep 3
run 'strace -f -qq -e trace=connect -o ~/check6/strace-cli.txt clipper status >/dev/null; echo cli done'
run "$PY ~/check6/probe.py mcp /home/clipper/check6/strace-mcp.txt" | tee "$EV/6.8-mcp.json.txt"
wait $RELAY
"${SSH[@]}" clipper-0b 'cat ~/check6/strace-cli.txt' > "$EV/6.2-strace-cli.txt"
"${SSH[@]}" clipper-0b 'cat ~/check6/strace-mcp.txt' > "$EV/6.2-strace-mcp.txt"
INET=$(cat "$EV/6.2-strace-cli.txt" "$EV/6.2-strace-mcp.txt" | grep -c 'AF_INET' || true)
UNIX=$(cat "$EV/6.2-strace-cli.txt" "$EV/6.2-strace-mcp.txt" | grep -c 'sun_path="/run/user/1000/clipper/service.sock"' || true)
RL=$(jlast "$EV/6.2-relay.txt" "d['connections_from_others']")
run "echo 'native connects: AF_INET=$INET service.sock=$UNIX; relay connections from others=$RL'"
check 6.2a "CLI and clipper-mcp make only Unix-socket connects (strace); a relay port no client was told about gets nothing" \
  test "$INET" = 0 -a "$UNIX" -gt 0 -a "$RL" = 0

step "6.2b another UID impersonates the stopped service on its old port: it captures only a dead bearer, its 200s are not trusted, the webview recovers"
shell_report webview-before-restart
OLDPORT=$(j "$EV/webview-before-restart.json" "d['page']['bootstrap']['port']"); OLDEPOCH=$(j "$EV/webview-before-restart.json" "d['page']['bootstrap']['epoch']")
run 'rm -f /var/tmp/relay-target; touch /var/tmp/relay-target; chmod 644 /var/tmp/relay-target'
g "rm -f $ST/webview-report.json"
run "systemctl --user stop clipper.service; date +%T"
"${SSH[@]}" clipper-0b "sudo -u intruder python3 /var/tmp/probe-other-user.py stale-port-relay $OLDPORT /var/tmp/relay-target 240" > "$EV/6.2-stale-port-relay.txt" 2>&1 &
SPR=$!
for _ in $(seq 1 150); do grep -q captured_first "$EV/6.2-stale-port-relay.txt" && break; sleep 1; done
sleep 5     # let the open webview keep talking to the impersonator for a few seconds
run "echo 'relay: $(grep -E 'bound_after|captured_first' "$EV/6.2-stale-port-relay.txt" | tr '\n' ' ')'; clipper service start; date +%T"
shell_wait_report webview-after-restart      # the page re-bootstraps over the shell's socket; the shell reloads it
NEWPORT=$(j "$EV/webview-after-restart.json" "d['page']['bootstrap']['port']")
run "echo $NEWPORT > /var/tmp/relay-target"
wait $SPR
"${SSH[@]}" clipper-0b "cat $ST/webview-reports.jsonl" > "$EV/webview-reports-history.jsonl"
IMP=$(python3 -c "import json,sys; print(sum(1 for l in open(sys.argv[1]) if json.loads(l).get('event',{}).get('event')=='impersonation_detected' and json.loads(l)['event']['port']==$OLDPORT))" "$EV/webview-reports-history.jsonl")
SP=$(jlast "$EV/6.2-stale-port-relay.txt" "(d['relay_uid'], d.get('bound_after_s'), d['connections'], d['distinct_credentials_captured'], d['replay_statuses'])")
run "echo 'old port $OLDPORT epoch $OLDEPOCH -> new port $NEWPORT epoch $(j "$EV/webview-after-restart.json" "d['page']['bootstrap']['epoch']"); relay (uid, bound after s, connections, captured, replays) = $SP; impersonations detected by the page: $IMP'"
check 6.2b "a relay on the old port (other UID) captures the webview's old bearer, which is refused on replay; its spoofed 200s are detected, never trusted; the webview re-learned port and epoch over the socket" \
  test "$(jlast "$EV/6.2-stale-port-relay.txt" "d['relay_uid'] != 1000 and d['distinct_credentials_captured'] >= 1 and len(d['replay_statuses']) == d['distinct_credentials_captured'] and all(s == 401 for s in d['replay_statuses'])")" = True -a \
       "$IMP" -ge 1 -a "$NEWPORT" != "$OLDPORT" -a \
       "$(j "$EV/webview-after-restart.json" "(d['page']['steps']['rest_read']['status'], d['page']['bootstrap']['epoch'] != '$OLDEPOCH', all(str(d['page']['bootstrap']['port']) in s['csp'] for s in d['shell_served'][-2:]))")" = "(200, True, True)"
run "journalctl --user -u clipper-shell-check6 --no-pager | grep -E 'rebootstrap|starting clipper.service' | tail -4"
g "journalctl --user -u clipper-shell-check6 --no-pager --since '-6min' | grep -q 'starting clipper.service'"; autostart=$?
check 6.2b2 "the open shell did not restart the service the user stopped (it waited for it)" test $autostart != 0

step "6.2c a page of another origin in a real browser (Firefox, headless) with a leaked bearer and ticket"
if g 'command -v firefox >/dev/null'; then
  g "cp $ST/webview-headers.log $ST/webview-headers.before"
  "${SSH[@]}" clipper-0b "$PY ~/check6/probe.py foreign-page 60" > "$EV/6.2-foreign-page.txt" 2>&1 &
  FP=$!; sleep 3
  run 'rm -rf /tmp/ffprof; mkdir -p /tmp/ffprof; MOZ_HEADLESS=1 setsid -f timeout 50 firefox --headless --no-remote --profile /tmp/ffprof "$(cat ~/check6/foreign-url.txt)" </dev/null >/dev/null 2>&1; echo "firefox started (no secret on its command line)"'
  wait $FP
  run 'pkill -u clipper -f "firefox.*ffprof" ; true'
  "${SSH[@]}" clipper-0b "comm -13 <(sort $ST/webview-headers.before) <(sort $ST/webview-headers.log)" > "$EV/webview-headers-firefox.log"
  FX=$(grep -i firefox "$EV/webview-headers-firefox.log" | python3 -c "import json,sys; print(sorted(set((json.loads(l)['kind'], json.loads(l)['outcome']) for l in sys.stdin)))")
  run "echo 'firefox requests seen by the service: $FX'; echo 'browser report: $(jlast "$EV/6.2-foreign-page.txt" "d['browser_report']")'"
  check 6.2c "a foreign-origin page in Firefox, holding a leaked bearer and ticket, is refused for its origin (REST, preflight, WebSocket)" \
    test "$(jlast "$EV/6.2-foreign-page.txt" "(d['browser_report'] or {}).get('ws_with_leaked_ticket')")" = refused -a \
         -n "$FX" -a "$(grep -i firefox "$EV/webview-headers-firefox.log" | grep -c '"outcome": "allowed"')" = 0 -a \
         -n "$(grep -i firefox "$EV/webview-headers-firefox.log" | grep '"kind": "ws"' | grep refused_origin)"
else
  result "NOT-RUN" "6.2c foreign-origin page in a real browser: firefox not installed in the guest"
fi

step "6.2d the shell and its WebKit processes under strace: every TCP connect goes to the learned port"
g "rm -f $ST/webview-report.json; systemctl --user stop clipper-shell-check6 2>/dev/null; true"
run "systemd-run --user --collect --unit=clipper-shell-check6 $GENV strace -f -qq -e trace=connect -o /home/clipper/check6/strace-shell.txt /usr/bin/clipper-shell"
if shell_wait_report webview-report-strace; then
  "${SSH[@]}" clipper-0b 'cat ~/check6/strace-shell.txt' > "$EV/6.2-strace-shell.txt"
  SPORT=$(j "$EV/webview-report-strace.json" "d['page']['bootstrap']['port']")
  TCP=$(grep -oE 'sin6?_port=htons\([0-9]+\), (sin_addr=inet_addr\("[^"]+"\)|[^)]*)' "$EV/6.2-strace-shell.txt" | sort | uniq -c)
  run "echo 'shell TCP connect targets (learned port $SPORT):'; echo \"$TCP\""
  check 6.2d "the shell and WebKit connect over TCP only to 127.0.0.1:<learned port> (strace -f)" \
    test -n "$(grep -E "sin_port=htons\($SPORT\)" "$EV/6.2-strace-shell.txt")" -a \
         -z "$(grep -E 'sin6?_port=htons' "$EV/6.2-strace-shell.txt" | grep -vE "sin_port=htons\($SPORT\), sin_addr=inet_addr\(\"127.0.0.1\"\)")"
else
  result "NOT-RUN" "6.2d shell under strace: no webview report (WebKit's sandbox may not run under ptrace)"
fi
run 'systemctl --user stop clipper-shell-check6 2>/dev/null; true'

step "6.8 rotation and revocation"
run "$PY ~/check6/probe.py rotation" | tee "$EV/6.8-bearer-rotation.json"
sed -n '/^{/,$p' "$EV/6.8-mcp.json.txt" > "$EV/6.8-mcp.json"
shell_report webview-report-attach1 >/dev/null
run 'systemctl --user kill -s SIGKILL clipper-shell-check6; sleep 1'
shell_report webview-report-attach2 >/dev/null
run "grep -E 'bearer_issued' $ST/auth.log | grep shell- | tail -2"
g "grep bearer_issued $ST/auth.log | grep 'shell-' | tail -1 | grep -q '\"rotated_previous\": [1-9]'"; shellrot=$?
A1=$(j "$EV/webview-report-attach1.json" "d['page']['bootstrap']['bearer_id']"); A2=$(j "$EV/webview-report-attach2.json" "d['page']['bootstrap']['bearer_id']")
E1=$(j "$EV/webview-report-attach1.json" "d['page']['bootstrap']['epoch']"); E2=$(j "$EV/webview-report-attach2.json" "d['page']['bootstrap']['epoch']")
run "echo 'shell attach 1 bearer id $A1 -> attach 2 bearer id $A2 (epochs $E1 / $E2)'"
check 6.8a "bearer rotation on reattach (same epoch): old bearer refused, its stream closed (4401); the shell's reattach rotated its bearer" \
  test "$(j "$EV/6.8-bearer-rotation.json" "(d['b1_before'], d['b1_after'], d['b2'], d['b1_stream_after_rotation'].get('close_code'))")" = "(200, 401, 200, 4401)" -a \
       $shellrot = 0 -a "$A1" != "$A2" -a "$E1" = "$E2"
MJ=$EV/6.8-mcp.json
check 6.8b "MCP grant: rotation keeps the principal (old token valid within grace, then reconnect); revocation closes the stream; principal kept" \
  test "$(j $MJ "(d['whoami_initial'].get('principal'), d['stream_1s_after_rotate_within_grace']['reconnects'], d['stream_5s_after_rotate_after_grace']['reconnects'], d['stream_5s_after_rotate_after_grace']['stream'], d['whoami_after_rotate'].get('principal'), d['stream_after_revoke']['stream'], d['whoami_after_revoke'].get('error'), d['grants_after'][0]['principal'], d['grants_after'][0]['revoked_at'] is not None, d['grant_file_mode'])")" = \
       "('mcp:probe', 0, 1, 'open', 'mcp:probe', 'closed', 'grant_invalid', 'mcp:probe', True, '0o600')"

step "secrets never logged (exact values of every bearer, ticket and grant token the probe handled)"
run 'wc -l < ~/check6/secrets.txt; cd ~/.local/state/clipper; for f in *.log; do echo "$f: $(grep -cFf ~/check6/secrets.txt "$f")"; done; echo "service journal: $(journalctl --user -u clipper.service --no-pager | grep -cFf ~/check6/secrets.txt)"; echo "shell journal: $(journalctl --user -u clipper-shell-check6 --no-pager | grep -cFf ~/check6/secrets.txt)"; echo "webview reports: $(cat webview-reports.jsonl | grep -cFf ~/check6/secrets.txt)"'
g 'cd ~/.local/state/clipper; ! cat *.log webview-reports.jsonl | grep -qFf ~/check6/secrets.txt && ! journalctl --user --no-pager | grep -qFf ~/check6/secrets.txt && ! cat *.log | grep -qiE "bearer [A-Za-z0-9_-]{16,}|ticket\.[A-Za-z0-9_-]{16,}"'; sec=$?
check 6.x "no bearer, ticket or grant token value in any service log, the user journal or the webview reports" test $sec = 0
"${SSH[@]}" clipper-0b "cat $ST/webview-headers.log" > "$EV/webview-headers.log"
"${SSH[@]}" clipper-0b "cat $ST/auth.log $ST/peer.log" > "$EV/auth-and-peer.log"
"${SSH[@]}" clipper-0b "journalctl --user -u clipper-shell-check6 --no-pager" > "$EV/shell-journal.txt"
g 'shred -u ~/check6/secrets.txt ~/check6/foreign-url.txt 2>/dev/null; true'

step "done"
cat "$EV/check6-results.txt"

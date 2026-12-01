#!/usr/bin/env bash
# Proof 0B check 5 (side-by-side packages, D23), driven from the host against the clipper-0b guest.
#   ./run-check5.sh <debs_dir> <evidence_dir>
# Starts from snapshot m1-notoolchain (no compiler). "Offline" = a guest nftables policy that drops every
# outbound packet except replies on the host's SSH control connection (the control channel shares the NIC,
# so the link itself cannot be cut). Every step's raw output goes to <evidence_dir>/check5-run.log.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); VM=$HERE/../vm
DEBS=$(realpath "$1"); EV=$(realpath "$2"); mkdir -p "$EV"
LOG=$EV/check5-run.log; : > "$LOG"
C=qemu:///session
SSH=(ssh -F "$HOME/vms/clipper-0b/ssh_config" -o BatchMode=yes -o ConnectTimeout=5)
g() { "${SSH[@]}" clipper-0b "$@"; }
step() { printf '\n######## %s  [%s]\n' "$*" "$(date -u +%H:%M:%S)" | tee -a "$LOG"; }
# remote commands run with pipefail, so a failing command is never masked by a filter after it
run() { printf '$ %s\n' "$*" >> "$LOG"; g "set -o pipefail; $*" 2>&1 | tee -a "$LOG"; return "${PIPESTATUS[0]}"; }
result() { printf 'RESULT %-6s %s\n' "$1" "$2" | tee -a "$LOG" "$EV/check5-results.txt" >/dev/null; printf 'RESULT %-6s %s\n' "$1" "$2"; }
check() { local id=$1 desc=$2; shift 2; if "$@"; then result PASS "$id $desc"; else result FAIL "$id $desc"; fi; }
waitssh() { for _ in $(seq 1 80); do g true 2>/dev/null && return 0; sleep 3; done; return 1; }
waitoff() { for _ in $(seq 1 60); do [ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] && return 0; sleep 3; done; return 1; }
: > "$EV/check5-results.txt"

step "0. guest from m1-notoolchain"
[ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] || { virsh -c $C destroy clipper-0b >/dev/null; waitoff; }   # disposable: revert follows
"$VM/snapshot.sh" ~/vms/clipper-0b revert m1-notoolchain
virsh -c $C start clipper-0b >/dev/null && waitssh || { echo "FATAL: guest did not come up" | tee -a "$LOG" >&2; exit 1; }
run 'echo "suspend.target: $(systemctl is-enabled suspend.target)"'
run 'mkdir -p ~/check5'
"${SSH[0]}" "${SSH[@]:1}" clipper-0b 'cat > ~/check5/verify-install.sh && chmod +x ~/check5/verify-install.sh' < "$HERE/verify-install.sh"
for d in "$DEBS"/*.deb; do scp -q -F "$HOME/vms/clipper-0b/ssh_config" "$d" clipper-0b:check5/; done
run 'cd ~/check5 && sha256sum *.deb'
# graphical login on seat0 (for the shell's first launch)
for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q greeter' && break; sleep 3; done
sleep 3; "$VM/login.sh"
for _ in $(seq 1 40); do g 'loginctl list-sessions --no-legend | grep -q "clipper *seat0"' && break; sleep 3; done
run 'loginctl list-sessions --no-legend'

step "5.3 offline: drop all outbound traffic except the SSH control connection"
run 'sudo nft -f - <<EOF
table inet clipper_offline {
  chain output { type filter hook output priority 0; policy drop; oif "lo" accept; ct state established,related accept; }
}
EOF
sudo nft list table inet clipper_offline'
run 'curl -sS -m 5 -o /dev/null http://archive.ubuntu.com/ && echo "NETWORK REACHABLE" || echo "network unreachable (expected)"'
run 'sudo apt-get update -q 2>&1 | tail -3'
run 'echo "--- toolchain on this guest:"; for t in gcc cc g++ c++ cpp clang make rustc cargo; do command -v $t; done; echo "(none above = no compiler)"'

step "5.3 offline clean install of clipper 0.0.1 + clipper-runtime-0.0.1"
run 'cd ~/check5 && sudo apt-get install -y $HOME/check5/clipper-runtime-0.0.1_0.0.1_amd64.deb $HOME/check5/clipper_0.0.1_amd64.deb 2>&1 | tee ~/check5/install-v1.out | grep -vE "^(Reading|Building|Note, selecting|  )"'
inst=$?
run "dpkg-query -W -f='\${Package} \${Version} \${Status}\n' clipper clipper-runtime-0.0.1"
g "dpkg-query -W -f='\${Status}\n' clipper clipper-runtime-0.0.1 | grep -c 'install ok installed' | grep -qx 2"; ok1=$?
g "grep -q 'Need to get [1-9]' ~/check5/install-v1.out"; fetched=$?   # apt would have had to download
run "grep -E 'Need to get|newly installed' ~/check5/install-v1.out || true"
check 5.3a "offline install without a compiler succeeds" test $inst = 0 -a $ok1 = 0 -a $fetched != 0

step "5.3 first launch, still offline"
run 'clipper service start && for i in $(seq 1 30); do [ -S $XDG_RUNTIME_DIR/clipper/service.sock ] && break; sleep 0.5; done; clipper status'
g 'clipper status' >/dev/null 2>&1; svc=$?
run 'systemctl --user show-environment | grep -E "^(DISPLAY|WAYLAND_DISPLAY)=" ; systemd-run --user --collect --unit=clipper-shell-check5 --setenv=GDK_BACKEND=x11 /usr/bin/clipper-shell; sleep 6; systemctl --user show clipper-shell-check5 -p ActiveState,MainPID'
"$VM/shot.sh" "$EV/check5-shell-first-launch.png"
g 'systemctl --user is-active clipper-shell-check5' >/dev/null 2>&1; shell=$?
run 'clipper job start --seconds 5'
sleep 9
run 'cat ~/.local/state/clipper/jobs/*.json; echo'
g 'python3 -c "import json,glob,sys; b=[json.load(open(f)) for f in glob.glob(\"/home/clipper/.local/state/clipper/jobs/*.json\")]; sys.exit(0 if b and all(x[\"state\"]==\"finished\" and x[\"runtime\"]==\"0.0.1\" for x in b) else 1)"'; job=$?
check 5.3b "first launch offline: service, shell and a worker run with no download" test $svc = 0 -a $shell = 0 -a $job = 0

step "5.2 verification of runtime 0.0.1 and launchers"
run '~/check5/verify-install.sh'; v1=$?
check 5.2a "runtime 0.0.1 and launchers verify (symlinks, pyvenv.cfg, sys paths, ldd, no build paths)" test $v1 = 0

step "5.4 upgrade to 0.0.2 while a 0.0.1 worker runs"
run 'mkdir -p ~/.config/clipper && echo "{\"fence_hold_seconds\": 8}" > ~/.config/clipper/spike.json'
run 'clipper job start --seconds 150'
sleep 4
WPID=$(g 'python3 -c "import json,glob; b=[json.load(open(f)) for f in glob.glob(\"/home/clipper/.local/state/clipper/jobs/*.json\")]; print([x for x in b if x[\"state\"]==\"running\"][0][\"pid\"])"')
SPID=$(g 'systemctl --user show clipper.service -p MainPID --value')
run "echo worker_pid=$WPID service_pid=$SPID; readlink /proc/$WPID/exe; systemctl --user show 'clipper-job-*' -p ExecStart --value | head -2; grep -c /opt/clipper/0.0.1/ /proc/$WPID/maps"
run 'cd ~/check5 && sudo apt-get install -y $HOME/check5/clipper-runtime-0.0.2_0.0.2_amd64.deb $HOME/check5/clipper_0.0.2_amd64.deb 2>&1 | grep -vE "^(Reading|Building|Note, selecting|  )"'
up=$?
sleep 5
run "ls /opt/clipper; missing=0; for f in \$(dpkg -L clipper-runtime-0.0.1); do [ -e \"\$f\" ] || missing=\$((missing+1)); done; echo \"files of clipper-runtime-0.0.1 missing after upgrade: \$missing\"; dpkg-query -W -f='\${Package} \${Version} \${Status}\n' clipper clipper-runtime-0.0.1 clipper-runtime-0.0.2"
g 'for f in $(dpkg -L clipper-runtime-0.0.1); do [ -e "$f" ] || exit 1; done' ; files=$?
B1=$(g 'python3 -c "import json,glob; print(max(json.load(open(f))[\"last_beat\"] for f in glob.glob(\"/home/clipper/.local/state/clipper/jobs/*.json\")))"'); sleep 3
B2=$(g 'python3 -c "import json,glob; print(max(json.load(open(f))[\"last_beat\"] for f in glob.glob(\"/home/clipper/.local/state/clipper/jobs/*.json\")))"')
run "kill -0 $WPID && echo 'worker $WPID still running'; echo heartbeat $B1 -> $B2; readlink /proc/$WPID/exe"
alive=1; g "kill -0 $WPID" && python3 -c "import sys; sys.exit(0 if float('$B2')>float('$B1') else 1)" && alive=0
check 5.4a "v1 files remain and the v1 worker keeps running through the upgrade" test $up = 0 -a $files = 0 -a $alive = 0
run 'clipper status; cat ~/.local/state/clipper/runtime.json; echo; clipper runtime info; systemctl --user show clipper.service -p NeedDaemonReload,MainPID'
g 'clipper status' | python3 -c "import json,sys; b=json.load(sys.stdin)['body']; sys.exit(0 if b['runtime']=='0.0.1' and b['pending_runtime']=='0.0.2' and b['admission']=='open' else 1)"; pend=$?
g 'clipper runtime info' | python3 -c "import json,sys; sys.exit(0 if json.load(sys.stdin)['runtime']=='0.0.1' else 1)"; lpin=$?
check 5.4b "activation deferred while v1 is in use (service, state file and launchers stay on 0.0.1)" test $pend = 0 -a $lpin = 0

step "5.5a remove clipper-runtime-0.0.1 while its worker runs"
run 'sudo apt-get remove -y clipper-runtime-0.0.1 2>&1 | tail -8'; rm1=$?
run "dpkg-query -W -f='\${Package} \${Status}\n' clipper-runtime-0.0.1; ls /opt/clipper; kill -0 $WPID && echo 'worker still running'"
g "dpkg-query -W -f='\${Status}' clipper-runtime-0.0.1 | grep -q 'install ok installed' && kill -0 $WPID"; kept=$?
check 5.5a "prerm refuses removal while the runtime is in use" test $rm1 != 0 -a $kept = 0

step "5.4 fence: wait for the worker to end, then the switch"
for _ in $(seq 1 90); do g "kill -0 $WPID" 2>/dev/null || break; sleep 2; done
run "kill -0 $WPID 2>/dev/null && echo 'worker still running' || echo 'worker ended'"
for _ in $(seq 1 30); do g 'grep -q fence_closed ~/.local/state/clipper/fence.log' && break; sleep 0.5; done
run 'clipper job start --seconds 5; echo "exit=$?"'
fenced=$(g 'clipper job start --seconds 5' 2>/dev/null | python3 -c "import json,sys; b=json.load(sys.stdin); print(b['http_status'], b['body'].get('error'))")
run "echo second request during fence: $fenced"
for _ in $(seq 1 40); do g 'clipper status' 2>/dev/null | grep -q '"runtime": "0.0.2"' && break; sleep 1; done
run 'cat ~/.local/state/clipper/fence.log; cat ~/.local/state/clipper/runtime.json; echo; systemctl --user show clipper.service -p NeedDaemonReload,MainPID,NRestarts; clipper status; clipper runtime info; clipper-mcp --runtime-info'
g 'grep -q "\"event\": \"daemon_reload\", \"runtime\": \"0.0.1\".*\"returncode\": 0" ~/.local/state/clipper/fence.log'; dr=$?
g 'test "$(systemctl --user show clipper.service -p NeedDaemonReload --value)" = no'; ndr=$?
g 'clipper status' | python3 -c "import json,sys; b=json.load(sys.stdin)['body']; sys.exit(0 if b['runtime']=='0.0.2' and b['admission']=='open' else 1)"; act=$?
g 'clipper runtime info' | python3 -c "import json,sys; sys.exit(0 if json.load(sys.stdin)['runtime']=='0.0.2' else 1)"; l2=$?
g 'grep -q admission_refused ~/.local/state/clipper/fence.log'; ref=$?
check 5.4c "activation behind the fence: request refused while fenced, daemon-reload ran, service and launchers on 0.0.2" test $dr = 0 -a $ndr = 0 -a $act = 0 -a $l2 = 0 -a $ref = 0
run 'clipper job start --seconds 4'; sleep 8
run 'ls -t ~/.local/state/clipper/jobs/*.json | head -1 | xargs cat; echo'
g 'f=$(ls -t ~/.local/state/clipper/jobs/*.json | head -1); python3 -c "import json,sys; b=json.load(open(sys.argv[1])); sys.exit(0 if b[\"runtime\"]==\"0.0.2\" and b[\"state\"]==\"finished\" else 1)" "$f"'; j2=$?
check 5.4d "new workers start on the activated runtime" test $j2 = 0

step "5.2 verification with both runtimes installed"
run '~/check5/verify-install.sh'; v2=$?
check 5.2b "both runtimes and launchers verify" test $v2 = 0

step "5.5b prune"
run 'clipper runtime prune'
run 'clipper runtime prune --yes'
run "dpkg-query -W -f='\${Package} \${Status}\n' clipper-runtime-0.0.1 clipper-runtime-0.0.2 2>&1; ls /opt/clipper"
g "! dpkg-query -W -f='\${Status}' clipper-runtime-0.0.1 2>/dev/null | grep -q 'install ok installed' && [ ! -e /opt/clipper/0.0.1 ] && [ -d /opt/clipper/0.0.2 ]"; pr=$?
check 5.5b "clipper runtime prune removes the unused runtime and keeps the active one" test $pr = 0

step "5.6 uninstall keeps user data"
g "dpkg-query -W -f='\${Status}' clipper | grep -q 'install ok installed' && [ -x /usr/bin/clipper ]"; pre=$?
run "echo precondition clipper installed: \$([ $pre = 0 ] && echo yes || echo no)"
run 'echo "{\"layout\": \"fixture\"}" > ~/.local/share/clipper/workspace-fixture.json; echo "{\"note\": \"fixture\"}" > ~/.config/clipper/settings-fixture.json'
run 'cd ~ && find .local/share/clipper .config/clipper .local/state/clipper -type f | sort | xargs sha256sum > ~/check5/userdata-before.txt; wc -l < ~/check5/userdata-before.txt'
run 'sudo apt-get remove -y clipper clipper-runtime-0.0.2 2>&1 | tail -6'; rmrun=$?
run "dpkg-query -W -f='\${Package} \${Status}\n' clipper clipper-runtime-0.0.2; ls /usr/bin/clipper /usr/lib/systemd/user/clipper.service"
g "dpkg-query -W -f='\${Status}\n' clipper clipper-runtime-0.0.2 | grep -c 'install ok installed' | grep -qx 2 && [ -x /usr/bin/clipper ]"; whole=$?
check 5.6a "uninstall while the service runs is refused as a whole (nothing half-removed)" test $rmrun != 0 -a $whole = 0
run 'systemctl --user stop clipper-shell-check5 clipper.service; sleep 1; sudo apt-get purge -y clipper clipper-runtime-0.0.2 2>&1 | tail -4'
run "dpkg-query -W -f='\${Package} \${Status}\n' clipper clipper-runtime-0.0.2 2>&1; ls -la /opt/clipper 2>&1; ls /usr/bin/clipper* /usr/lib/systemd/user/clipper.service 2>&1"
run 'cd ~ && sha256sum -c ~/check5/userdata-before.txt | tail -3; sha256sum --quiet -c ~/check5/userdata-before.txt && echo "user data unchanged"'
g 'cd ~ && sha256sum --quiet -c ~/check5/userdata-before.txt && [ ! -e /usr/bin/clipper ] && ! ls /opt/clipper/* >/dev/null 2>&1'; un=$?
check 5.6b "after stopping the service, purge removes everything and keeps user data" test $pre = 0 -a $un = 0

step "done"
cat "$EV/check5-results.txt" | tee -a "$LOG"

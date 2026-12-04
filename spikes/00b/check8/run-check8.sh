#!/usr/bin/env bash
# Proof 0B check 8 (logout and the controller, D24), driven from the host against the clipper-0b guest.
#   ./run-check8.sh <debs_dir> <evidence_dir>
# Starts from m1-notoolchain (lingering on, as on the reference), installs clipper 0.0.4 + clipper-runtime-0.0.4.
# Logins used:
#   G<n>  graphical COSMIC logins on seat0, typed at the greeter. Each runs a harness agent (gagent.sh) started
#         through COSMIC's own launcher (real keystrokes), so its commands are attributed to that login exactly as a
#         desktop app's would be (through the display server: finding M4-1).
#   L2    a persistent SSH login running the same agent (a second login of the same user).
#   ephemeral SSH logins (g): non-controller attempts in 8.1, the restart in 8.5o.
# All inspection goes through the `observer` account (sudo -u clipper), which opens no clipper login, so the
# lingering-off tests see the user's real last logout. Logout is driven with `loginctl terminate-session` and,
# in 8.4 and 8.7a, through COSMIC's own log-out dialog (Super+Shift+Escape, Confirm).
# Raw output: <evidence_dir>/check8-run.log; verdicts: check8-results.txt.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); VM=$HERE/../vm
DEBS=$(realpath "$1"); EV=$(realpath "$2"); mkdir -p "$EV"
LOG=$EV/check8-run.log; : > "$LOG"; : > "$EV/check8-results.txt"
C=qemu:///session
SSHC=(ssh -F "$HOME/vms/clipper-0b/ssh_config" -o BatchMode=yes -o ConnectTimeout=5)
V=${CLIPPER_V:-0.0.4}   # regression runs on later packages: CLIPPER_V=0.0.5
PY=/opt/clipper/$V/venv/bin/python
ST=/home/clipper/.local/state/clipper
g() { "${SSHC[@]}" clipper-0b "$@"; }                         # an ephemeral clipper SSH login
o() { "${SSHC[@]}" -l observer clipper-0b "$@"; }              # observer: no clipper login
asc() { o "sudo -u clipper bash -c $(printf %q "$*")"; }       # run as clipper without a login
P() { asc "$PY -I /home/clipper/check8/probe8.py $*"; }
uctl() { asc "XDG_RUNTIME_DIR=/run/user/1000 systemctl --user $*"; }
A() { local l=$1; shift; AGENT_VIA=observer "$HERE/agentctl.sh" "$l" "$@"; }   # run a command in login $l
step() { printf '\n######## %s  [%s]\n' "$*" "$(date -u +%H:%M:%S)" | tee -a "$LOG"; }
result() { printf 'RESULT %-6s %s\n' "$1" "$2" | tee -a "$LOG" "$EV/check8-results.txt"; }
check() { local id=$1 desc=$2; shift 2; if "$@" >>"$LOG" 2>&1; then result PASS "$id $desc"; else result FAIL "$id $desc"; fi; }
note() { echo "$*" | tee -a "$LOG"; }
waitssh() { for _ in $(seq 1 80); do g true 2>/dev/null && return 0; sleep 3; done; return 1; }
waitoff() { for _ in $(seq 1 60); do [ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] && return 0; sleep 3; done; return 1; }
J() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
seat0() { o "loginctl list-sessions --no-legend" | awk '$3=="clipper" && $4=="seat0" && $6=="active"{print $1}' | tail -1; }
lc() { o "sudo grep -h '\"$2\"' $ST/lifecycle.log | grep '\"event\": \"$1\"' | tail -1"; }   # lc event session
waitlc() { for _ in $(seq 1 "${3:-90}"); do [ -n "$(lc "$1" "$2")" ] && return 0; sleep 1; done; return 1; }
sealed() { P journal "$1" 2>/dev/null | J "len(d['seal'])" 2>/dev/null; }
waitsealed() { for _ in $(seq 1 "${2:-60}"); do [ "$(sealed "$1")" = 1 ] && return 0; sleep 1; done; return 1; }
um_active() { o "systemctl is-active user@1000.service"; }
waitum_off() { for _ in $(seq 1 "${1:-150}"); do [ "$(um_active)" != active ] && [ "$(um_active)" != deactivating ] && return 0; sleep 1; done; return 1; }
save() { local f=$1; shift; "$@" > "$EV/$f" 2>&1; }
newsess() {   # create a session from login $1; wait until its intent is `running` (the monitor promotes it)
  local s; s=$(A "$1" "clipper session start --seconds 7200 ${2:-}" | J "d['body']['session']")
  for _ in $(seq 1 30); do [ "$(P appdb "$s" | J "d['intents'][0]['state']" 2>/dev/null)" = running ] && { echo "$s"; return 0; }; sleep 0.5; done
  note "newsess: session $s never reached running" >&2; echo "$s"; return 1; }
order() { A "$1" "clipper session order $2 --price $3 ${4:-}" | J "d['body']['approval_id']"; }      # login session price [--delay D]
approve() { A "$1" "clipper session approve $2 $3"; }
orders() { A "$1" "clipper session state $2" | J "json.dumps([o['order_id'] for o in d['body']['orders'] if o['status']=='working'])"; }

gstart() {   # wait for the greeter, log clipper in on seat0, start an agent through COSMIC's launcher; prints the login
  for _ in $(seq 1 60); do o "loginctl list-sessions --no-legend" | grep -q 'cosmic-greeter.*seat0' && break; sleep 2; done
  local prev; prev=$(o "loginctl list-sessions --no-legend" | awk '$3=="clipper"{print $1}' | tr '\n' ' ')
  sleep 3; "$VM/login.sh"
  local s=""; for _ in $(seq 1 60); do s=$(seat0); [ -n "$s" ] && ! [[ " $prev " == *" $s "* ]] && break; s=""; sleep 2; done
  sleep 10
  o "sudo pkill -u clipper -f cosmic-initial-setup; sudo pkill -u clipper -x orca; true"; sleep 1
  "$VM/keys.py" key KEY_LEFTMETA; sleep 2; "$VM/keys.py" type 'check8 agent'; sleep 2; "$VM/keys.py" key KEY_ENTER
  for _ in $(seq 1 30); do asc "test -f /home/clipper/check8/agent-$s.ready" 2>/dev/null && break; sleep 1; done
  echo "$s"
}
menu_logout() {   # COSMIC's own log-out: Super+Shift+Escape opens the dialog; Tab to Confirm; Enter
  "$VM/keys.py" key KEY_LEFTMETA KEY_LEFTSHIFT KEY_ESC; sleep 2; "$VM/shot.sh" "$EV/$1-logout-dialog.png"
  "$VM/keys.py" key KEY_TAB; sleep 0.5; "$VM/keys.py" key KEY_ENTER
}
settle_logins() {   # lingering off needs the controller's login $1 to be the user's last. An ended login can stay
  # `closing` for a while (M4-3: COSMIC's cosmic-settings-daemon ignores SIGTERM until the scope's 90 s stop timeout;
  # M4-4: logind once kept an emptied SSH login `closing` for 7 min until it was queried). Wait for such logins to go,
  # querying them (which also lets logind collect them); never touch an active one.
  local i s st others
  for i in $(seq 1 120); do
    others=$(o "loginctl list-sessions --no-legend" | awk -v keep="$1" '$3=="clipper" && $1!=keep{print $1 ":" $6}')
    [ -z "$others" ] && return 0
    for s in $others; do
      [ "${s#*:}" = closing ] || { note "settle_logins: another ACTIVE clipper login $s: not touched"; return 1; }
      st=$(o "loginctl show-session ${s%:*} -p State -p Scope -p Leader --value 2>&1 | tr '\n' ' '")
      [ $((i % 10)) = 1 ] && note "settle_logins: clipper login ${s%:*} still closing (${i}s): $st"
      # M4-4: a login whose leader process AND scope are both gone is a logind leftover with nothing in it; after
      # 30 s ask logind to finish it (terminate-session on an empty login touches no process)
      if [ "$i" -ge 30 ] && o "L=\$(loginctl show-session ${s%:*} -p Leader --value); U=\$(loginctl show-session ${s%:*} -p Scope --value); ! test -d /proc/\$L && ! systemctl is-active -q \$U"; then
        o "sudo loginctl terminate-session ${s%:*}" && note "settle_logins: empty leftover login ${s%:*} (no leader, no scope) terminated"
      fi
    done
    sleep 1
  done
  note "settle_logins: closing logins remain after 120 s"; return 1
}
journals() {   # journals <prefix> <since_epoch>: logind + user@1000 (system), and the user's own journal
  o "sudo journalctl -o short-unix --no-pager --since @$2 -u systemd-logind -u user@1000.service -u user-runtime-dir@1000.service" > "$EV/$1-system-journal.log" 2>&1
  o "sudo journalctl -o short-unix --no-pager --since @$2 _UID=1000" > "$EV/$1-user-journal.log" 2>&1
  o "sudo journalctl -o short-unix --no-pager --since @$2 _SYSTEMD_UNIT=user@1000.service" >> "$EV/$1-system-journal.log" 2>&1
}
logs() {   # logs <prefix> <session>: the service's and the worker's records for the session
  o "sudo grep -h '$2' $ST/lifecycle.log" > "$EV/$1-lifecycle.jsonl" 2>&1
  o "sudo grep -h '$2' $ST/worker.log" > "$EV/$1-worker.jsonl" 2>&1
}

# ================================================================================================== 0. guest
step "0. guest: m1-notoolchain + clipper $V; observer account; graphical login G1"
[ "$(virsh -c $C domstate clipper-0b)" = "shut off" ] || { virsh -c $C destroy clipper-0b >/dev/null; waitoff; }
"$VM/snapshot.sh" ~/vms/clipper-0b revert m1-notoolchain
virsh -c $C start clipper-0b >/dev/null && waitssh || { note "FATAL: guest did not come up"; exit 1; }
g 'mkdir -p ~/check8 ~/.local/share/applications'
for d in "$DEBS/clipper-runtime-${V}_${V}_amd64.deb" "$DEBS/clipper_${V}_amd64.deb" "$HERE/probe8.py" "$HERE/gagent.sh"; do
  scp -q -F "$HOME/vms/clipper-0b/ssh_config" "$d" clipper-0b:check8/; done
scp -q -F "$HOME/vms/clipper-0b/ssh_config" "$HERE/check8-agent.desktop" clipper-0b:.local/share/applications/
sha256sum "$DEBS/clipper-runtime-${V}_${V}_amd64.deb" "$DEBS/clipper_${V}_amd64.deb" | sed "s#$DEBS/##" | tee -a "$LOG"
g "sudo apt-get install -y -q \$HOME/check8/clipper-runtime-${V}_${V}_amd64.deb \$HOME/check8/clipper_${V}_amd64.deb 2>&1 | tail -2" | tee -a "$LOG"
# observer: a test-only admin account for inspection (sudo -u clipper opens no logind session: no pam_systemd)
g 'sudo useradd -m -s /bin/bash observer && echo "observer ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/observer >/dev/null && sudo install -d -m 0700 -o observer -g observer /home/observer/.ssh && sudo install -m 0600 -o observer -g observer ~/.ssh/authorized_keys /home/observer/.ssh/authorized_keys && grep -c pam_systemd /etc/pam.d/sudo; true' | tee -a "$LOG"
o "id; dpkg-query -W -f='\${Package} \${Version}\n' clipper clipper-runtime-$V systemd cosmic-session libwebkit2gtk-4.1-0; uname -r; grep PRETTY /etc/os-release" | tee -a "$LOG"
save 8.0-logind-config.txt o 'for p in UserStopDelayUSec KillUserProcesses InhibitDelayMaxUSec KillExcludeUsers; do busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager $p | sed "s/^/$p /"; done; systemd-analyze cat-config systemd/logind.conf | grep -v "^#" | grep .; echo "--- user@.service drop-ins"; systemctl cat user@1000.service | grep -E "^# |Timeout"; loginctl show-user clipper -p Linger'
cat "$EV/8.0-logind-config.txt" | tee -a "$LOG"
g 'mkdir -p -m 0700 ~/.config/clipper && echo "{\"launch_timeout_seconds\": 15, \"allow_faults\": true, \"cancel_latency_seconds\": 0.5}" > ~/.config/clipper/spike.json; chmod +x ~/check8/gagent.sh'
G1=$(gstart); note "G1=$G1"
A "$G1" 'clipper service start; sleep 2; clipper hello' | tee -a "$LOG"

step "A. logins: G1 (graphical, via the launcher), L2 (persistent SSH), an ephemeral SSH login, a caller with no login"
setsid "${SSHC[@]}" clipper-0b 'exec ~/check8/gagent.sh' </dev/null >/dev/null 2>&1 & L2PID=$!
sleep 4; L2=$(asc 'ls /home/clipper/check8/' | sed -n 's/^agent-\(.*\)\.ready$/\1/p' | grep -v "^$G1$" | tail -1); note "L2=$L2 (ssh pid $L2PID)"
A "$G1" 'clipper whoami' > "$EV/8.0-whoami-G1.json"; A "$L2" 'clipper whoami' > "$EV/8.0-whoami-L2.json"
g 'clipper whoami' > "$EV/8.0-whoami-ephemeral.json"
A "$G1" 'systemd-run --user --wait --pipe --quiet env -u WAYLAND_DISPLAY -u DISPLAY clipper whoami' > "$EV/8.0-whoami-nologin.json"
save 8.0-logins.json P logins
cat "$EV"/8.0-whoami-*.json "$EV/8.0-logins.json" >> "$LOG"
check 8.0 "login attribution: G1's agent (started by COSMIC's launcher, a user-manager service) is attributed to the seat0 login through its display server; L2 and an ephemeral SSH login by audit session; a user service with no display has no login" \
  python3 - "$EV" "$G1" "$L2" <<'EOF'
import json, sys
ev, g1, l2 = sys.argv[1:]
w = {k: json.load(open(f"{ev}/8.0-whoami-{k}.json"))["body"] for k in ("G1", "L2", "ephemeral", "nologin")}
print({k: (v["login"], v["via"]) for k, v in w.items()})
ok = (w["G1"]["login"] == g1 and w["G1"]["via"].startswith("display:") and w["L2"]["login"] == l2
      and w["L2"]["via"] == "audit_session" and w["ephemeral"]["via"] == "audit_session"
      and w["ephemeral"]["login"] not in (g1, l2) and w["nologin"]["login"] is None)
sys.exit(0 if ok else 1)
EOF

# ================================================================================================== 8.1
step "8.1 S1 is created by G1 (its controller); non-controllers attempt approve, cancel, stop, end and release"
S1=$(newsess "$G1"); note "S1=$S1"
A1=$(order "$L2" "$S1" 10); note "A1=$A1 (prepared by L2: non-controllers may prepare)"
g 'clipper mcp grant --client check8-agent --scopes read >/dev/null'
ATT=$EV/8.1-attempts.jsonl; : > "$ATT"
att() { local label=$1; shift; printf '{"label": "%s", "reply": %s}\n' "$label" "$("$@" | python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)))')" >> "$ATT"; }
att "L2 approve" A "$L2" "clipper session approve $S1 $A1"
att "ephemeral approve" g "clipper session approve $S1 $A1"
att "no-login approve" A "$G1" "systemd-run --user --wait --pipe --quiet env -u WAYLAND_DISPLAY -u DISPLAY clipper session approve $S1 $A1"
att "MCP approve" g "clipper --as-mcp check8-agent session approve $S1 $A1"
att "G1 approve (controller)" approve "$G1" "$S1" "$A1"
sleep 1; O1=$(orders "$G1" "$S1" | J "d[0]"); note "O1=$O1"
att "L2 cancel" A "$L2" "clipper session cancel $S1 $O1"
att "MCP cancel" g "clipper --as-mcp check8-agent session cancel $S1 $O1"
att "L2 stop" A "$L2" "clipper session stop $S1"
att "ephemeral stop" g "clipper session stop $S1"
att "MCP stop" g "clipper --as-mcp check8-agent session stop $S1"
att "L2 end" A "$L2" "clipper session end $S1"
att "L2 release" A "$L2" "clipper session release $S1 --to $L2"
att "MCP stop service" g "clipper --as-mcp check8-agent service stop --yes"
save 8.1-journal.json P journal "$S1"; save 8.1-appdb.json P appdb "$S1"
cat "$ATT" >> "$LOG"
check 8.1 "every non-controller attempt (another login: approve, cancel, stop, end, release; an ephemeral login; a caller with no login; an MCP principal) is refused before reaching the worker; the controller's approve succeeds; the session keeps running" \
  python3 - "$EV" "$G1" "$L2" <<'EOF'
import json, sys
ev, g1, l2 = sys.argv[1:]
att = {a["label"]: a["reply"] for a in map(json.loads, open(f"{ev}/8.1-attempts.jsonl"))}
jr = json.load(open(f"{ev}/8.1-journal.json")); ad = json.load(open(f"{ev}/8.1-appdb.json"))
for k, v in att.items(): print(k, v["http_status"], v["body"].get("error"), v["body"].get("caller_login"))
want = {"L2 approve": "not_controller", "ephemeral approve": "not_controller", "no-login approve": "not_controller",
        "MCP approve": "mcp_cannot_control", "L2 cancel": "not_controller", "MCP cancel": "mcp_cannot_control",
        "L2 stop": "not_controller", "ephemeral stop": "not_controller", "MCP stop": "mcp_cannot_control",
        "L2 end": "not_controller", "L2 release": "not_controller", "MCP stop service": "mcp_cannot_control"}
ok = all(att[k]["http_status"] == 403 and att[k]["body"]["error"] == e for k, e in want.items())
ok &= att["no-login approve"]["body"]["caller_login"] is None and att["L2 approve"]["body"]["caller_login"] == l2
ok &= att["G1 approve (controller)"]["http_status"] == 200 and att["G1 approve (controller)"]["body"]["worker"]["receipt"]["status"] == "received"
# nothing refused reached the worker: exactly one receipt (G1's), no end, no control event; still running
ok &= [c["kind"] for c in jr["commands"]] == ["submit"] and jr["commands"][0]["login"] == g1
ok &= not any(e["kind"] in ("end_started", "control_transferred", "command_refused") for e in jr["events"])
ok &= jr["terminal"] == [] and ad["intents"][0]["state"] == "running" and ad["controller"][0]["login"] == g1
ok &= [a["state"] for a in ad["approvals"]] == ["consumed"]
sys.exit(0 if ok else 1)
EOF

# ================================================================================================== 8.2
step "8.2 transfer control with an approval pending: L2 takes control from G1, then releases it back"
A2=$(order "$G1" "$S1" 11); note "A2=$A2 (pending under G1)"
A "$L2" "$PY -I -c 'from clipper_spike.peer import native_request as n; import json; c,b=n(\"POST\",\"/v1/sessions/$S1/control/take\",{\"confirm\":False}); print(json.dumps({\"http_status\":c,\"body\":b}))'" > "$EV/8.2-take-unconfirmed.json"
A "$L2" "clipper session take $S1 --yes --reason check8.2-take" > "$EV/8.2-take.json"
A "$L2" "clipper session approve $S1 $A2" > "$EV/8.2-approve-A2-by-L2.json"
A "$G1" "clipper session approve $S1 $A2" > "$EV/8.2-approve-A2-by-G1.json"
save 8.2-appdb-after-take.json P appdb "$S1"
A "$L2" "clipper session release $S1 --to $G1 --reason check8.2-release" > "$EV/8.2-release.json"
save 8.2-journal.json P journal "$S1"; save 8.2-appdb.json P appdb "$S1"
cat "$EV"/8.2-take*.json "$EV"/8.2-approve-*.json "$EV/8.2-release.json" >> "$LOG"
check 8.2 "take needs confirmation; the take invalidates the approval pending under G1 (neither login can approve it); control_transferred is journalled by the worker with both principals, both logins and the reason (take, then release back); G1 is notified; G1 controls again at epoch 3" \
  python3 - "$EV" "$G1" "$L2" "$A2" <<'EOF'
import json, sys
ev, g1, l2, a2 = sys.argv[1:]
L = lambda f: json.load(open(f"{ev}/{f}"))
un, tk, b2l2, b2g1, rel = (L(f) for f in ("8.2-take-unconfirmed.json", "8.2-take.json", "8.2-approve-A2-by-L2.json",
                                         "8.2-approve-A2-by-G1.json", "8.2-release.json"))
mid, ad, jr = L("8.2-appdb-after-take.json"), L("8.2-appdb.json"), L("8.2-journal.json")
ct = [e for e in jr["events"] if e["kind"] == "control_transferred"]
print("unconfirmed", un["http_status"], un["body"].get("error"), "| take", tk["http_status"], tk["body"].get("approvals_invalidated"),
      "| A2 by L2", b2l2["http_status"], b2l2["body"].get("error"), "| A2 by G1", b2g1["http_status"], b2g1["body"].get("error"))
print("journal", [(e["id"], e["payload"]["mode"], e["payload"]["from"]["login"], e["payload"]["to"]["login"], e["payload"]["reason"]) for e in ct])
print("controller", ad["controller"], "notifications", [(n["to_login"], n["kind"]) for n in ad["notifications"]])
a2row = next(a for a in ad["approvals"] if a["approval_id"] == a2)
ok = un["http_status"] == 428 and un["body"]["error"] == "confirmation_required"
ok &= tk["http_status"] == 200 and tk["body"]["approvals_invalidated"] == [a2]
ok &= mid["controller"][0]["login"] == l2 and mid["controller"][0]["epoch"] == 2
ok &= b2l2["http_status"] == 409 and b2l2["body"]["error"] == "approval_invalidated"
ok &= b2g1["http_status"] == 403 and b2g1["body"]["error"] == "not_controller"
ok &= a2row["state"] == "invalidated" and a2row["reason"] == "control_transferred" and a2row["command_id"] is None
ok &= len(ct) == 2
p0, p1 = ct[0]["payload"], ct[1]["payload"]
ok &= (p0["mode"] == "take" and p0["from"]["login"] == g1 and p0["to"]["login"] == l2 and p0["reason"] == "check8.2-take"
       and p0["from"]["principal"] == p0["to"]["principal"] == "human:1000")
ok &= p1["mode"] == "release" and p1["from"]["login"] == l2 and p1["to"]["login"] == g1 and p1["reason"] == "check8.2-release"
ok &= tk["body"]["journal_event"] == ct[0]["id"] and rel["body"]["journal_event"] == ct[1]["id"]
ok &= [(t["mode"], t["journal_event"]) for t in ad["transfers"]] == [("take", ct[0]["id"]), ("release", ct[1]["id"])]
ok &= (g1, "control_taken") in [(n["to_login"], n["kind"]) for n in ad["notifications"]]
ok &= ad["controller"][0]["login"] == g1 and ad["controller"][0]["epoch"] == 3
ok &= not any(c.get("approval_id") == a2 for c in jr["commands"])
sys.exit(0 if ok else 1)
EOF

# ================================================================================================== 8.3
step "8.3 the non-controller (L2) logs out: S1 keeps running"
W1=$(uctl show clipper-session-$S1.service -p MainPID --value); T1=$(P journal "$S1" | J "d['last_tick']['id']")
T83=$(date +%s); o "sudo loginctl terminate-session $L2"; sleep 12
P "worker-call $S1 '{\"cmd\":\"logout\",\"login\":\"$L2\",\"login_state\":\"gone\"}'" > "$EV/8.3-stale-logout-reply.json"; cat "$EV/8.3-stale-logout-reply.json" >> "$LOG"
GEN1=$(P journal "$S1" | J "max(g['generation'] for g in d['generations'])")   # M5: the worker checks the generation first
P "worker-call $S1 '{\"cmd\":\"submit\",\"command_id\":\"check8-3-foreign\",\"generation\":$GEN1,\"login\":\"$L2\",\"order\":{\"price\":9}}'" > "$EV/8.3-foreign-submit-reply.json"; cat "$EV/8.3-foreign-submit-reply.json" >> "$LOG"
P "worker-call $S1 '{\"cmd\":\"end\",\"login\":\"$L2\"}'" > "$EV/8.3-foreign-end-reply.json"; cat "$EV/8.3-foreign-end-reply.json" >> "$LOG"
P "worker-call $S1 '{\"cmd\":\"control\",\"from\":{\"login\":\"$L2\"},\"to\":{\"login\":\"$L2\"},\"mode\":\"release\"}'" > "$EV/8.3-foreign-transfer-reply.json"; cat "$EV/8.3-foreign-transfer-reply.json" >> "$LOG"
W2=$(uctl show clipper-session-$S1.service -p MainPID --value); AS=$(uctl show clipper-session-$S1.service -p ActiveState --value)
save 8.3-journal.json P journal "$S1"; save 8.3-appdb.json P appdb "$S1"; logs 8.3 "$S1"
LGONE=$(o "loginctl show-session $L2 -p State --value 2>&1 || true")
note "worker $W1 -> $W2 ($AS); last tick before $T1; L2 now: $LGONE"
check 8.3 "after the non-controller's logout (L2, a former controller, terminated) the session keeps running: same worker, still ticking, no logout detected, no end started, G1 still the controller; sent straight to the worker, a logout, an order and an end naming L2 are refused (not_controller_login) and a transfer from L2 is refused (controller_mismatch)" \
  python3 - "$EV" "$W1" "$W2" "$AS" "$T1" "$S1" "$LGONE" "$G1" <<'EOF'
import json, sys
ev, w1, w2, act, t1, s1, lgone, g1 = sys.argv[1:]
jr = json.load(open(f"{ev}/8.3-journal.json")); ad = json.load(open(f"{ev}/8.3-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.3-lifecycle.jsonl") if l.strip()]
ok = w1 == w2 and w1 != "0" and act == "active" and jr["last_tick"]["id"] > int(t1)
ok &= not any(e["kind"] in ("end_started", "logout_observed") for e in jr["events"]) and jr["terminal"] == []
ok &= not any(l["event"] == "logout_detected" for l in lc) and ad["ending"] == []
ok &= ad["intents"][0]["state"] == "running" and ad["controller"][0]["login"] == g1
ok &= "No session" in lgone or lgone.strip() in ("closing",)
rep = json.load(open(f"{ev}/8.3-stale-logout-reply.json")); print("stale logout to the worker:", rep)
ok &= rep.get("error") == "not_controller_login" and rep.get("controller_login") == g1
sub = json.load(open(f"{ev}/8.3-foreign-submit-reply.json")); print("foreign submit to the worker:", sub.get("error"))
ok &= sub.get("error") == "not_controller_login" and not any(c["command_id"] == "check8-3-foreign" for c in jr["commands"])
en = json.load(open(f"{ev}/8.3-foreign-end-reply.json")); tr = json.load(open(f"{ev}/8.3-foreign-transfer-reply.json"))
print("foreign end:", en.get("error"), "| foreign transfer:", tr.get("error"))
ok &= en.get("error") == "not_controller_login" and tr.get("error") == "controller_mismatch"
ok &= sum(e["kind"] == "control_transferred" for e in jr["events"]) == 2   # only 8.2's take and release
print("ticks", t1, "->", jr["last_tick"]["id"], "| L2:", lgone.strip())
sys.exit(0 if ok else 1)
EOF

# ================================================================================================== 8.4
step "8.4 (lingering on) the controller G1 logs out through COSMIC's dialog, with working orders and a queued submit and cancel"
A3=$(order "$G1" "$S1" 12); approve "$G1" "$S1" "$A3" >> "$LOG"; sleep 1
A4=$(order "$G1" "$S1" 13 "--delay 600"); approve "$G1" "$S1" "$A4" >> "$LOG"
A "$G1" "clipper session cancel $S1 $O1 --delay 600" >> "$LOG"
save 8.4-state-before.json A "$G1" "clipper session state $S1"
E84=$(P journal "$S1" | J "d['max_event_id']"); SVC84=$(uctl show clipper.service -p MainPID --value)
T84=$(date +%s); menu_logout 8.4
waitsealed "$S1" 60; sleep 3
save 8.4-journal.json P journal "$S1"; save 8.4-appdb.json P appdb "$S1"; logs 8.4 "$S1"; journals 8.4 "$((T84 - 2))"
SVC84b=$(uctl show clipper.service -p MainPID --value)
check 8.4 "the controller's logout (COSMIC dialog) ends S1 as 'logout' within 30 s of the login closing: the queued submit is withdrawn, the queued cancel and the end procedure's cancels all resolve, the journal is sealed with no unresolved receipt; the service is untouched" \
  python3 - "$EV" "$G1" "$E84" "$SVC84" "$SVC84b" "$O1" <<'EOF'
import json, sys
ev, g1, e84, svc_a, svc_b, o1 = sys.argv[1:]
jr = json.load(open(f"{ev}/8.4-journal.json")); ad = json.load(open(f"{ev}/8.4-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.4-lifecycle.jsonl") if l.strip()]
det = next(l for l in lc if l["event"] == "logout_detected")
term, seal = jr["terminal"], jr["seal"]
cmds = {c["command_id"]: c for c in jr["commands"]}
ev_by_id = {e["id"]: e for e in jr["events"]}
withdrawn = [c for c in jr["commands"] if c["status"] == "withdrawn"]
user_cancel = [c for c in jr["commands"] if c["kind"] == "cancel" and c["actor"] == "human:1000"]
end_cancels = [c for c in jr["commands"] if c["actor"] == "end_procedure"]
elapsed = term[0]["t"] - det["t"]
print("detected", det["login_state"], "by", det["by"], "| terminal", term[0]["status"], term[0]["reason"], term[0]["written_by"],
      "| %.3f s after detection" % elapsed, "| orders", [(o["order_id"][-6:], o["status"]) for o in jr["orders"]])
print("withdrawn", [(c["command_id"], ev_by_id[c["resolving_event"]]["payload"]["why"]) for c in withdrawn],
      "| user cancel", [(c["status"], ev_by_id[c["resolving_event"]]["kind"]) for c in user_cancel],
      "| end cancels", [(c["order_id"][-6:], c["status"]) for c in end_cancels])
ok = len(term) == 1 and len(seal) == 1 and term[0]["status"] == "logout" and term[0]["reason"] == "controller_logout"
ok &= term[0]["written_by"] == "worker" and term[0]["unresolved_receipts"] == [] and det["login"] == g1
ok &= det["by"] == "service_watcher" and det["login_state"] in ("closing", "gone") and 0 <= elapsed <= 30
ok &= len(withdrawn) == 1 and ev_by_id[withdrawn[0]["resolving_event"]]["payload"]["why"] == "withdrawn_by_logout"
ok &= len(user_cancel) == 1 and user_cancel[0]["status"] == "cancelled" and user_cancel[0]["order_id"] == o1
ok &= ev_by_id[user_cancel[0]["resolving_event"]]["kind"] == "order_cancelled"
ok &= len(end_cancels) == 1 and end_cancels[0]["status"] == "cancelled"
ok &= all(o["status"] == "cancelled" for o in jr["orders"]) and len(jr["orders"]) == 2
ok &= not [c for c in jr["commands"] if c["status"] in ("received", "dispatched")]
ok &= term[0]["last_event_id"] == jr["max_event_id"] and jr["event_count"] == jr["max_event_id"] >= int(e84)
ok &= ad["session"][0]["status"] == "ended:logout" and svc_a == svc_b and svc_a != "0"
ok &= jr["integrity_check"] == "ok"
sys.exit(0 if ok else 1)
EOF

# ================================================================================================== 8.5
step "8.5 (lingering on) drain forced past 30 s: G2 logs out (terminate-session) while a cancel never resolves"
G2=$(gstart); note "G2=$G2"
S2=$(newsess "$G2" "--fault cancel_stall"); note "S2=$S2"
A5=$(order "$G2" "$S2" 10); approve "$G2" "$S2" "$A5" >> "$LOG"; sleep 1
E85=$(P journal "$S2" | J "d['max_event_id']")
T85=$(date +%s); o "sudo loginctl terminate-session $G2"
waitlc takeover "$S2" 120; sleep 2
save 8.5-journal.json P journal "$S2"; save 8.5-appdb.json P appdb "$S2"; logs 8.5 "$S2"; journals 8.5 "$((T85 - 2))"
check 8.5 "a logout end past its 30 s budget is not allowed to finish cleanly: the worker journals end_budget_exceeded at the budget and exits with no terminal record, and takeover records 'interrupted' / 'logout_timeout' with the unresolved cancel and order; every event is kept" \
  python3 - "$EV" "$E85" <<'PYEOF'
import json, sys
ev, e85 = sys.argv[1:]
jr = json.load(open(f"{ev}/8.5-journal.json")); ad = json.load(open(f"{ev}/8.5-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.5-lifecycle.jsonl") if l.strip()]
f = lambda name: next((l for l in lc if l["event"] == name), None)
det, tk = f("logout_detected"), f("takeover")
exc = next(e for e in jr["events"] if e["kind"] == "end_budget_exceeded")
term = jr["terminal"][0]
print("detected +0; worker end_budget_exceeded +%.1f s; takeover +%.1f s; supervised stop: %s"
      % (exc["t"] - det["t"], tk["t"] - det["t"], f("logout_timeout_supervised_stop") is not None))
print("terminal", term["status"], term["reason"], term["written_by"], "unresolved", term["unresolved_receipts"])
ok = 29.5 <= exc["t"] - det["t"] <= 32 and tk["t"] - det["t"] <= 35 and f("logout_timeout_supervised_stop") is None
ok &= term["status"] == "interrupted" and term["reason"] == "logout_timeout" and term["written_by"] == "service-takeover"
kinds = sorted((str(u.get("kind")), u.get("status")) for u in term["unresolved_receipts"])
ok &= kinds == [("None", "pending_cancel"), ("cancel", "dispatched")]
ok &= any(e["kind"] == "end_started" and e["payload"]["status"] == "logout" for e in jr["events"])
ok &= term["last_event_id"] == jr["max_event_id"] == jr["event_count"] == exc["id"] and jr["max_event_id"] > int(e85)
ok &= len(jr["seal"]) == 1 and ad["session"][0]["status"] == "ended:interrupted" and jr["integrity_check"] == "ok"
sys.exit(0 if ok else 1)
PYEOF

step "8.5s (lingering on) a worker that cannot end itself (fault end_hang): the service's supervised stop at 30 s + 3 s grace, SIGKILL after TimeoutStopSec=30"
setsid "${SSHC[@]}" clipper-0b 'exec ~/check8/gagent.sh' </dev/null >/dev/null 2>&1 &
sleep 4; L3=$(asc 'ls -t /home/clipper/check8/' | sed -n 's/^agent-\(.*\)\.ready$/\1/p' | head -1); note "L3=$L3 (persistent SSH login)"
S2s=$(newsess "$L3" "--fault end_hang"); note "S2s=$S2s"
a=$(order "$L3" "$S2s" 10); approve "$L3" "$S2s" "$a" >> "$LOG"; sleep 1
T85s=$(date +%s); o "sudo loginctl terminate-session $L3"
waitlc takeover "$S2s" 120; sleep 2
save 8.5s-journal.json P journal "$S2s"; save 8.5s-appdb.json P appdb "$S2s"; logs 8.5s "$S2s"; journals 8.5s "$((T85s - 2))"
check 8.5s "the backstop: a logout end that overruns and ignores its budget gets the service's supervised stop at 30 s plus a 3 s grace (its SIGTERM changes nothing; SIGKILL after the unit's TimeoutStopSec=30), then takeover records 'interrupted' / 'logout_timeout'; every event is kept" \
  python3 - "$EV" "$S2s" <<'PYEOF'
import json, re, sys
ev, s = sys.argv[1:]
jr = json.load(open(f"{ev}/8.5s-journal.json")); ad = json.load(open(f"{ev}/8.5s-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.5s-lifecycle.jsonl") if l.strip()]
wk = [json.loads(l) for l in open(f"{ev}/8.5s-worker.jsonl") if l.strip()]
uj = open(f"{ev}/8.5s-user-journal.log").read()
f = lambda name: next(l for l in lc if l["event"] == name)
det, sup, tk = f("logout_detected"), f("logout_timeout_supervised_stop"), f("takeover")
killed = re.search(rf"clipper-session-{s}\.service: State 'stop-sigterm' timed out\. Killing\.", uj) is not None
sig = [w for w in wk if w["event"] == "sigterm"]
term = jr["terminal"][0]
print("detected +0; supervised stop +%.1f s; takeover +%.1f s; killed by unit timeout: %s; sigterm while ending: %s"
      % (sup["t"] - det["t"], tk["t"] - det["t"], killed, [x["ending"] for x in sig]))
ok = 32.5 <= sup["t"] - det["t"] <= 36 and killed and sig and all(x["ending"] for x in sig) and 63 <= tk["t"] - det["t"] <= 75
ok &= term["status"] == "interrupted" and term["reason"] == "logout_timeout" and term["written_by"] == "service-takeover"
ok &= len(term["unresolved_receipts"]) == 2 and not any(e["kind"] == "end_budget_exceeded" for e in jr["events"])
ok &= term["last_event_id"] == jr["max_event_id"] == jr["event_count"] and len(jr["seal"]) == 1
ok &= ad["session"][0]["status"] == "ended:interrupted" and jr["integrity_check"] == "ok"
sys.exit(0 if ok else 1)
PYEOF

step "8.5t (lingering on) the last cancel resolves just inside the budget but the clean seal would land after it (fault late_last_ack): still not a clean end"
setsid "${SSHC[@]}" clipper-0b 'exec ~/check8/gagent.sh' </dev/null >/dev/null 2>&1 &
sleep 4; L4=$(asc 'ls -t /home/clipper/check8/' | sed -n 's/^agent-\(.*\)\.ready$/\1/p' | head -1); note "L4=$L4 (persistent SSH login)"
S2t=$(newsess "$L4" "--fault late_last_ack"); note "S2t=$S2t"
a=$(order "$L4" "$S2t" 10); approve "$L4" "$S2t" "$a" >> "$LOG"; sleep 1
T85t=$(date +%s); o "sudo loginctl terminate-session $L4"
waitlc takeover "$S2t" 120; sleep 2
save 8.5t-journal.json P journal "$S2t"; save 8.5t-appdb.json P appdb "$S2t"; logs 8.5t "$S2t"
check 8.5t "a logout end whose last cancel resolves at 29 s but whose terminal write would commit after 30 s does not seal 'logout': the write is refused inside its transaction (end_budget_exceeded at the terminal), and takeover records 'interrupted' / 'logout_timeout' with nothing unresolved" \
  python3 - "$EV" <<'PYEOF'
import json, sys
ev = sys.argv[1]
jr = json.load(open(f"{ev}/8.5t-journal.json")); ad = json.load(open(f"{ev}/8.5t-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.5t-lifecycle.jsonl") if l.strip()]
det = next(l for l in lc if l["event"] == "logout_detected")
canc = next(e for e in jr["events"] if e["kind"] == "order_cancelled")
exc = next(e for e in jr["events"] if e["kind"] == "end_budget_exceeded")
term = jr["terminal"][0]
print("detected +0; last order_cancelled +%.1f s; end_budget_exceeded (%s) +%.1f s; terminal %s %s %s unresolved %s"
      % (canc["t"] - det["t"], exc["payload"].get("at"), exc["t"] - det["t"], term["status"], term["reason"],
         term["written_by"], term["unresolved_receipts"]))
ok = canc["t"] - det["t"] < 30 and exc["payload"].get("at") == "terminal" and exc["t"] - det["t"] >= 30
ok &= term["status"] == "interrupted" and term["reason"] == "logout_timeout" and term["written_by"] == "service-takeover"
ok &= term["unresolved_receipts"] == [] and all(o["status"] == "cancelled" for o in jr["orders"])
ok &= term["last_event_id"] == jr["max_event_id"] == exc["id"] and len(jr["seal"]) == 1
ok &= ad["session"][0]["status"] == "ended:interrupted"
sys.exit(0 if ok else 1)
PYEOF

# ================================================================================================== 8.6
step "8.6 (lingering on) the gateway is unavailable: clipper.service stopped, then the controller G3 logs out"
G3=$(gstart); note "G3=$G3"
S3=$(newsess "$G3"); note "S3=$S3"
A6=$(order "$G3" "$S3" 10); approve "$G3" "$S3" "$A6" >> "$LOG"; sleep 1
A7=$(order "$G3" "$S3" 11 "--delay 600"); approve "$G3" "$S3" "$A7" >> "$LOG"
uctl stop clipper.service; SVC86=$(uctl show clipper.service -p ActiveState --value); note "service: $SVC86"
T86=$(date +%s); o "sudo loginctl terminate-session $G3"
waitsealed "$S3" 60; SVC86b=$(uctl show clipper.service -p ActiveState --value)
save 8.6-journal.json P journal "$S3"; logs 8.6 "$S3"; journals 8.6 "$((T86 - 2))"
uctl start clipper.service; sleep 4
save 8.6-appdb.json P appdb "$S3"; logs 8.6-after-restart "$S3"
check 8.6 "with the service (gateway) stopped, the controller's logout still ends S3 as 'logout': the worker's own watch of its controller's login starts the end procedure, cancels resolve, the journal is sealed; the restarted service only repairs app.db" \
  python3 - "$EV" "$SVC86" "$SVC86b" "$G3" <<'EOF'
import json, sys
ev, svc_a, svc_b, g3 = sys.argv[1:]
jr = json.load(open(f"{ev}/8.6-journal.json")); ad = json.load(open(f"{ev}/8.6-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.6-after-restart-lifecycle.jsonl") if l.strip()]
term = jr["terminal"][0]
det = [e for e in jr["events"] if e["kind"] == "logout_observed"]
st = next(e for e in jr["events"] if e["kind"] == "end_started")["payload"]
print("service during logout:", svc_a, svc_b, "| detected", [d["payload"] for d in det], "| end", st["source"],
      "| terminal", term["status"], term["reason"], term["written_by"], "| app.db", ad["session"][0]["status"])
ok = svc_a in ("inactive", "failed") and svc_b in ("inactive", "failed")
ok &= len(det) == 1 and det[0]["payload"]["by"] == "worker" and det[0]["payload"]["login"] == g3
ok &= st["source"] == "worker_watcher" and term["status"] == "logout" and term["written_by"] == "worker"
ok &= term["unresolved_receipts"] == [] and len(jr["seal"]) == 1
ok &= all(o["status"] == "cancelled" for o in jr["orders"]) and any(c["status"] == "withdrawn" for c in jr["commands"])
ok &= not any(l["event"] in ("logout_detected", "logout_requested") for l in lc if l["t"] < term["t"])
ok &= any(l["event"] == "takeover_repair_only" for l in lc) and ad["session"][0]["status"] == "ended:logout"
sys.exit(0 if ok else 1)
EOF

# ================================================================================================== 8.7
step "8.7 lingering OFF: the controller's logout is the user's last; the user manager stops 10 s after the last login is removed and gets 5 s"
o "sudo loginctl disable-linger clipper; loginctl show-user clipper -p Linger 2>&1; loginctl list-sessions --no-legend" | tee -a "$LOG"
kill "$L2PID" 2>/dev/null

step "8.7a (lingering off) 8.4 again: G4 logs out through COSMIC's dialog with working orders and a queued submit and cancel"
G4=$(gstart); note "G4=$G4"
A "$G4" 'clipper service start; sleep 2; clipper hello >/dev/null && echo service up' | tee -a "$LOG"
S4=$(newsess "$G4"); note "S4=$S4"
for p in 10 11; do a=$(order "$G4" "$S4" $p); approve "$G4" "$S4" "$a" >> "$LOG"; done; sleep 1
a=$(order "$G4" "$S4" 12 "--delay 600"); approve "$G4" "$S4" "$a" >> "$LOG"
O4=$(orders "$G4" "$S4" | J "d[0]")
A "$G4" "clipper session cancel $S4 $O4 --delay 600" >> "$LOG"
settle_logins "$G4"; o "loginctl list-sessions --no-legend" | tee "$EV/8.7a-logins-before.txt" | tee -a "$LOG"
T87=$(date +%s); menu_logout 8.7a
waitum_off 150; note "user@1000: $(um_active)"
save 8.7a-journal.json P journal "$S4"; save 8.7a-appdb.json P appdb "$S4"; logs 8.7a "$S4"; journals 8.7a "$((T87 - 2))"
check 8.7a "lingering off, last logout through COSMIC's dialog: S4 ends 'logout' (the service's watcher, at 'closing'), cancels resolve, sealed, before the user manager even begins to stop; then the user manager stops" \
  python3 - "$EV" "$G4" <<'EOF'
import json, re, sys, datetime
ev, g4 = sys.argv[1:]
jr = json.load(open(f"{ev}/8.7a-journal.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.7a-lifecycle.jsonl") if l.strip()]
sj = open(f"{ev}/8.7a-system-journal.log").read()
det = next(l for l in lc if l["event"] == "logout_detected")
term = jr["terminal"][0]
stop = re.search(r"^(\d+\.\d+) \S+ systemd\[1\]: Stopping user@1000\.service", sj, re.M)
rm = re.search(rf"^(\d+\.\d+) \S+ systemd-logind\[\d+\]: Removed session {g4}\.", sj, re.M)
print("detected", det["login_state"], "| terminal %.2f s after detection" % (term["t"] - det["t"]),
      "| session removed +%.1f s" % (float(rm.group(1)) - det["t"]) if rm else "| removal not seen",
      "| user manager stop +%.1f s" % (float(stop.group(1)) - det["t"]) if stop else "| user manager stop not seen")
ok = term["status"] == "logout" and term["reason"] == "controller_logout" and term["written_by"] == "worker"
ok &= det["by"] == "service_watcher" and det["login"] == g4 and term["unresolved_receipts"] == [] and len(jr["seal"]) == 1
ok &= all(o["status"] == "cancelled" for o in jr["orders"]) and len(jr["orders"]) == 2
ok &= sum(c["status"] == "withdrawn" for c in jr["commands"]) == 1
ok &= stop is not None and term["t"] < float(stop.group(1)) and term["t"] - det["t"] <= 30
sys.exit(0 if ok else 1)
EOF

step "8.7b (lingering off) ExecStop path: service stopped and the worker's own watch disabled; only the user manager stopping ends S5"
G5=$(gstart); note "G5=$G5"
A "$G5" 'clipper service start; sleep 2; clipper hello >/dev/null && echo service up' | tee -a "$LOG"
S5=$(newsess "$G5" "--fault no_self_watch"); note "S5=$S5"
a=$(order "$G5" "$S5" 10); approve "$G5" "$S5" "$a" >> "$LOG"; sleep 1
a=$(order "$G5" "$S5" 11 "--delay 600"); approve "$G5" "$S5" "$a" >> "$LOG"
A "$G5" 'systemctl --user stop clipper.service; systemctl --user is-active clipper.service' | tee -a "$LOG"
settle_logins "$G5"; o "loginctl list-sessions --no-legend" | tee "$EV/8.7b-logins-before.txt" | tee -a "$LOG"
T875=$(date +%s); o "sudo loginctl terminate-session $G5"
waitum_off 150; note "user@1000: $(um_active)"
save 8.7b-journal.json P journal "$S5"; logs 8.7b "$S5"; journals 8.7b "$((T875 - 2))"
check 8.7b "lingering off, no watcher running: when the user manager stops at the last logout, SIGTERM runs the same end procedure, classified 'logout', and it completes inside the user manager's 5 s stop budget (cancels resolved, sealed)" \
  python3 - "$EV" <<'EOF'
import json, re, sys
ev = sys.argv[1]
jr = json.load(open(f"{ev}/8.7b-journal.json"))
wk = [json.loads(l) for l in open(f"{ev}/8.7b-worker.jsonl") if l.strip()]
sj = open(f"{ev}/8.7b-system-journal.log").read()
term = jr["terminal"][0] if jr["terminal"] else None
sig = next(w for w in wk if w["event"] == "sigterm"); cl = next(w for w in wk if w["event"] == "sigterm_classified")
st = next(e for e in jr["events"] if e["kind"] == "end_started")["payload"]
stop = re.search(r"^(\d+\.\d+) \S+ systemd\[1\]: Stopping user@1000\.service", sj, re.M)
print("user manager stop -> sigterm +%.2f s" % (sig["t"] - float(stop.group(1))) if stop else "stop not seen",
      "| classified", cl["stop_context"], cl["controller_login_state"], "| end", st,
      "| terminal", term and (term["status"], term["reason"], "%.2f s after sigterm" % (term["t"] - sig["t"])))
ok = term is not None and term["status"] == "logout" and st["source"] == "sigterm" and term["written_by"] == "worker"
ok &= term["reason"] in ("user_manager_stopping", "controller_logout") and term["unresolved_receipts"] == []
ok &= [e["payload"]["by"] for e in jr["events"] if e["kind"] == "logout_observed"] == ["sigterm"] and len(jr["seal"]) == 1
ok &= all(o["status"] == "cancelled" for o in jr["orders"]) and any(c["status"] == "withdrawn" for c in jr["commands"])
ok &= stop is not None and sig["t"] >= float(stop.group(1)) and term["t"] - float(stop.group(1)) < 5
sys.exit(0 if ok else 1)
EOF

# 8.5o logs out through COSMIC's dialog: cosmic-session then ends the login at once. (Run 1 used terminate-session
# here, and with lingering off COSMIC's cosmic-settings process ignored SIGTERM until the scope's 90 s stop timeout,
# so the login was removed 90 s late and the 30 s supervisor acted first: finding M4-3.)
step "8.5o (lingering off) 8.5 again at the last logout, through COSMIC's dialog: how long does a logout end really get? (M3-7 against D24)"
G6=$(gstart); note "G6=$G6"
A "$G6" 'clipper service start; sleep 2; clipper hello >/dev/null && echo service up' | tee -a "$LOG"
S6=$(newsess "$G6" "--fault cancel_stall"); note "S6=$S6"
a=$(order "$G6" "$S6" 10); approve "$G6" "$S6" "$a" >> "$LOG"; sleep 1
E85o=$(P journal "$S6" | J "d['max_event_id']")
settle_logins "$G6"; o "loginctl list-sessions --no-legend" | tee "$EV/8.5o-logins-before.txt" | tee -a "$LOG"
T85o=$(date +%s); menu_logout 8.5o
waitum_off 150; note "user@1000: $(um_active)"
save 8.5o-journal-before-restart.json P journal "$S6"; save 8.5o-appdb-before-restart.json P appdb "$S6"
logs 8.5o "$S6"; journals 8.5o "$((T85o - 2))"
g 'clipper service start'; for _ in $(seq 1 30); do [ -n "$(lc takeover "$S6")" ] && break; sleep 1; done
save 8.5o-journal.json P journal "$S6"; save 8.5o-appdb.json P appdb "$S6"; logs 8.5o-after-restart "$S6"
check 8.5o "lingering off, last logout through COSMIC's dialog: an overrunning logout end never seals a clean 'logout'; it is cut short by the user manager's stop (10 s after the login is removed, plus its 5 s stop timeout) or by its own 30 s budget, whichever comes first, and the next start's takeover records 'interrupted' / 'logout_timeout'; every event kept. Records which came first and when" \
  python3 - "$EV" "$G6" "$E85o" <<'PYEOF'
import json, re, sys
ev, g6, e = sys.argv[1:]
before = json.load(open(f"{ev}/8.5o-journal-before-restart.json")); jr = json.load(open(f"{ev}/8.5o-journal.json"))
ad0 = json.load(open(f"{ev}/8.5o-appdb-before-restart.json")); ad = json.load(open(f"{ev}/8.5o-appdb.json"))
lc = [json.loads(l) for l in open(f"{ev}/8.5o-lifecycle.jsonl") if l.strip()]
wk = [json.loads(l) for l in open(f"{ev}/8.5o-worker.jsonl") if l.strip()]
sj = open(f"{ev}/8.5o-system-journal.log").read()
det = next(l for l in lc if l["event"] == "logout_detected")
started = next(w for w in wk if w["event"] == "worker_started")
rm = re.search(rf"^(\d+\.\d+) \S+ systemd-logind\[\d+\]: Removed session {g6}\.", sj, re.M)
stop = re.search(r"^(\d+\.\d+) \S+ systemd\[1\]: Stopping user@1000\.service", sj, re.M)
kill = re.search(rf"^(\d+\.\d+) \S+ systemd\[1\]: user@1000\.service: Killing process {started['pid']} \(python\) with signal SIGKILL", sj, re.M)
exc = next((x for x in before["events"] if x["kind"] == "end_budget_exceeded"), None)
term = jr["terminal"][0]
rel = lambda m: float(m.group(1)) - det["t"] if m else None
first = "user manager SIGKILL" if kill and not exc else ("worker's own 30 s budget" if exc and not kill else "?")
vals = [rel(rm), rel(stop), rel(kill), exc and exc["t"] - det["t"]]
print("detected +0 | login removed %s | user manager stop %s | worker SIGKILL %s | own budget %s | first: %s"
      % tuple(["+%.1f s" % v if v is not None else "-" for v in vals] + [first]))
print("supervised stop:", any(l["event"] == "logout_timeout_supervised_stop" for l in lc), "| ending persisted:",
      [(x["cause"], x["source"]) for x in ad0["ending"]], "| terminal", term["status"], term["reason"], term["written_by"])
ok = before["terminal"] == [] and before["seal"] == [] and first != "?"
ok &= bool(ad0["ending"]) and ad0["ending"][0]["cause"] == "logout"
ok &= term["status"] == "interrupted" and term["reason"] == "logout_timeout" and term["written_by"] == "service-takeover"
ok &= len(term["unresolved_receipts"]) == 2 and term["last_event_id"] == jr["max_event_id"] == before["max_event_id"]
ok &= jr["event_count"] == jr["max_event_id"] > int(e) and len(jr["seal"]) == 1
ok &= ad["session"][0]["status"] == "ended:interrupted"
sys.exit(0 if ok else 1)
PYEOF

step "integrity of every database"
save 8.9-integrity.json P integrity; cat "$EV/8.9-integrity.json" | tee -a "$LOG"
check 8.9 "app.db and every session journal pass integrity_check" \
  python3 -c "import json,sys; d=json.load(open('$EV/8.9-integrity.json')); print(d); sys.exit(0 if d and all(v == 'ok' for v in d.values()) else 1)"
o "sudo cp $ST/lifecycle.log /tmp/lifecycle.log; sudo cp $ST/worker.log /tmp/worker.log; sudo chmod 644 /tmp/lifecycle.log /tmp/worker.log"
scp -q -F "$HOME/vms/clipper-0b/ssh_config" observer@clipper-0b:/tmp/lifecycle.log observer@clipper-0b:/tmp/worker.log "$EV/"
step "done"; cat "$EV/check8-results.txt"

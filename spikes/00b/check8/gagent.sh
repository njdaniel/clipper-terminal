#!/usr/bin/env bash
# Check 8 harness agent INSIDE a login. It is started the way that login starts programs (the desktop's launcher for
# the graphical login, the SSH session itself for an SSH login), so the service attributes its commands to that
# login exactly as it would a desktop app's or a terminal's (logins.login_of_pid).
# Input: lines "<id><TAB><base64 command>" on the FIFO ~/check8/agent-<login>.in; output: ~/check8/agent-<login>.out.<id>,
# then the exit status in ~/check8/agent-<login>.done.<id>. It exits when its login is closing or gone, so it never
# keeps a login open after logout.
set -u
PY=$(ls -d /opt/clipper/*/venv/bin/python | sort -V | tail -1)
# the login this agent belongs to, found as the service finds a caller's: audit session, else the display server
SID=$("$PY" -I -c 'from clipper_spike import logins; print(logins.my_login()["login"])'); MAIN=$$
D=$HOME/check8; IN=$D/agent-$SID.in
mkdir -p "$D"; rm -f "$IN"; mkfifo "$IN"
echo "{\"login\":\"$SID\",\"pid\":$$,\"started\":$(date +%s.%N)}" > "$D/agent-$SID.ready"
watch_login() {
  while :; do
    st=$(loginctl show-session "$SID" -p State --value 2>/dev/null || echo gone)
    if [ "$st" != active ] && [ "$st" != online ]; then
      echo "{\"login\":\"$SID\",\"state\":\"$st\",\"t\":$(date +%s.%N)}" > "$D/agent-$SID.exit"
      rm -f "$IN"; kill -TERM "$MAIN" 2>/dev/null; exit 0
    fi
    sleep 0.5
  done
}
watch_login &
exec 3<>"$IN"
while IFS=$'\t' read -r id cmd <&3; do
  bash -c "$(printf %s "$cmd" | base64 -d)" > "$D/agent-$SID.out.$id" 2>&1
  echo $? > "$D/agent-$SID.done.$id"
done

#!/usr/bin/env bash
# Host side: run one command through the agent of login <login> in the guest and print its output.
#   agentctl.sh <login> '<command>' [timeout_s]      exit status = the command's (97 no agent, 98 timed out)
# AGENT_VIA=observer reaches the guest as the `observer` account (sudo -u clipper), so no clipper login is opened.
set -u
L=$1; B64=$(printf %s "$2" | base64 -w0); TO=${3:-90}; ID=$(date +%s%N)
if [ "${AGENT_VIA:-clipper}" = observer ]; then U=observer; PRE="sudo -u clipper"; else U=clipper; PRE=""; fi
ssh -F "$HOME/vms/clipper-0b/ssh_config" -o BatchMode=yes -o ConnectTimeout=5 -l "$U" clipper-0b \
  "$PRE bash -s -- $L $ID $TO $B64" <<'REMOTE'
L=$1; ID=$2; TO=$3; B64=$4; D=/home/clipper/check8
test -p "$D/agent-$L.in" || { echo "no agent for login $L" >&2; exit 97; }
printf '%s\t%s\n' "$ID" "$B64" > "$D/agent-$L.in"
for _ in $(seq 1 $((TO * 5))); do test -f "$D/agent-$L.done.$ID" && break; sleep 0.2; done
cat "$D/agent-$L.out.$ID" 2>/dev/null
test -f "$D/agent-$L.done.$ID" || exit 98
exit "$(cat "$D/agent-$L.done.$ID")"
REMOTE

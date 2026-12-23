#!/usr/bin/env bash
# alternate variant shells (all five indicators), each run holding the shared vdesk lock
A=$HOME/tmp/claude-1000/agent-30b; WT=<worktree>
OUT=$A/$1; shift; mkdir -p $OUT
for pass in ${PASSES:-1 2}; do for v in "$@"; do
  echo "$(date +%T) $v-$pass load $(cut -d' ' -f1-3 /proc/loadavg)" >> $OUT/measure.log
  SETUPS="${SETUPS:-all5=ema:20,vwap,rmi:14:5,vdelta,cvd}" flock $HOME/tmp/claude-1000/s/885464975381/scratchpad/vdesk.lock \
    bash $WT/spikes/00c/harness/d37_fps_split.sh $A/nb-$v :94 $OUT/$v-$pass ${ROUNDS:-3} >> $OUT/measure.log 2>&1
done; done
echo "$(date +%T) done" >> $OUT/measure.log

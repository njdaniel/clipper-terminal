#!/usr/bin/env bash
# mkvar.sh <name> <hair> <kx>: set the knobs, build in nb-base, copy the binary to a light build dir nb-<name>
set -euo pipefail
A=$HOME/tmp/claude-1000/agent-30b; WT=<worktree>
sed -i "s/^const THIN_X = { hair: [0-9], kx: [0-9] };/const THIN_X = { hair: $2, kx: $3 };/" $WT/spikes/00b/shell/ui/chart.js
grep -n "^const THIN_X" $WT/spikes/00b/shell/ui/chart.js
bash $WT/spikes/00b/build/build-shell22.sh $A/nb-base > $A/build-$1.log 2>&1
mkdir -p $A/nb-$1/shell; cp $A/nb-base/shell/clipper-shell $A/nb-$1/shell/; ln -sfn ~/vms/clipper-0b/build-0c-view/dev-venv $A/nb-$1/dev-venv
sha256sum $A/nb-$1/shell/clipper-shell

#!/bin/bash
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
# Issue #17 matched-gesture runs on the VM's Xvfb :90 (software rendering; diagnostic only).
set -u
O=~/e17out/final; mkdir -p $O
M="python3 -I $HOME/e17tools/measure.py"
CG="/sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/clipper.service"
SOAK=${SOAK:-10}
{
date -Is; uname -r; dpkg -l libwebkit2gtk-4.1-0 | tail -1; DISPLAY=:90 glxinfo -B | grep "renderer string"
$M --name opentern --out $O --settle 30 --gesture 60 --soak-min $SOAK -- \
   $HOME/e17/opentern/x/opentern-x86_64-unknown-linux-gnu/opentern --demo > $O/opentern.stdout 2>&1
$M --name sandchart --out $O --settle 30 --gesture 60 --soak-min $SOAK -- \
   env GDK_BACKEND=x11 NO_AT_BRIDGE=1 sandchart-app > $O/sandchart.stdout 2>&1
$M --name clipper --out $O --settle 30 --gesture 60 --soak-min $SOAK --cgroup $CG --hctl $HOME/e17tools/hctl.py -- \
   env GDK_BACKEND=x11 NO_AT_BRIDGE=1 CLIPPER_HARNESS=1 /usr/bin/clipper-shell > $O/clipper.stdout 2>&1
$M --name degenview --out $O --settle 30 --gesture 30 -- \
   env NO_AT_BRIDGE=1 $HOME/e17/degenview/x/degenview > $O/degenview.stdout 2>&1
systemctl --user stop clipper.service
date -Is
} > $O/run-all.log 2>&1
touch $O/DONE

#!/bin/bash
# SPDX-FileCopyrightText: 2026 Whalesback Systems LLC
# SPDX-License-Identifier: AGPL-3.0-or-later
# Private Xvfb desktop :90 inside the clipper-0b VM (issue #17). Run under dbus-run-session.
set -u
Xvfb :90 -screen 0 1920x1080x24 -nolisten tcp +extension GLX +extension DAMAGE >/tmp/e17-xvfb.log 2>&1 &
XPID=$!
sleep 2
DISPLAY=:90 xfwm4 --compositor=off >/tmp/e17-xfwm4.log 2>&1 &
WPID=$!
echo "xvfb=$XPID xfwm4=$WPID" > /tmp/e17-vdesk.pids
wait $XPID

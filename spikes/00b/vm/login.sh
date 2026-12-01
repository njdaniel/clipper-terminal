#!/usr/bin/env bash
# Log `clipper` in at the COSMIC greeter (graphical session on seat0) by typing the stored password.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
"$HERE/keys.py" type "$(cat ~/vms/clipper-0b/guest-password)"
"$HERE/keys.py" key KEY_ENTER

#!/usr/bin/env bash
# Proof 0B M0 (D31): baseline the freshly installed Pop!_OS 24.04 guest. Runs IN the guest as `clipper`
# (over SSH from the host), with sudo. Idempotent.
#   ssh -F ~/vms/clipper-0b/ssh_config clipper-0b 'bash -s' < provision-guest.sh > guest-versions.txt
# Test-harness settings, which are not product behaviour and are recorded in the evidence:
#   * passwordless sudo for `clipper` (automation only; the product never uses sudo except dpkg);
#   * user `intruder` (wrong-UID tests, check 6.1);
#   * the 2 GiB data disk formatted ext4 but NOT mounted (mounted only for the disk-full tests, check 9.7);
#   * lingering enabled, matching the reference (Linger=yes); check 8.7 toggles it;
#   * sleep targets masked: the desktop otherwise auto-suspends the idle guest mid-test (found in M1).
# No developer toolchain and no test packages are installed here: check 5.3 needs a clean guest.
set -euo pipefail

echo "## sudo"
echo "clipper ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/90-clipper-0b-harness >/dev/null
sudo chmod 0440 /etc/sudoers.d/90-clipper-0b-harness
sudo visudo -cq && echo "passwordless sudo for clipper: ok"

echo "## users"
id intruder >/dev/null 2>&1 || sudo useradd --create-home --shell /bin/bash intruder
id clipper; id intruder

echo "## data disk"
if ! sudo blkid /dev/vdb >/dev/null 2>&1; then sudo mkfs.ext4 -q -L clipper-data /dev/vdb; fi
sudo blkid /dev/vdb
sudo mkdir -p /mnt/clipper-data

echo "## lingering"
sudo loginctl enable-linger clipper
loginctl show-user clipper -p Linger

echo "## sleep (harness: no idle suspend)"
sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target >/dev/null 2>&1
systemctl is-enabled suspend.target || true

echo "## versions"
. /etc/os-release; echo "os: $PRETTY_NAME ($VERSION_ID)"
echo "kernel: $(uname -r)"
echo "glibc: $(ldd --version | head -1)"
echo "systemd: $(systemctl --version | head -1)"
for p in libwebkit2gtk-4.1-0 libjavascriptcoregtk-4.1-0 libsqlite3-0 cosmic-session cosmic-comp cosmic-greeter \
         libayatana-appindicator3-1 dbus openssh-server xwayland; do
  printf '%s: %s\n' "$p" "$(dpkg-query -W -f='${Version}' "$p" 2>/dev/null || echo 'not installed')"
done
echo "sessions:"; loginctl list-sessions --no-legend
echo "display: XDG_SESSION_TYPE of graphical session ->"
for s in $(loginctl list-sessions --no-legend | awk '{print $1}'); do
  printf '  %s type=%s class=%s\n' "$s" "$(loginctl show-session "$s" -p Type --value)" "$(loginctl show-session "$s" -p Class --value)"
done
echo "toolchain present (must be none for check 5.3):"
for t in gcc cc g++ clang make rustc cargo python3-dev; do command -v "$t" >/dev/null && echo "  $t: $(command -v "$t")"; done
dpkg -l python3-dev build-essential 2>/dev/null | awk '/^ii/{print "  pkg:", $2}'
echo "python3 (system): $(python3 --version 2>&1)"
echo "yama ptrace_scope: $(cat /proc/sys/kernel/yama/ptrace_scope)"

#!/usr/bin/env bash
# Pop!_OS 24.04 / Ubuntu noble amd64, pinned to the runtime versions on the
# measurement host. On a machine with GTK3/DBus development packages, skip this.
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
mkdir -p .work/{debs,sysroot}
cd .work/debs

# Only download development packages; no system install or upgrade.
grep -v '^libgdk-pixbuf-2.0-dev=' ../../dev-packages.txt | xargs apt-get download
# This exact installed version was superseded in the live APT index.
gdk_deb=libgdk-pixbuf-2.0-dev_2.42.10+dfsg-3ubuntu3.3_amd64.deb
if [[ ! -f "$gdk_deb" ]]; then
    curl -fsSL "https://snapshot.ubuntu.com/ubuntu/20261101T000000Z/pool/main/g/gdk-pixbuf/$gdk_deb" -o "$gdk_deb"
fi
[[ $(dpkg-deb -f "$gdk_deb" Version) == 2.42.10+dfsg-3ubuntu3.3 ]]
for package in *.deb; do
    dpkg-deb -x "$package" ../sysroot
done

# Development packages provide relative linker symlinks; the corresponding
# SONAME files are already installed in /usr/lib. Repair only extracted links
# that have a real system runtime target. Leave optional unused links alone.
python3 - <<'PY'
from pathlib import Path

root = Path("../sysroot").resolve()
for link in (root / "usr/lib").rglob("*.so"):
    if link.is_symlink() and not link.exists():
        system_link = Path("/") / link.relative_to(root)
        target = system_link.parent / link.readlink()
        if target.exists():
            link.unlink()
            link.symlink_to(target.resolve())
PY

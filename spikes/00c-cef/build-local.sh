#!/usr/bin/env bash
# Host runtime libraries plus user-local development packages (no apt install).
set -euo pipefail
cd "$(dirname "$0")"
root=$PWD
work=$root/.work
sysroot=$work/sysroot
lib=$sysroot/usr/lib/x86_64-linux-gnu
mkdir -p "$work/debs" "$sysroot" "$work/cef" "$work/tmp" "$root/evidence"
if [[ ! -f "$work/dev-ready" ]]; then
  (
    cd "$work/debs"
    while read -r package version; do
      apt-get download "$package=$version"
    done < "$root/evidence/dev-deps-versions.txt"
  )
  for deb in "$work/debs"/*.deb; do dpkg-deb -x "$deb" "$sysroot"; done
  # pkg-config must point to the extracted headers and unversioned linker symlinks.
  find "$sysroot/usr" -type f -name '*.pc' -exec sed -i "s|^prefix=/usr$|prefix=$sysroot/usr|" {} +
  # Runtime libraries already exist on this host; resolve local dev symlinks to them.
  for link in "$lib"/*.so; do
    [[ -L "$link" && ! -e "$link" ]] || continue
    target=$(readlink "$link")
    if [[ -e "/usr/lib/x86_64-linux-gnu/$target" && ! -e "$lib/$target" ]]; then
      ln -s "/usr/lib/x86_64-linux-gnu/$target" "$lib/$target"
    fi
  done
  touch "$work/dev-ready"
fi
export PKG_CONFIG_PATH="$lib/pkgconfig:$sysroot/usr/share/pkgconfig"
export LIBRARY_PATH="$lib"
export CARGO_HOME="$work/cargo" CARGO_TARGET_DIR="$work/target" CEF_PATH="$work/cef"
export TMPDIR="$work/tmp"
# Limit build contention on the shared reference workstation.
exec cargo +1.99.1 build --release --locked --jobs 3 "$@"

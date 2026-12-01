#!/usr/bin/env bash
# Proof 0B M1 (check 5.1): build clipper-runtime-<v> and clipper <v> for each version, in the 22.04 image.
# Each runtime is built AT its final path /opt/clipper/<v>/ inside the container, then packaged as-is:
#   python/  standalone CPython (python-build-standalone), installed by uv at this final path
#   venv/    created by that interpreter at the final path; locked wheels only (hashes required)
#   RUNTIME.json  written last (completeness marker read by the service and launchers)
#   ./build-packages22.sh <out_dir> 0.0.1 0.0.2
# Needs <out_dir>/engine/dist/*.whl (build-engine22.sh) and <out_dir>/shell/clipper-shell (build-shell22.sh).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
OUT=$(realpath "$1"); shift
docker run --rm \
  -v "$REPO":/src:ro -v "$OUT":/work \
  -v clipper0b-uv-cache:/cache/uv \
  -e VERSIONS="$*" -e HOST_UID="$(id -u):$(id -g)" \
  clipper-0b-build22 bash -euo pipefail -c '
S=/src/spikes/00b
ENG=$(ls /work/engine/dist/nautilus_trader-2.0.0rc9-*.whl)
ENG_SHA=$(sha256sum "$ENG" | cut -d" " -f1)
grep -q "$ENG_SHA" /work/evidence/build/wheel.sha256 || { echo "engine wheel hash mismatch" >&2; exit 1; }
PY_VER=3.13.14
mkdir -p /work/debs /work/evidence/packages

for V in $VERSIONS; do
  P=/opt/clipper/$V
  rm -rf "$P" /tmp/spike && mkdir -p "$P"
  # CPython installed by uv directly under the final prefix: uv rewrites sysconfig for the install
  # location, so it must be the final one (a copy would keep the staging path).
  export UV_PYTHON_INSTALL_DIR="$P/python"
  uv python install -q --no-bin "$PY_VER"
  PYBIN=$(uv python find --managed-python "$PY_VER")
  uv python list "$PY_VER" --only-installed --output-format json > "/work/evidence/packages/python-build-standalone-$V.json"
  rm -rf "$P/python/.lock" "$P/python/.temp" "$P/python/.cache" "$P/python/.gitignore"
  unset UV_PYTHON_INSTALL_DIR
  "$PYBIN" -m venv --without-pip "$P/venv"
  uv pip install -q --python "$P/venv/bin/python" --require-hashes --only-binary :all: --no-deps \
      --compile-bytecode -r "$S/pkg/runtime/requirements.lock"
  # by name from a local find-links dir: a direct file install would record the staging path in direct_url.json
  uv pip install -q --python "$P/venv/bin/python" --no-deps --compile-bytecode --no-index \
      --find-links "$(dirname "$ENG")" "nautilus_trader==2.0.0rc9"
  cp -r "$S/src" /tmp/spike
  sed -i "s/^__version__ = .*/__version__ = \"$V\"/" /tmp/spike/clipper_spike/__init__.py
  (cd /tmp/spike && uv build -q --wheel -o /tmp/spike/dist)
  # --no-cache: the spike wheel keeps its name and version across rebuilds, and a cached copy was once
  # installed instead of the fresh build (found in M2). The guard below fails the build on any mismatch.
  uv pip install -q --no-cache --python "$P/venv/bin/python" --no-deps --compile-bytecode --no-index \
      --find-links /tmp/spike/dist "clipper-spike==$V"
  SP=$("$P/venv/bin/python" -I -c "import clipper_spike,os;print(os.path.dirname(clipper_spike.__file__))")
  for f in /tmp/spike/clipper_spike/*.py; do
    cmp -s "$f" "$SP/$(basename "$f")" || { echo "installed $(basename "$f") differs from the source" >&2; exit 1; }
  done
  SQLITE=$("$P/venv/bin/python" -I -c "import sqlite3;print(sqlite3.sqlite_version)")
  printf "{\"version\":\"%s\",\"python\":\"%s\",\"sqlite\":\"%s\",\"engine_wheel_sha256\":\"%s\",\"lock_sha256\":\"%s\"}\n" \
    "$V" "$PY_VER" "$SQLITE" "$ENG_SHA" "$(sha256sum "$S/pkg/runtime/requirements.lock" | cut -d" " -f1)" > "$P/RUNTIME.json"
  "$P/venv/bin/python" -I -m pip --version >/dev/null 2>&1 && { echo "pip must not be in the runtime" >&2; exit 1; }

  # ---- runtime package
  R=/tmp/pkg/clipper-runtime-$V; rm -rf "$R"; mkdir -p "$R/DEBIAN" "$R/opt/clipper"
  cp -a "$P" "$R/opt/clipper/$V"
  GLIBC=$(find "$P" -type f \( -name "*.so*" -o -perm -u+x \) -exec sh -c "file -b \"\$1\" | grep -q ELF && objdump -T \"\$1\"" _ {} \; 2>/dev/null \
          | grep -o "GLIBC_[0-9.]*" | sed "s/GLIBC_//" | sort -uV | tail -1)
  SIZE=$(du -sk "$R/opt" | cut -f1)
  for f in control prerm postinst postrm; do
    sed -e "s/@VERSION@/$V/g" -e "s/@GLIBC@/$GLIBC/g" -e "s/@SIZE@/$SIZE/g" "$S/pkg/runtime/$f.in" > "$R/DEBIAN/$f"
  done
  chmod 0755 "$R/DEBIAN/prerm" "$R/DEBIAN/postinst" "$R/DEBIAN/postrm"
  dpkg-deb --root-owner-group -Zxz --build "$R" "/work/debs/clipper-runtime-${V}_${V}_amd64.deb" >/dev/null

  # ---- clipper package (shell, launchers, units)
  C=/tmp/pkg/clipper-$V; rm -rf "$C"
  install -d "$C/DEBIAN" "$C/usr/bin" "$C/usr/lib/clipper" "$C/usr/lib/systemd/user" "$C/usr/share/applications"
  install -m 0755 "$S/pkg/clipper/clipper" "$S/pkg/clipper/clipper-mcp" "$C/usr/bin/"
  install -m 0755 "$S/pkg/clipper/resolve-runtime" "$S/pkg/clipper/clipper-service" "$C/usr/lib/clipper/"
  install -m 0755 /work/shell/clipper-shell "$C/usr/lib/clipper/clipper-shell"
  ln -s ../lib/clipper/clipper-shell "$C/usr/bin/clipper-shell"
  echo "$V" > "$C/usr/lib/clipper/default-runtime"
  sed "s/@VERSION@/$V/g" "$S/pkg/clipper/clipper.service.in" > "$C/usr/lib/systemd/user/clipper.service"
  install -m 0644 "$S/pkg/clipper/clipper.desktop" "$C/usr/share/applications/clipper.desktop"
  install -m 0755 "$S/pkg/clipper/prerm" "$C/DEBIAN/prerm"
  mkdir -p /tmp/shl/debian && printf "Source: clipper\n\nPackage: clipper\nArchitecture: amd64\n" > /tmp/shl/debian/control
  SHL=$(cd /tmp/shl && dpkg-shlibdeps -O "$C/usr/lib/clipper/clipper-shell" 2>/dev/null | sed -n "s/^shlibs:Depends=//p")
  SIZE=$(du -sk "$C/usr" | cut -f1)
  sed -e "s/@VERSION@/$V/g" -e "s/@SHLIBDEPS@/$SHL/" -e "s/@SIZE@/$SIZE/" "$S/pkg/clipper/control.in" > "$C/DEBIAN/control"
  dpkg-deb --root-owner-group -Zxz --build "$C" "/work/debs/clipper_${V}_amd64.deb" >/dev/null
  echo "built $V: runtime glibc>=$GLIBC sqlite=$SQLITE"
done
cd /work/debs && sha256sum *.deb > SHA256SUMS && cat SHA256SUMS
for d in *.deb; do echo "== $d"; dpkg-deb -f "$d" Package Version Depends; done > /work/evidence/packages/control-fields.txt
chown -R "$HOST_UID" /work/debs /work/evidence'

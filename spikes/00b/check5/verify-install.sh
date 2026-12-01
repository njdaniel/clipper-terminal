#!/usr/bin/env bash
# Proof 0B check 5.2 (runs IN the guest as `clipper`): verify every installed runtime and every launcher.
#   interpreter symlink, pyvenv.cfg, sys.executable and sys.base_prefix (direct, via each launcher, via the
#   service and via a worker), ldd of every ELF file, native imports, and a scan for build-host paths.
# Prints a report; exit status 1 if any verification fails.
set -uo pipefail
fail=0
bad() { echo "  FAIL: $*"; fail=1; }
# Our build's staging locations (container mounts and temp dirs): must not appear in any installed file.
STAGING='/opt/cargo /opt/rustup /work/ /src/spikes /opt/uv-python /cache/uv /tmp/spike /tmp/pkg /tmp/shl'
# Generic home paths: reported (not failed), because hash-locked third-party PyPI wheels carry their own
# upstream build paths and README text; any hit in a file WE build is promoted to a failure below.
GENERIC='/root/ /home/'
# Explicit, visible exception: build-provenance SBOMs record where the wheel was built. Not read at runtime.
EXCEPT_RE='\.dist-info/sboms/'

for P in /opt/clipper/*/; do
  P=${P%/}; V=$(basename "$P")
  echo "== runtime $V ($P)"
  echo "  RUNTIME.json: $(cat "$P/RUNTIME.json")"
  for l in python python3 python3.13; do
    t=$(readlink -f "$P/venv/bin/$l"); echo "  venv/bin/$l -> $(readlink "$P/venv/bin/$l")  [resolves to $t]"
    case "$t" in "$P/python/"*) ;; *) bad "venv/bin/$l resolves outside $P/python: $t" ;; esac
  done
  echo "  pyvenv.cfg:"; sed 's/^/    /' "$P/venv/pyvenv.cfg"
  grep -q "^home = $P/python/" "$P/venv/pyvenv.cfg" || bad "pyvenv.cfg home is not under $P/python"
  "$P/venv/bin/python" -I - "$P" <<'PY' || fail=1
import sys, sqlite3, importlib
P = sys.argv[1]
print(f"  sys.executable={sys.executable}\n  sys.prefix={sys.prefix}\n  sys.base_prefix={sys.base_prefix}\n  sqlite={sqlite3.sqlite_version}")
ok = sys.executable.startswith(P + "/venv/") and sys.prefix == P + "/venv" and sys.base_prefix.startswith(P + "/python/")
for m in ("nautilus_trader._libnautilus", "nautilus_trader.model", "fastapi", "uvicorn", "httpx", "clipper_spike.service"):
    importlib.import_module(m)
print("  native and service imports: ok")
if not ok:
    print("  FAIL: interpreter paths not under the runtime prefix"); sys.exit(1)
PY
  nelf=0; nf=0; outside=""
  while IFS= read -r f; do
    nelf=$((nelf+1))
    out=$(ldd "$f" 2>&1)
    if grep -q "not found" <<<"$out"; then
      # ldd on an extension module alone lacks the interpreter's search path: decide by importing it
      mod=$(basename "$f" | cut -d. -f1)
      if [[ $f == */lib-dynload/* ]] && "$P/venv/bin/python" -I -c "import $mod" 2>/dev/null; then
        echo "  note: ldd alone cannot resolve $(grep 'not found' <<<"$out" | awk '{print $1}' | tr '\n' ' ')for $mod; 'import $mod' under the runtime succeeds"
      else
        nf=$((nf+1)); bad "ldd: $f: $(grep 'not found' <<<"$out" | head -2 | tr '\n' ' ')"
      fi
    fi
    outside+=$(awk '/=>/ && $3 != "not" {print $3}' <<<"$out" | grep -vE "^(/lib|/usr/lib|$P/)" ; echo)
  done < <(find "$P" -type f -exec sh -c 'file -b "$1" | grep -q "^ELF" && echo "$1"' _ {} \;)
  echo "  ELF files: $nelf; unresolved: $nf; libraries resolved outside /lib, /usr/lib and the prefix: $(sort -u <<<"$outside" | grep -c . || true)"
done

echo "== clipper package"
dpkg-query -W -f='  clipper ${Version}\n' clipper
echo "  default-runtime: $(cat /usr/lib/clipper/default-runtime); resolve-runtime -> $(/usr/lib/clipper/resolve-runtime)"
out=$(ldd /usr/lib/clipper/clipper-shell 2>&1); grep -q "not found" <<<"$out" && bad "clipper-shell: unresolved libraries"
echo "  clipper-shell: $(grep -c '=>' <<<"$out") shared libraries, all resolved: $(grep -q 'not found' <<<"$out" && echo no || echo yes)"
for launcher in "clipper runtime info" "clipper-mcp --runtime-info"; do
  echo "  launcher: $launcher"; $launcher | sed 's/^/    /'
done
if [ -S "${XDG_RUNTIME_DIR}/clipper/service.sock" ]; then
  echo "  service (over the socket):"
  clipper status | python3 -c "import json,sys; b=json.load(sys.stdin)['body']; [print(f'    {k}={b[k]}') for k in ('runtime','code_version','sys_executable','sys_prefix','sys_base_prefix','state_file_active')]"
fi
for j in "${XDG_STATE_HOME:-$HOME/.local/state}"/clipper/jobs/*.json; do
  [ -e "$j" ] || continue
  python3 -c "import json,sys; b=json.load(open(sys.argv[1])); print(f\"  worker {b['job_id']}: runtime={b['runtime']} exe={b['exe']} sys_executable={b['sys_executable']} base_prefix={b['sys_base_prefix']} state={b['state']}\")" "$j"
done

echo "== build-host path scan (installed files)"
files=$( (find /opt/clipper -type f; dpkg -L clipper | while read -r f; do [ -f "$f" ] && echo "$f"; done) )
ours_re='/(clipper_spike|nautilus_trader)[^/]*/|/usr/lib/clipper/|/usr/bin/clipper|/RUNTIME.json$|/venv/bin/|/pyvenv.cfg$'
for pat in $STAGING $GENERIC; do
  hits=$(xargs -d '\n' grep -laF -- "$pat" <<<"$files" 2>/dev/null)
  exc=$(grep -E "$EXCEPT_RE" <<<"$hits"); hits=$(grep -vE "$EXCEPT_RE" <<<"$hits" | grep .)
  [ -n "$exc" ] && echo "  $pat: EXCEPTION (build-provenance SBOM, not read at runtime): $(tr '\n' ' ' <<<"$exc")"
  if [ -z "$hits" ]; then echo "  $pat: none"; continue; fi
  if [[ " $GENERIC " == *" $pat "* ]]; then
    mine=$(grep -E "$ours_re" <<<"$hits")
    if [ -n "$mine" ]; then bad "'$pat' in files Clipper builds: $(head -3 <<<"$mine" | tr '\n' ' ')"
    else echo "  $pat: upstream third-party only (informational): $(sed 's#.*/site-packages/##' <<<"$hits" | cut -d/ -f1 | sort -u | tr '\n' ' ')"; fi
  else
    bad "staging path '$pat' in: $(head -3 <<<"$hits" | tr '\n' ' ')"
  fi
done
echo "== verdict: $([ $fail = 0 ] && echo PASS || echo FAIL)"
exit $fail

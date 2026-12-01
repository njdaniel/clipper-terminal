"""Synthetic worker (proof 0B check 5). Runs as a transient systemd user unit whose ExecStart names the
runtime interpreter by absolute path. It imports the engine's native module (so the runtime prefix is
mapped, as a real worker's is) and writes a heartbeat file every second until its duration elapses.

  /opt/clipper/<v>/venv/bin/python -I -m clipper_spike.worker <job_id> <seconds>
"""

from __future__ import annotations

import json
import os
import sys
import time

from . import __version__, paths


def main() -> int:
    job_id, seconds = sys.argv[1], float(sys.argv[2])
    import nautilus_trader
    from nautilus_trader.model import Price, Quantity  # native (pyo3) types: maps the engine library

    beat = paths.state_dir() / "jobs" / f"{job_id}.json"
    beat.parent.mkdir(parents=True, exist_ok=True)
    info = {
        "job_id": job_id, "pid": os.getpid(), "code_version": __version__, "runtime": paths.this_runtime(),
        "sys_executable": sys.executable, "sys_prefix": sys.prefix, "sys_base_prefix": sys.base_prefix,
        "exe": os.readlink("/proc/self/exe"), "engine": nautilus_trader.__version__,
        "engine_file": nautilus_trader.__file__, "invocation_id": os.environ.get("INVOCATION_ID"),
        "started": time.time(),
    }
    end = time.monotonic() + seconds
    n = 0
    while True:
        acc = Price.from_str("100.00")
        for _ in range(2000):
            acc = Price.from_str(str(acc)) if acc else acc
            Quantity.from_int(1)
        n += 1
        tmp = beat.with_suffix(".tmp")
        tmp.write_text(json.dumps({**info, "iterations": n, "last_beat": time.time(), "state": "running"}))
        os.replace(tmp, beat)
        if time.monotonic() >= end:
            break
        time.sleep(1)
    beat.write_text(json.dumps({**info, "iterations": n, "last_beat": time.time(), "state": "finished"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

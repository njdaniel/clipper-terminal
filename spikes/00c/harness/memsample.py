#!/usr/bin/env python3
"""Proof 0C (check 10, D27): sample memory per process group to JSONL.

  python3 -I memsample.py --out mem.jsonl [--interval 60] [--duration S] [--shell-exe PATH]
                          [--service-match TEXT | --service-pid PID] [--runtime webkit|cef] [--vdesk-diagnostic]

Groups, by the current user's processes only:
  shell     clipper-shell processes (optionally only those whose /proc/<pid>/exe is --shell-exe)
  webviews  WebKit*Process descendants of those shells, by kind (web, network, gpu).
            With --runtime cef, the shell is the browser process and all of its descendants
            are sampled by kind. CEF requires an exact --shell-exe.
            CEF and --vdesk-diagnostic samples include per-kind fd, sync_file and SysV PSS counts.
  service   the Python service (cmdline contains clipper_spike.service, and --service-match if given) and its
            descendants that are not workers
  workers   every process in a clipper-job-*.service or clipper-session-*.service cgroup (NautilusTrader workers),
            plus each such unit's cgroup memory.current and memory.peak while it exists

Per group: PSS and RSS (KiB, from /proc/<pid>/smaps_rollup), process count, pids. Total GPU memory in use
(nvidia-smi) is recorded per sample; per-process GPU memory is not available for graphics clients.
Orphans: a webview process once seen under a sampled shell that is alive while none of its recorded shells is.
Reads /proc and /sys only; changes nothing. Stop with SIGINT/SIGTERM (the last sample is flushed).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

UID = os.getuid()
WORKER_UNIT = re.compile(r"/(clipper-(?:job|session)-[^/]+\.service)(?:/|$)")
WEBKIT_KIND = {"WebKitWebProces": "web", "WebKitNetworkPr": "network", "WebKitGPUProces": "gpu"}   # comm is cut to 15 characters


def read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def procs() -> dict[int, dict]:
    out = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            if os.stat(f"/proc/{pid}").st_uid != UID:
                continue
        except OSError:
            continue
        stat = read(f"/proc/{pid}/stat")
        if not stat:
            continue
        comm = stat[stat.index("(") + 1:stat.rindex(")")]
        ppid = int(stat[stat.rindex(")") + 2:].split()[1])
        cmd = (read(f"/proc/{pid}/cmdline") or "").replace("\0", " ").strip()
        try:
            exe = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            exe = None
        cg = (read(f"/proc/{pid}/cgroup") or "").strip().split("::", 1)[-1]
        out[pid] = {"pid": pid, "ppid": ppid, "comm": comm, "cmd": cmd, "exe": exe, "cgroup": cg}
    return out


def mem(pid: int) -> tuple[int, int] | None:
    txt = read(f"/proc/{pid}/smaps_rollup")
    if not txt:
        return None
    vals = dict((l.split(":")[0], int(l.split()[1])) for l in txt.splitlines()[1:] if l.split()[1:])
    return vals.get("Pss", 0), vals.get("Rss", 0)


def nfds(pid: int) -> int:
    """Open file descriptors: the overnight rehearsal's soak stalled when sync-file creation failed with EMFILE."""
    try:
        return len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        return 0


def sync_files(pid: int) -> int | None:
    """Count GPU fence descriptors, or None if the process's fd table is inaccessible."""
    try:
        entries = list(Path(f"/proc/{pid}/fd").iterdir())
    except OSError:
        return None
    count = 0
    for entry in entries:
        try:
            count += os.readlink(entry) == "anon_inode:sync_file"
        except FileNotFoundError:
            continue                       # fd closed since listdir
        except OSError:
            return None
    return count


def cef_kind(p: dict) -> str:
    """Linux zygote children can retain the zygote argv. Identify their Chromium threads."""
    match = re.search(r"(?:^| )--type=([^ ]+)", p["cmd"])
    kind = match[1] if match else ""
    if kind in ("renderer", "gpu-process", "utility"):
        return {"renderer": "renderer", "gpu-process": "gpu", "utility": "utility"}[kind]
    if kind == "zygote":
        names = {read(str(task / "comm")) or "" for task in Path(f"/proc/{p['pid']}/task").glob("*")}
        names = {name.strip() for name in names}
        if "CrRendererMain" in names or "Compositor" in names:
            return "renderer"
        if "CrGpuMain" in names or "VizCompositorTh" in names:
            return "gpu"
        if "CrUtilityMain" in names:
            return "utility"
        # Zygotes themselves have very few threads. Leave uncertain children explicit.
        return "zygote" if len(names) <= 2 else "unknown"
    return kind or "unknown"


def sysv_kib(pid: int) -> int:
    """PSS of attached SysV shared memory (X11 MIT-SHM): where the shell's per-window growth showed up overnight."""
    total, shm = 0, False
    try:
        with open(f"/proc/{pid}/smaps") as f:
            for line in f:
                if line[0] in "0123456789abcdef" and "-" in line.split(" ", 1)[0]:
                    shm = "/SYSV" in line
                elif shm and line.startswith("Pss:"):
                    total += int(line.split()[1])
    except OSError:
        return 0
    return total


def descendants(root: int, table: dict[int, dict]) -> set[int]:
    kids: dict[int, list[int]] = {}
    for p in table.values():
        kids.setdefault(p["ppid"], []).append(p["pid"])
    seen, stack = set(), [root]
    while stack:
        for c in kids.get(stack.pop(), []):
            if c not in seen:
                seen.add(c); stack.append(c)
    return seen


def gpu_used_mib() -> int | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
        return int(r.stdout.split()[0])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def unit_mem(cgroup: str) -> dict:
    base = "/sys/fs/cgroup" + cgroup
    vals = {}
    for k in ("memory.current", "memory.peak"):
        v = read(f"{base}/{k}")
        vals[k.split(".")[1] + "_kib"] = int(v) // 1024 if v and v.strip().isdigit() else None
    return vals


class Sampler:
    def __init__(self, a):
        self.a = a
        self.runtime = getattr(a, "runtime", "webkit")
        self.diagnostic = getattr(a, "vdesk_diagnostic", False)
        self.webkit_shells: dict[int, set[int]] = {}   # webkit pid -> shell pids it was seen under

    def sample(self) -> dict:
        t = time.time()
        table = procs()
        shells = [p for p in table.values()
                  if (p["comm"] == "clipper-shell" if self.runtime == "webkit" else
                      p["exe"] == self.a.shell_exe and "--type=" not in p["cmd"])
                  and (not self.a.shell_exe or p["exe"] == self.a.shell_exe)]
        if self.a.service_pid:
            services = [table[self.a.service_pid]] if self.a.service_pid in table else []
        else:
            services = [p for p in table.values() if "clipper_spike.service" in p["cmd"] and p["comm"].startswith("python")
                        and (not self.a.service_match or self.a.service_match in p["cmd"])]
        worker_pids = {} if self.diagnostic else {p["pid"]: m.group(1) for p in table.values() if (m := WORKER_UNIT.search(p["cgroup"]))}
        groups: dict[str, set[int]] = {"shell": {p["pid"] for p in shells}, "webviews": set(), "service": set(),
                                       "workers": set(worker_pids)}
        webkind: dict[int, str] = {}
        for s in shells:
            for d in descendants(s["pid"], table):
                if self.runtime == "cef" or table[d]["comm"] in WEBKIT_KIND:
                    groups["webviews"].add(d)
                    webkind[d] = cef_kind(table[d]) if self.runtime == "cef" else WEBKIT_KIND[table[d]["comm"]]
                    self.webkit_shells.setdefault(d, set()).add(s["pid"])
        for s in services:
            groups["service"] |= {s["pid"]} | {d for d in descendants(s["pid"], table) if d not in worker_pids}
        rec: dict = {"t": round(t, 3), "groups": {}}
        if self.diagnostic:
            rec["diagnostic"] = "vdesk software rendering, not a check 10 result"
        if self.runtime == "cef":
            rec["runtime"] = "cef"
        detailed = self.diagnostic or self.runtime == "cef"
        metrics = {}
        for g, pids in groups.items():
            for pid in sorted(pids):
                m = mem(pid)
                metrics[pid] = {"pss_kib": m[0] if m else None, "rss_kib": m[1] if m else None,
                                "fds": nfds(pid) if m or detailed else 0,
                                "sysv_shm_kib": sysv_kib(pid) if m or detailed else 0}
                if detailed:
                    metrics[pid]["sync_file_fds"] = sync_files(pid)
            alive = [pid for pid in sorted(pids) if metrics[pid]["pss_kib"] is not None]
            rec["groups"][g] = {"pss_kib": sum(metrics[p]["pss_kib"] for p in alive),
                                "rss_kib": sum(metrics[p]["rss_kib"] for p in alive),
                                "n": len(alive), "pids": alive,
                                "fds": sum(metrics[p]["fds"] for p in alive),
                                "sysv_shm_kib": sum(metrics[p]["sysv_shm_kib"] for p in alive)}
            if detailed:
                rec["groups"][g].update(
                    sync_file_fds=sum(metrics[p]["sync_file_fds"] or 0 for p in alive),
                    sync_file_unreadable=sum(metrics[p]["sync_file_fds"] is None for p in alive),
                    memory_unreadable_pids=sorted(pids - set(alive)))
        kinds: dict[str, dict] = {}
        kind_pids = sorted(groups["webviews"]) if detailed else rec["groups"]["webviews"]["pids"]
        for pid in kind_pids:
            if not detailed:
                # Preserve the original WebKit-only report fields and sampling cost.
                m = mem(pid) or (0, 0)
                k = kinds.setdefault(webkind[pid], {"pss_kib": 0, "n": 0})
                k["pss_kib"] += m[0]; k["n"] += 1
                continue
            m = metrics[pid]
            k = kinds.setdefault(webkind[pid], {"pss_kib": 0, "n": 0, "fds": 0, "sync_file_fds": 0,
                                                  "sysv_shm_kib": 0, "memory_unreadable": 0,
                                                  "sync_file_unreadable": 0, "pids": []})
            k["pids"].append(pid)
            k["memory_unreadable"] += m["pss_kib"] is None
            k["sync_file_unreadable"] += m["sync_file_fds"] is None
            k["n"] += m["pss_kib"] is not None
            for metric in ("pss_kib", "fds", "sync_file_fds", "sysv_shm_kib"):
                k[metric] += m[metric] or 0
        rec["groups"]["webviews"]["by_kind"] = kinds
        if self.runtime == "cef":
            rec["groups"]["shell"]["role"] = "browser"
        units = {}
        for pid, unit in worker_pids.items():
            units.setdefault(unit, unit_mem(table[pid]["cgroup"].split(unit)[0] + unit))
        rec["groups"]["workers"]["units"] = units
        live_shells = {p["pid"] for p in shells}
        rec["orphan_webviews"] = sorted(pid for pid, sh in self.webkit_shells.items()
                                        if pid in table and (self.runtime == "cef" or table[pid]["comm"] in WEBKIT_KIND) and not (sh & live_shells))
        self.webkit_shells = {pid: sh for pid, sh in self.webkit_shells.items() if pid in table}
        rec["gpu_used_mib"] = gpu_used_mib()
        rec["loadavg"] = [round(x, 2) for x in os.getloadavg()]   # other work on the machine, for reading the run
        rec["mem_available_kib"] = int(next(l.split()[1] for l in open("/proc/meminfo") if l.startswith("MemAvailable")))
        return rec


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--interval", type=float, default=60.0)
    ap.add_argument("--duration", type=float, default=0.0, help="seconds; 0 = until signalled")
    ap.add_argument("--shell-exe", help="only shells running this binary (absolute path)")
    ap.add_argument("--service-match", help="only services whose command line contains this text")
    ap.add_argument("--service-pid", type=int, help="exactly this service process (overrides --service-match)")
    ap.add_argument("--runtime", choices=("webkit", "cef"), default="webkit")
    ap.add_argument("--vdesk-diagnostic", action="store_true", help="label software-only samples; omit unrelated worker units")
    a = ap.parse_args()
    if a.runtime == "cef" and not a.shell_exe:
        ap.error("--runtime cef requires --shell-exe")
    stop = False

    def on_signal(*_):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    s = Sampler(a)
    start = time.monotonic()
    with open(a.out, "a") as f:
        while not stop:
            rec = s.sample()
            f.write(json.dumps(rec) + "\n"); f.flush()
            if a.duration and time.monotonic() - start >= a.duration:
                break
            nxt = start + a.interval * (int((time.monotonic() - start) / a.interval) + 1)
            while not stop and time.monotonic() < nxt:
                time.sleep(min(0.5, nxt - time.monotonic()))
    return 0


if __name__ == "__main__":
    sys.exit(main())

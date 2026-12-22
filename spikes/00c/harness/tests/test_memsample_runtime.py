"""Process-tree scope and CEF role grouping without real shell processes."""
import argparse
import pathlib
import sys
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import memsample as ms


def process(pid, ppid, comm, cmd, exe):
    return dict(pid=pid, ppid=ppid, comm=comm, cmd=cmd, exe=exe, cgroup="")


cef_exe = "/private/shell/clipper-cef-spike"
wk_exe = "/private/shell/clipper-shell"
table = {
    10: process(10, 1, "clipper-cef-spi", cef_exe, cef_exe),
    11: process(11, 10, "clipper-cef-spi", cef_exe + " --type=zygote", cef_exe),
    12: process(12, 11, "clipper-cef-spi", cef_exe + " --type=renderer", cef_exe),
    13: process(13, 10, "clipper-cef-spi", cef_exe + " --type=gpu-process", cef_exe),
    14: process(14, 10, "clipper-cef-spi", cef_exe + " --type=utility", cef_exe),
    20: process(20, 1, "clipper-cef-spi", "/elsewhere/clipper-cef-spike", "/elsewhere/clipper-cef-spike"),
    21: process(21, 20, "clipper-cef-spi", "/elsewhere/clipper-cef-spike --type=renderer", "/elsewhere/clipper-cef-spike"),
    30: process(30, 1, "clipper-shell", wk_exe, wk_exe),
    31: process(31, 30, "WebKitWebProces", "WebKitWebProcess", "/usr/WebKitWebProcess"),
    32: process(32, 30, "WebKitNetworkPr", "WebKitNetworkProcess", "/usr/WebKitNetworkProcess"),
    33: process(33, 30, "other-helper", "other-helper", "/usr/other-helper"),
    40: process(40, 1, "python", "clipper_spike.service", "/private/python"),
    50: dict(process(50, 1, "python", "worker", "/elsewhere/python"), cgroup="/user.slice/clipper-job-unrelated.service"),
}


def sample(runtime, exe, diagnostic):
    args = argparse.Namespace(runtime=runtime, shell_exe=exe, service_pid=40, service_match=None,
                              vdesk_diagnostic=diagnostic)
    with (patch.object(ms, "procs", return_value=table),
          patch.object(ms, "mem", return_value=(100, 200)),
          patch.object(ms.Path, "glob", return_value=[]),
          patch.object(ms, "unit_mem", return_value={}),
          patch.object(ms, "nfds", return_value=5),
          patch.object(ms, "sync_files", return_value=2) as sync,
          patch.object(ms, "sysv_kib", return_value=3),
          patch.object(ms, "gpu_used_mib", return_value=None)):
        result = ms.Sampler(args).sample()
        return result, sync.call_count


cef, _ = sample("cef", cef_exe, True)
groups = cef["groups"]
assert groups["shell"]["pids"] == [10]
assert groups["webviews"]["pids"] == [11, 12, 13, 14]
assert groups["webviews"]["pss_kib"] == 400
assert groups["webviews"]["sync_file_fds"] == 8
assert groups["webviews"]["sysv_shm_kib"] == 12
assert set(groups["webviews"]["by_kind"]) == {"zygote", "renderer", "gpu", "utility"}
assert groups["service"]["pids"] == [40]
assert groups["workers"]["pids"] == []
assert groups["shell"]["role"] == "browser"
print("ok  CEF exact executable, all descendants, per-role totals and service scope")

wk, sync_calls = sample("webkit", wk_exe, False)
groups = wk["groups"]
assert groups["shell"]["pids"] == [30]
assert groups["webviews"]["pids"] == [31, 32]
assert groups["webviews"]["by_kind"] == {"web": {"pss_kib": 100, "n": 1}, "network": {"pss_kib": 100, "n": 1}}
assert "sync_file_fds" not in groups["webviews"]
assert sync_calls == 0
assert groups["workers"]["pids"] == [50]
print("ok  default WebKit process selection, field shape and sampling cost")

wk, _ = sample("webkit", wk_exe, True)
assert wk["groups"]["webviews"]["sync_file_fds"] == 4
assert wk["groups"]["webviews"]["by_kind"]["web"]["fds"] == 5
assert wk["groups"]["webviews"]["by_kind"]["network"]["sysv_shm_kib"] == 3
print("ok  WebKit diagnostic uses the same detailed sampler as CEF")

# Linux can preserve --type=zygote in GPU/renderer descendants' command lines.
for role, thread in (("gpu", "VizCompositorTh"), ("renderer", "Compositor"), ("utility", "CrUtilityMain")):
    with (patch.object(ms.Path, "glob", return_value=[pathlib.Path("/proc/mock/thread")]),
          patch.object(ms, "read", return_value=thread + "\n")):
        assert ms.cef_kind(table[11]) == role
print("ok  zygote descendants classified by distinctive native thread names")

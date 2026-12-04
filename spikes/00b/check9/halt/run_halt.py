#!/usr/bin/env python3
"""Run check 9.9 and print one JSON document. Exit 1 on a failed required result."""

import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


def run(script: str, argument: str, timeout: int) -> dict:
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name(script)), argument],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if result.returncode:
            return {
                "status": "FAIL",
                "error": result.stderr.strip() or f"exit {result.returncode}",
            }
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return {"status": "FAIL", "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--native-rust-release",
        help="Also run the native HALTED probe using the proof 0B engine/target/release directory.",
    )
    args = parser.parse_args()
    probes = {
        "clipper_queue": ("test_halt.py", "clipper_queue", 30),
        "native_queue": ("test_halt.py", "native_queue", 30),
    }
    if args.native_rust_release:
        probes["native_rust_halted"] = (
            "probe_native_halted.py",
            args.native_rust_release,
            200,
        )
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(probes)) as pool:
        pending = {name: pool.submit(run, *probe) for name, probe in probes.items()}
        results = {name: result.result() for name, result in pending.items()}
    status = (
        "PASS"
        if all(result["status"] == "PASS" for result in results.values())
        else "FAIL"
    )
    print(json.dumps({"check": "9.9", "status": status, **results}, indent=2))
    return int(status == "FAIL")


if __name__ == "__main__":
    sys.exit(main())

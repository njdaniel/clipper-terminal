"""Build and run the optional Rust diagnostic against proof 0B's wheel build artifacts.

Usage: <CPython 3.13> -I probe_native_halted.py <engine/target/release>
Requires the 0B build's Cargo fingerprints, Rust 1.99.1, and the lld linker.
The packaged Python halt driver works without the Rust toolchain or build artifacts.
"""

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


CRATES = {
    "nautilus_common",
    "nautilus_core",
    "nautilus_execution",
    "nautilus_live",
    "nautilus_model",
    "nautilus_risk",
    "nautilus_sandbox",
    "nautilus_trading",
}


def wheel_libraries(release: Path) -> dict[str, Path]:
    fingerprints = release / ".fingerprint"
    (wheel,) = fingerprints.glob("nautilus-pyo3-*/lib-nautilus_pyo3.json")
    metadata = json.loads(wheel.read_text())
    assert set(json.loads(metadata["features"])) == {
        "adapter-databento",
        "adapter-sandbox",
        "arrow",
        "extension-module",
        "high-precision",
        "mimalloc",
        "tracing-bridge",
    }
    libraries = {}
    for _, name, _, value in metadata["deps"]:
        if name in CRATES:
            (fingerprint,) = (
                candidate
                for candidate in fingerprints.glob(
                    f"{name.replace('_', '-')}-*/lib-{name}"
                )
                if candidate.read_text() == struct.pack("<Q", value).hex()
            )
            suffix = fingerprint.parent.name.rsplit("-", 1)[1]
            libraries[name] = release / "deps" / f"lib{name}-{suffix}.rlib"
    assert libraries.keys() == CRATES
    return libraries


def run(release: Path) -> dict:
    libraries = wheel_libraries(release)
    python_lib = Path(sys.base_prefix) / "lib"
    with tempfile.TemporaryDirectory(prefix="clipper-native-halt-") as directory:
        binary = Path(directory) / "native_halted"
        command = [
            "rustc",
            "+1.99.1",
            "--edition=2024",
            "-C",
            "panic=abort",
            "-C",
            "link-arg=-fuse-ld=lld",
            "-C",
            f"link-arg=-Wl,-rpath,{python_lib}",
            "-L",
            f"dependency={release / 'deps'}",
            "-L",
            f"native={python_lib}",
            "-l",
            "python3.13",
        ]
        for name, library in libraries.items():
            command.extend(("--extern", f"{name}={library}"))
        for build_out in (release / "build").glob("*/out"):
            command.extend(("-L", f"native={build_out}"))
        command.extend(
            (str(Path(__file__).with_name("native_halted.rs")), "-o", str(binary))
        )
        subprocess.run(command, check=True, timeout=180)
        result = subprocess.run(
            [str(binary)],
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHOME": sys.base_prefix},
            timeout=10,
        )
    return {
        "status": "PASS",
        "rust_probe": json.loads(result.stdout),
        "fixture": {
            "source": "fixed synthetic L1 quote",
            "instrument": "HALT.SIM",
            "bid": "100.20",
            "ask": "100.24",
        },
        "libraries": {name: library.name for name, library in libraries.items()},
    }


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]).resolve())))

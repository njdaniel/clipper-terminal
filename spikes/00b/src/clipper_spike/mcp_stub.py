"""`clipper-mcp` placeholder for proof 0B check 5 (launcher resolution only; MCP itself comes in M2).

  clipper-mcp --runtime-info
"""

from __future__ import annotations

import sys

from .cli import out, runtime_info


def main() -> int:
    if "--runtime-info" in sys.argv:
        out(runtime_info())
        return 0
    print("clipper-mcp spike: only --runtime-info is implemented at M1", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

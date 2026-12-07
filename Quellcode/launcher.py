"""PyInstaller entrypoint for standalone Windows 11 desktop app (32-bit x86)."""

from __future__ import annotations

import sys

from ifm_bridge.desktop import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

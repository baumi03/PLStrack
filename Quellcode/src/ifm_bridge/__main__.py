"""CLI module entrypoint for ``python -m ifm_bridge``."""

from __future__ import annotations

from ifm_bridge.server import main

if __name__ == "__main__":
    raise SystemExit(main())

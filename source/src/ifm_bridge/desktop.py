"""Native Windows desktop window host (Edge WebView2 via pywebview) for ifm_bridge."""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import secrets
import sys
import threading
from pathlib import Path
from typing import Optional, Sequence
from urllib.parse import quote

from ifm_bridge import __version__, load_config
from ifm_bridge.controller import HardwareIOError
from ifm_bridge.server import (
    build_controller_from_config,
    create_server,
    default_config_path,
)
from ifm_bridge.server import main as server_main
from ifm_bridge.storage import configure_logging

_LOGGER = logging.getLogger("ifm_bridge.desktop")



def webview_storage_dir() -> Path:
    """Folder that keeps the window's localStorage (theme, layout, scale, volume)."""
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PLStrack" / "webview"


_MB_YESNO = 0x04
_MB_ICONWARNING = 0x30
_MB_ICONERROR = 0x10
_IDYES = 6


def _show_message_box(title: str, text: str, flags: int) -> int:
    """Display a native Win32 MessageBox (returns button ID or 0 on non-Windows)."""
    if sys.platform != "win32":
        return 0
    return int(ctypes.windll.user32.MessageBoxW(0, text, title, flags))


def parse_desktop_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments for the standalone desktop application."""
    parser = argparse.ArgumentParser(
        prog="ifm_bridge",
        description=(
            "Desktop application for interferometer, linear stage and profile laser scanner"
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=default_config_path(),
        help="Path to config.json (default: next to EXE)",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Start directly in in-memory simulation / mock mode",
    )
    parser.add_argument("--host", type=str, default=None, help="Override internal HTTP bind host")
    parser.add_argument("--port", type=int, default=None, help="Override internal HTTP bind port")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run without desktop window as pure HTTP bridge server",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Passed through in --headless mode",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Launch native Edge WebView2 desktop window backed by local ifm_bridge server."""
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    args = parse_desktop_args(raw_argv)

    if args.headless:
        passthrough = [a for a in raw_argv if a != "--headless"]
        return server_main(passthrough)

    try:
        config = load_config(args.config, mock_override=args.mock)
    except Exception as exc:
        _show_message_box(
            "Konfigurationsfehler – PLStrack",
            f"Die Konfigurationsdatei konnte nicht geladen werden:\n{args.config}\n\n{exc}",
            _MB_ICONERROR,
        )
        return 1

    configure_logging(Path(config["log_dir"]))
    controller = build_controller_from_config(config)

    try:
        controller.start()
    except HardwareIOError as exc:
        _LOGGER.warning("Hardware connect failed during desktop startup: %s", exc)
        answer = _show_message_box(
            "Hardware nicht verbunden – PLStrack",
            (
                "Die konfigurierte Labor-Hardware konnte nicht verbunden werden:\n\n"
                f"{exc}\n\n"
                "Möchten Sie PLStrack stattdessen im Mock-/Simulationsmodus starten?"
            ),
            _MB_YESNO | _MB_ICONWARNING,
        )
        if answer != _IDYES:
            return 1
        config = load_config(args.config, mock_override=True)
        controller = build_controller_from_config(config)
        controller.start()

    session_token = secrets.token_urlsafe(24)
    bind_host = args.host if args.host is not None else str(config.get("host", "127.0.0.1"))
    # Bind port 0 if default port is already busy? Keep configured port unless overridden.
    bind_port = args.port if args.port is not None else int(config.get("port", 8765))

    server = create_server(
        config=config,
        controller=controller,
        session_token=session_token,
        host=bind_host,
        port=bind_port,
        config_path=args.config.resolve(),
    )
    actual_host, actual_port = server.server_address[:2]
    ui_host = "127.0.0.1" if actual_host in ("0.0.0.0", "") else actual_host
    window_url = f"http://{ui_host}:{actual_port}/?desktop=1#token={quote(session_token, safe='')}"

    server_thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.25},
        name="ifm-desktop-http",
        daemon=True,
    )
    server_thread.start()

    try:
        import webview

        title = f"PLStrack {__version__} – PLS-Prüfstrecken-Automation"
        if server.mock_mode:
            title += " [Mock-Modus]"

        webview.create_window(
            title=title,
            url=window_url,
            width=1280,
            height=860,
            min_size=(960, 680),
            resizable=True,
        )
        # pywebview defaults to private mode, which drops the UI settings on every start.
        storage_dir = webview_storage_dir()
        storage_dir.mkdir(parents=True, exist_ok=True)
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage_dir))
    finally:
        server.shutdown()
        server.server_close()
        controller.stop()

    return 0

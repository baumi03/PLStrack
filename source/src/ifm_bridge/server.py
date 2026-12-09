"""Synchronous ThreadingHTTPServer, Bearer-token authentication, and CLI entrypoint."""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import math
import os
import secrets
import struct
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlparse

from ifm_bridge import load_config
from ifm_bridge.adapters import (
    E1735AInterferometerBackend,
    PhytronStageBackend,
    StaticEnvironmentBackend,
    WuTEnvironmentBackend,
)
from ifm_bridge.controller import (
    BridgeController,
    HardwareIOError,
    StateConflictError,
    ValidationError,
)
from ifm_bridge.hal import EnvironmentBackend, InterferometerBackend, MockBackend, StageBackend
from ifm_bridge.scanner import MockScannerBackend, ScanRunner
from ifm_bridge.storage import configure_logging, get_recent_log_lines

_LOGGER = logging.getLogger("ifm_bridge.server")

_STATIC_FILES: Dict[str, str] = {
    "/": "index.html",
    "/index.html": "index.html",
    "/styles.css": "styles.css",
    "/app.js": "app.js",
    "/plstrack.png": "plstrack.png",
    "/plstrack.ico": "plstrack.ico",
    "/favicon.ico": "plstrack.ico",
}

_CONTENT_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _sanitize_json_value(value: Any) -> Any:
    """Recursively replace non-finite floats (NaN/Inf) with None for RFC 8259 JSON."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_json_value(v) for v in value]
    if isinstance(value, tuple):
        return [_sanitize_json_value(v) for v in value]
    return value


class BridgeHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server holding controller and Bearer session token state."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple,
        controller: BridgeController,
        session_token: str,
        config: Dict[str, Any],
        web_dir: Path,
        mock_mode: bool,
        config_path: Optional[Path] = None,
    ) -> None:
        self.controller = controller
        self.session_token = session_token
        self.config = config
        self.web_dir = web_dir
        self.mock_mode = mock_mode
        self.config_path = config_path
        super().__init__(server_address, BridgeRequestHandler)


class BridgeRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler serving static web assets and token-protected JSON API."""

    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """Route HTTP access logs through stdlib logging instead of raw stderr."""
        _LOGGER.debug("%s - %s", self.address_string(), format % args)

    def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
        sanitized = _sanitize_json_value(payload)
        body = json.dumps(sanitized, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, error_code: str, message: str) -> None:
        self._send_json(status, {"error": error_code, "message": message})

    def _is_authorized(self) -> bool:
        srv: BridgeHTTPServer = self.server  # type: ignore[assignment]
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        provided = header[len("Bearer ") :].strip()
        return hmac.compare_digest(provided, srv.session_token)

    def _read_json_body(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValidationError("Invalid Content-Length header") from exc
        if length < 0 or length > 1024 * 1024:
            raise ValidationError("Request payload size out of allowed bounds")
        if length == 0:
            return {}
        raw_bytes = self.rfile.read(length)
        try:
            decoded = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"Invalid JSON body: {exc}") from exc
        if not isinstance(decoded, dict):
            raise ValidationError("JSON request body must be an object")
        return decoded

    def do_GET(self) -> None:
        srv: BridgeHTTPServer = self.server  # type: ignore[assignment]
        parsed = urlparse(self.path)
        path = parsed.path

        if path in _STATIC_FILES:
            filename = _STATIC_FILES[path]
            file_path = (srv.web_dir / filename).resolve()
            if not file_path.is_file():
                self._send_error_json(
                    HTTPStatus.NOT_FOUND, "not_found", f"Missing asset {filename}"
                )
                return
            data = file_path.read_bytes()
            ctype = _CONTENT_TYPES.get(file_path.suffix, "application/octet-stream")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "os_path": srv.config.get("os_path", "mock"),
                    "mock_mode": srv.mock_mode,
                    "interferometer_mode": srv.config.get("interferometer_mode", "mock"),
                    "stage_mode": srv.config.get("stage_mode", "mock"),
                    "serial_port": srv.config.get("serial_port", "COM1"),
                    "dll_bitness": struct.calcsize("P") * 8,
                },
            )
            return

        if path == "/api/status":
            if not self._is_authorized():
                self._send_error_json(
                    HTTPStatus.UNAUTHORIZED,
                    "unauthorized",
                    "Valid Authorization: Bearer <token> header required",
                )
                return
            self._send_json(HTTPStatus.OK, srv.controller.get_status())
            return

        if path == "/api/logs":
            if not self._is_authorized():
                self._send_error_json(
                    HTTPStatus.UNAUTHORIZED,
                    "unauthorized",
                    "Valid Authorization: Bearer <token> header required",
                )
                return
            self._send_json(HTTPStatus.OK, {"lines": get_recent_log_lines(100)})
            return

        if path == "/api/settings":
            if not self._is_authorized():
                self._send_error_json(
                    HTTPStatus.UNAUTHORIZED,
                    "unauthorized",
                    "Valid Authorization: Bearer <token> header required",
                )
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "ports": _list_serial_ports(),
                    "settings": _extract_editable_settings(srv.config),
                    "config_path": str(srv.config_path) if srv.config_path else None,
                },
            )
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route {path}")

    def _discard_body(self) -> None:
        """Read an unused body; closing with unread data makes Windows reset the connection."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return
        if 0 < length <= 1024 * 1024:
            self.rfile.read(length)

    def do_POST(self) -> None:
        srv: BridgeHTTPServer = self.server  # type: ignore[assignment]
        parsed = urlparse(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._discard_body()
            self._send_error_json(HTTPStatus.NOT_FOUND, "not_found", f"Unknown route {path}")
            return

        if not self._is_authorized():
            self._discard_body()
            self._send_error_json(
                HTTPStatus.UNAUTHORIZED,
                "unauthorized",
                "Valid Authorization: Bearer <token> header required",
            )
            return

        try:
            payload = self._read_json_body()
            if path == "/api/settings":
                result = _apply_settings(srv, payload)
            elif path == "/api/projects/open-folder":
                result = _open_active_project_folder(srv.controller)
            else:
                result = self._dispatch_post(path, payload, srv.controller)
        except ValidationError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "validation_error", str(exc))
            return
        except StateConflictError as exc:
            self._send_error_json(HTTPStatus.CONFLICT, "state_conflict", str(exc))
            return
        except HardwareIOError as exc:
            self._send_error_json(HTTPStatus.SERVICE_UNAVAILABLE, "hardware_error", str(exc))
            return
        except KeyError as exc:
            self._send_error_json(
                HTTPStatus.NOT_FOUND, "not_found", f"Unknown API endpoint: {exc.args[0]}"
            )
            return

        self._send_json(HTTPStatus.OK, result)

    @staticmethod
    def _dispatch_post(
        path: str,
        payload: Dict[str, Any],
        ctrl: BridgeController,
    ) -> Dict[str, Any]:
        if path == "/api/interferometer/zero":
            return ctrl.zero_interferometer()
        if path == "/api/stage/home":
            return ctrl.home_stage()
        if path == "/api/stage/move":
            if "target_mm" not in payload:
                raise ValidationError("Missing required field 'target_mm'")
            return ctrl.move_stage(
                target_mm=payload["target_mm"],
                speed_mm_s=payload.get("speed_mm_s"),
            )
        if path == "/api/stage/jog":
            if "delta_mm" not in payload:
                raise ValidationError("Missing required field 'delta_mm'")
            return ctrl.jog_stage(
                delta_mm=payload["delta_mm"],
                speed_mm_s=payload.get("speed_mm_s"),
            )
        if path == "/api/stage/clear-initiator":
            return ctrl.clear_initiator()
        if path == "/api/stage/freerun":
            return ctrl.freerun_stage(
                direction=str(payload.get("direction", "")),
                fast=bool(payload.get("fast", False)),
            )
        if path == "/api/homing-check/start":
            return ctrl.start_homing_check(
                cycles=payload.get("cycles", 10),
                start_mm=payload.get("start_mm", 200.0),
                speed_mm_s=payload.get("speed_mm_s"),
            )
        if path == "/api/homing-check/stop":
            return ctrl.stop_homing_check()
        if path == "/api/stage/stop":
            return ctrl.stop_stage()
        if path == "/api/manual/measure":
            return ctrl.record_manual_measurement(label=str(payload.get("label", "")))
        if path == "/api/manual/reset":
            return ctrl.reset_manual_measurements()
        if path == "/api/projects":
            return ctrl.create_project(
                name=str(payload.get("name", "")),
                description=str(payload.get("description", "")),
            )
        if path == "/api/projects/select":
            return ctrl.select_project(project_id=str(payload.get("project_id", "")))
        if path == "/api/environment":
            for field in ("temp_c", "pressure_hpa", "rh_pct"):
                if field not in payload:
                    raise ValidationError(f"Missing required field '{field}'")
            return ctrl.set_environment(
                temp_c=payload["temp_c"],
                pressure_hpa=payload["pressure_hpa"],
                rh_pct=payload["rh_pct"],
            )
        if path == "/api/estop":
            detail = payload.get("detail")
            if isinstance(detail, str) and detail.strip():
                return ctrl.emergency_stop(detail=detail.strip())
            return ctrl.emergency_stop()
        if path == "/api/fault/acknowledge":
            return ctrl.acknowledge_fault()
        if path == "/api/sequence/start":
            return ctrl.start_sequence(**_run_request(payload))
        if path == "/api/sequence/plan":
            return ctrl.plan_sequence(
                start_ts=payload.get("start_ts"),
                interval_min=payload.get("interval_min", 0),
                duration_min=payload.get("duration_min", 0),
                request=_run_request(payload),
            )
        if path == "/api/sequence/plan/cancel":
            return ctrl.cancel_plan()
        if path == "/api/scanner/head":
            return ctrl.control_scanner_head(
                action=str(payload.get("action", "")),
                angle_deg=payload.get("angle_deg"),
            )
        if path == "/api/scanner/head/stop":
            return ctrl.stop_scanner_head()
        if path == "/api/sequence/resume":
            return ctrl.resume_sequence(cables_confirmed=payload.get("cables_confirmed") is True)
        if path == "/api/scanner/connect":
            return ctrl.connect_scanner()
        if path == "/api/scanner/disconnect":
            return ctrl.disconnect_scanner()
        if path == "/api/sequence/confirm-scan":
            return ctrl.confirm_scan(scan_id=payload.get("scan_id", ""))
        if path == "/api/sequence/retry-step":
            return ctrl.retry_step()
        if path == "/api/sequence/abort":
            return ctrl.abort_sequence()
        if path == "/api/sequence/reset":
            return ctrl.reset_sequence()
        raise KeyError(path)


def _run_request(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Arguments of ``start_sequence`` from a request body."""
    return {
        "target_color": payload.get("target_color", ""),
        "operator": payload.get("operator", ""),
        "checklist_confirmed": payload.get("checklist_confirmed") is True,
        "target_id": payload.get("target_id"),
        "calibration_ref_id": payload.get("calibration_ref_id"),
        "steps_mm": payload.get("steps_mm"),
        "auto_scan": payload.get("auto_scan") is True,
        "scan_settings": payload.get("scan_settings"),
        "scan_repetitions": payload.get("scan_repetitions", 1),
        "cables_confirmed": payload.get("cables_confirmed") is True,
    }


def is_frozen_executable() -> bool:
    """Return True when running inside a PyInstaller frozen executable."""
    return bool(getattr(sys, "frozen", False))


def default_web_dir() -> Path:
    """Return path to bundled UI assets directory (source or PyInstaller)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen_executable() and meipass:
        bundled = (Path(meipass) / "ui").resolve()
        if bundled.is_dir():
            return bundled
    return (Path(__file__).resolve().parent / "ui").resolve()


def default_config_path() -> Path:
    """Return default config.json path (next to executable when frozen, else CWD)."""
    if is_frozen_executable():
        return Path(sys.executable).resolve().parent / "config.json"
    return Path("config.json")


def _list_serial_ports() -> List[Dict[str, str]]:
    """Enumerate available COM ports via pyserial (returns empty list if unavailable)."""
    try:
        from serial.tools import list_ports

        return [
            {
                "device": str(p.device),
                "description": str(p.description or p.device),
                "hwid": str(p.hwid or ""),
            }
            for p in list_ports.comports()
        ]
    except Exception:
        return []


_EDITABLE_SETTING_KEYS = (
    "interferometer_mode",
    "stage_mode",
    "env_mode",
    "scanner_mode",
    "pls_pillar",
    "serial_port",
    "baudrate",
    "e1735a_laser_sense",
    "e1735a_beam_strength_scale",
    "phytron_step_sign",
    "sign_relative_to_tls",
    "soft_limits_mm",
    "wut_host",
    "wut_port",
)


def _extract_editable_settings(config: Dict[str, Any]) -> Dict[str, Any]:
    return {k: config.get(k) for k in _EDITABLE_SETTING_KEYS}


def _open_active_project_folder(ctrl: BridgeController) -> Dict[str, Any]:
    status = ctrl.get_status()
    folder = Path(str(status.get("active_project_path", ""))).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32" and hasattr(os, "startfile"):
        os.startfile(str(folder))  # type: ignore[attr-defined]
    return {"opened": True, "path": str(folder)}


def _apply_settings(srv: BridgeHTTPServer, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate, persist to config.json (if present), and reconnect BridgeController."""
    status = srv.controller.get_status()
    if status.get("sequence_state") != "IDLE":
        raise StateConflictError("Einstellungen können nur im Zustand IDLE geändert werden.")
    if status.get("plan") is not None:
        raise StateConflictError("Zuerst den laufenden Zeitplan beenden.")

    new_cfg: Dict[str, Any] = dict(srv.config)
    for key in _EDITABLE_SETTING_KEYS:
        if key in payload:
            new_cfg[key] = payload[key]

    if new_cfg.get("interferometer_mode") not in ("mock", "e1735a"):
        raise ValidationError("interferometer_mode must be 'mock' or 'e1735a'")
    if new_cfg.get("stage_mode") not in ("mock", "phytron"):
        raise ValidationError("stage_mode must be 'mock' or 'phytron'")
    if new_cfg.get("env_mode") not in ("mock", "static", "wut"):
        raise ValidationError("env_mode must be 'mock', 'static', or 'wut'")
    new_cfg["scanner_mode"] = new_cfg.get("scanner_mode") or "manual"
    if new_cfg["scanner_mode"] not in ("manual", "mock"):
        raise ValidationError("scanner_mode must be 'manual' or 'mock'")
    new_cfg["pls_pillar"] = BridgeController.validate_pillar(new_cfg.get("pls_pillar", 1))
    limits = new_cfg.get("soft_limits_mm")
    if not isinstance(limits, list) or len(limits) != 2 or float(limits[0]) >= float(limits[1]):
        raise ValidationError("Soft-Limits: Min muss kleiner als Max sein")
    new_cfg["soft_limits_mm"] = [float(limits[0]), float(limits[1])]
    new_cfg["baudrate"] = int(new_cfg.get("baudrate", 28800))
    new_cfg["e1735a_laser_sense"] = int(new_cfg.get("e1735a_laser_sense", -1))
    new_cfg["e1735a_beam_strength_scale"] = float(new_cfg.get("e1735a_beam_strength_scale", 1.0))
    new_cfg["phytron_step_sign"] = int(new_cfg.get("phytron_step_sign", -1))
    new_cfg["sign_relative_to_tls"] = int(new_cfg.get("sign_relative_to_tls", 1))
    new_cfg["wut_port"] = int(new_cfg.get("wut_port", 80))

    changed_keys = [key for key in _EDITABLE_SETTING_KEYS if key in payload]
    if set(changed_keys) <= {"scanner_mode", "pls_pillar"}:
        # Only the PLS changes: stage reference and interferometer zero stay valid.
        if new_cfg["pls_pillar"] != status["pls_pillar"]:
            srv.controller.set_pls_pillar(new_cfg["pls_pillar"])
        if new_cfg["scanner_mode"] != status["scanner"]["mode"]:
            srv.controller.replace_scanner(_build_scanner(new_cfg))
    else:
        old_ctrl = srv.controller
        active_project = str(status.get("active_project_id", "Standard"))
        new_ctrl = build_controller_from_config(new_cfg)
        old_ctrl.stop()
        try:
            new_ctrl.start()
            if active_project != "Standard":
                try:
                    new_ctrl.select_project(active_project)
                except Exception:
                    pass
        except Exception as exc:
            # Roll back to previous working controller if new hardware cannot connect
            try:
                old_ctrl.start()
            except Exception:
                pass
            raise HardwareIOError(f"Neuverbindung fehlgeschlagen: {exc}") from exc
        srv.controller = new_ctrl
    srv.config = new_cfg
    srv.mock_mode = (
        new_cfg.get("interferometer_mode") == "mock" and new_cfg.get("stage_mode") == "mock"
    )

    if srv.config_path is not None:
        try:
            disk_cfg = json.loads(srv.config_path.read_text(encoding="utf-8-sig"))
            # Only what was edited: --mock overrides of other devices must not reach the file.
            for key in changed_keys:
                disk_cfg[key] = new_cfg[key]
            srv.config_path.write_text(
                json.dumps(disk_cfg, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as exc:
            _LOGGER.warning("Could not persist settings to %s: %s", srv.config_path, exc)

    _LOGGER.info(
        "Applied settings (ifm=%s, stage=%s, env=%s, pls=%s, port=%s)",
        new_cfg.get("interferometer_mode"),
        new_cfg.get("stage_mode"),
        new_cfg.get("env_mode"),
        new_cfg.get("scanner_mode"),
        new_cfg.get("serial_port"),
    )
    return srv.controller.get_status()


def create_server(
    config: Dict[str, Any],
    controller: BridgeController,
    session_token: Optional[str] = None,
    host: Optional[str] = None,
    port: Optional[int] = None,
    web_dir: Optional[Path] = None,
    config_path: Optional[Path] = None,
) -> BridgeHTTPServer:
    """Construct a configured BridgeHTTPServer instance."""
    resolved_token = session_token or secrets.token_urlsafe(24)
    bind_host = host if host is not None else str(config.get("host", "127.0.0.1"))
    bind_port = port if port is not None else int(config.get("port", 8765))
    resolved_web_dir = web_dir if web_dir is not None else default_web_dir()
    mock_mode = (
        config.get("interferometer_mode") == "mock" and config.get("stage_mode") == "mock"
    )
    return BridgeHTTPServer(
        server_address=(bind_host, bind_port),
        controller=controller,
        session_token=resolved_token,
        config=config,
        web_dir=resolved_web_dir,
        mock_mode=mock_mode,
        config_path=config_path,
    )


def _build_scanner(config: Dict[str, Any]) -> Optional[ScanRunner]:
    """Return the PLS runner for the configured mode; None means manual operation."""
    scanner_mode = str(config.get("scanner_mode", "manual")).lower()
    if scanner_mode == "mock":
        # The simulator is always reachable, so it starts connected like the other mock devices.
        runner = ScanRunner(MockScannerBackend(), mode="mock")
        runner.connect()
        return runner
    if scanner_mode != "manual":
        raise ValueError(f"Unsupported scanner_mode: {scanner_mode!r}")
    return None


def build_controller_from_config(config: Dict[str, Any]) -> BridgeController:
    """Instantiate HAL backends for the configured mode and wrap them in BridgeController."""
    ifm_mode = str(config.get("interferometer_mode", "mock")).lower()
    stage_mode = str(config.get("stage_mode", "mock")).lower()
    env_mode = str(config.get("env_mode", "mock" if ifm_mode == "mock" else "static")).lower()

    shared_mock: Optional[MockBackend] = None

    def _get_mock() -> MockBackend:
        nonlocal shared_mock
        if shared_mock is None:
            shared_mock = MockBackend(
                sign_relative_to_tls=int(config.get("sign_relative_to_tls", 1)),
                dll_returns_compensated_air=bool(
                    config.get("dll_returns_compensated_air", True)
                ),
            )
        return shared_mock

    ifm: InterferometerBackend
    if ifm_mode == "mock":
        ifm = _get_mock()
    elif ifm_mode == "e1735a":
        ifm = E1735AInterferometerBackend(
            dll_path=str(config.get("e1735a_dll_path", "")),
            device_index=int(config.get("e1735a_device_index", 0)),
            wavelength_nm=float(config.get("e1735a_wavelength_nm", 632.991374)),
            deadpath_mm=float(config.get("e1735a_deadpath_mm", 50.0)),
            laser_sense=int(config.get("e1735a_laser_sense", -1)),
            dll_returns_compensated_air=bool(config.get("dll_returns_compensated_air", True)),
            min_beam_strength_pct=float(config.get("min_beam_strength_pct", 50.0)),
            beam_strength_scale=float(config.get("e1735a_beam_strength_scale", 1.0)),
        )
    else:
        raise ValueError(f"Unsupported interferometer_mode: {ifm_mode!r}")

    stage: StageBackend
    if stage_mode == "mock":
        stage = _get_mock()
    elif stage_mode == "phytron":
        stage = PhytronStageBackend(
            port=str(config.get("serial_port", "COM1")),
            baudrate=int(config.get("baudrate", 28800)),
            serial_timeout_ms=float(config.get("serial_timeout_ms", 50.0)),
            mm_per_step=float(config.get("phytron_mm_per_step", 0.00549863)),
            step_sign=int(config.get("phytron_step_sign", -1)),
            home_direction=str(config.get("phytron_home_direction", "-")),
            min_freq_hz=int(config.get("phytron_min_freq_hz", 100)),
            max_freq_hz=int(config.get("phytron_max_freq_hz", 2500)),
            home_freq_hz=int(config.get("phytron_home_freq_hz", 200)),
            steps_per_freq_unit=int(config.get("phytron_steps_per_freq_unit", 8)),
        )
    else:
        raise ValueError(f"Unsupported stage_mode: {stage_mode!r}")

    env: EnvironmentBackend
    if env_mode == "mock":
        env = _get_mock()
    elif env_mode == "wut":
        env = WuTEnvironmentBackend(
            host=str(config.get("wut_host", "169.254.10.11")),
            port=int(config.get("wut_port", 80)),
            timeout_s=float(config.get("wut_timeout_s", 1.0)),
            poll_interval_s=float(config.get("wut_poll_interval_s", 5.0)),
            fallback_pressure_hpa=float(config.get("env_pressure_hpa", 1013.25)),
            fallback_rh_pct=float(config.get("env_rh_pct", 50.0)),
        )
    elif env_mode == "static":
        env = StaticEnvironmentBackend(
            temp_c=float(config.get("env_temp_c", 20.0)),
            pressure_hpa=float(config.get("env_pressure_hpa", 1013.25)),
            rh_pct=float(config.get("env_rh_pct", 50.0)),
        )
    else:
        raise ValueError(f"Unsupported env_mode: {env_mode!r}")

    return BridgeController(
        config=config, ifm=ifm, env=env, stage=stage, scanner=_build_scanner(config)
    )


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments for the bridge server."""
    parser = argparse.ArgumentParser(
        prog="ifm_bridge",
        description="Unified HP 5519A interferometer and DeMag LKS V2 stage HTTP bridge",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=default_config_path(),
        help="Path to config.json (default: next to EXE when frozen, else ./config.json)",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Override interferometer_mode and stage_mode to in-memory mock",
    )
    parser.add_argument("--host", type=str, default=None, help="Override HTTP bind host")
    parser.add_argument("--port", type=int, default=None, help="Override HTTP bind port")
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the Web-UI in the default browser",
    )
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint initializing logging, controller, and synchronous HTTP server."""
    args = parse_args(argv)
    config = load_config(args.config, mock_override=args.mock)
    log_path = configure_logging(Path(config["log_dir"]))

    controller = build_controller_from_config(config)
    session_token = secrets.token_urlsafe(24)

    controller.start()
    server = create_server(
        config=config,
        controller=controller,
        session_token=session_token,
        host=args.host,
        port=args.port,
    )

    bound_host, bound_port = server.server_address[:2]
    print(f"ifm_bridge listening on http://{bound_host}:{bound_port}/ (mock={server.mock_mode})")
    print(f"Architecture: {struct.calcsize('P') * 8}-bit")
    print(f"Log file: {log_path}")
    print(f"Session-Token: {session_token}", flush=True)

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nShutting down ifm_bridge...")
    finally:
        server.server_close()
        controller.stop()
    return 0

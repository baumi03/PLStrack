"""Unit and HTTP E2E tests for ciddor, storage, controller safety latches, and REST API."""

from __future__ import annotations

import csv
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import pytest

from ifm_bridge import __version__
from ifm_bridge.ciddor import apply_air_compensation, compute_refractive_index
from ifm_bridge.controller import BridgeController, StateConflictError
from ifm_bridge.hal import (
    FaultState,
    HardwareError,
    InterferometerSample,
    MockBackend,
    SequenceState,
)
from ifm_bridge.server import BridgeHTTPServer, create_server
from ifm_bridge.storage import CSV_COLUMNS, RunStorage, configure_logging


def _make_test_config(tmp_path: Path, **overrides: Any) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {
        "os_path": "mock",
        "host": "127.0.0.1",
        "port": 0,
        "data_dir": str(tmp_path / "data"),
        "log_dir": str(tmp_path / "logs"),
        "interferometer_mode": "mock",
        "stage_mode": "mock",
        "e1735a_dll_path": "",
        "dll_returns_compensated_air": True,
        "serial_port": "COM1",
        "baudrate": 9600,
        "serial_timeout_ms": 50,
        "min_beam_strength_pct": 50.0,
        "ifm_poll_hz": 200.0,
        "stage_poll_hz": 200.0,
        "soft_limits_mm": [0.0, 7800.0],
        "target_tolerance_mm": 0.25,
        "default_speed_mm_s": 100.0,
        "jog_step_mm": 10.0,
        "p9_to_stage_zero_mm": 4500.0,
        "min_tls_distance_mm": 1500.0,
        "default_steps_mm": [0.0, 500.0, 1000.0],
        "settle_window_size": 5,
        "settle_sigma_mm": 0.005,
        "settle_timeout_s": 5.0,
        "move_timeout_s": 5.0,
        "max_drift_mm": 0.02,
        "sign_relative_to_tls": 1,
        "abbe_offset_mm": {"hy": 0.0, "hz": 0.0},
    }
    cfg.update(overrides)
    return cfg


def _wait_until(
    predicate: Callable[[], bool],
    timeout_s: float = 3.0,
    interval_s: float = 0.01,
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval_s)
    raise AssertionError("Condition not met within timeout")


def _http_json(
    base_url: str,
    method: str,
    path: str,
    token: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Dict[str, Any]]:
    headers: Dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    data: Optional[bytes] = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url=f"{base_url}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8")
        return err.code, json.loads(raw)


def _start_live_server(
    tmp_path: Path,
    session_token: str = "test-secret-token",
    **config_overrides: Any,
) -> Tuple[BridgeHTTPServer, threading.Thread, str, BridgeController, MockBackend]:
    cfg = _make_test_config(tmp_path, **config_overrides)
    configure_logging(Path(cfg["log_dir"]))
    mock = MockBackend(
        sign_relative_to_tls=int(cfg["sign_relative_to_tls"]),
        dll_returns_compensated_air=bool(cfg["dll_returns_compensated_air"]),
    )
    controller = BridgeController(cfg, ifm=mock, env=mock, stage=mock)
    controller.start()
    server = create_server(cfg, controller, session_token=session_token, host="127.0.0.1", port=0)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        daemon=True,
    )
    thread.start()
    host, port = server.server_address[:2]
    base_url = f"http://{host}:{port}"
    return server, thread, base_url, controller, mock


def _stop_live_server(
    server: BridgeHTTPServer,
    thread: threading.Thread,
    controller: BridgeController,
) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=2.0)
    controller.stop()


def test_ciddor_refractive_index_and_compensation_accuracy() -> None:
    # Standard lab air: 20 C, 1013.25 hPa, 50% RH, 450 ppm CO2 at HeNe 632.991354 nm
    # Ciddor (1996) / NIST value: ~1.000271373
    n_moist = compute_refractive_index(20.0, 1013.25, 50.0, co2_ppm=450.0)
    assert abs(n_moist - 1.000271373) < 1e-8

    # Dry standard air at 20 C, 1013.25 hPa, 0% RH, 450 ppm CO2
    n_dry = compute_refractive_index(20.0, 1013.25, 0.0, co2_ppm=450.0)
    assert abs(n_dry - 1.000271800) < 1e-8

    # Over 8 m (8000 mm), ~271.4 ppm shifts distance by ~2.17 mm
    compensated = apply_air_compensation(8000.0, n_moist)
    diff_mm = 8000.0 - compensated
    assert 2.16 < diff_mm < 2.18


def test_ciddor_compensation_applied_only_when_dll_uncompensated(tmp_path: Path) -> None:
    cfg = _make_test_config(tmp_path, dll_returns_compensated_air=False)
    mock = MockBackend(dll_returns_compensated_air=False)
    ctrl = BridgeController(cfg, ifm=mock, env=mock, stage=mock)
    ctrl.start()
    try:
        ctrl.home_stage()
        ctrl.zero_interferometer()
        ctrl.move_stage(8000.0 if False else 7500.0)
        _wait_until(
            lambda: ctrl.get_status()["ifm"] is not None
            and abs(ctrl.get_status()["ifm"]["distance_mm"] - 7500.0) < 1e-5
        )
        status = ctrl.get_status()
        assert status["ifm"]["is_air_compensated"] is True
        assert status["env"]["n_air"] is not None
    finally:
        ctrl.stop()


def test_beam_loss_semantics_idle_vs_active_sequence(tmp_path: Path) -> None:
    server, thread, url, ctrl, mock = _start_live_server(tmp_path)
    token = server.session_token
    try:
        # In IDLE: beam loss does NOT latch FAULT_LATCHED; manual home/jog/move still work
        mock.inject_beam_loss(True)
        _wait_until(lambda: ctrl.get_status()["ifm"]["is_beam_valid"] is False)
        assert ctrl.get_status()["sequence_state"] == SequenceState.IDLE.value

        code, _ = _http_json(url, "POST", "/api/stage/home", token, {})
        assert code == 200
        code, body = _http_json(url, "POST", "/api/stage/jog", token, {"delta_mm": 25.0})
        assert code == 200
        assert body["stage"]["position_mm"] == pytest.approx(25.0)

        # In IDLE, zeroing WITH lost beam MUST latch FAULT_LATCHED(BEAM_LOST) and return 409
        code, body = _http_json(url, "POST", "/api/interferometer/zero", token, {})
        assert code == 409
        status = ctrl.get_status()
        assert status["sequence_state"] == SequenceState.FAULT_LATCHED.value
        assert status["fault_state"] == FaultState.BEAM_LOST.value

        # Recover beam and acknowledge
        mock.inject_beam_loss(False)
        code, _ = _http_json(url, "POST", "/api/fault/acknowledge", token, {})
        assert code == 200

        # Active sequence: reach READY_FOR_TLS then drop beam -> BEAM_LOST & ABORTED row
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "white",
                "operator": "Pascal",
                "steps_mm": [0.0, 500.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 200
        _wait_until(
            lambda: ctrl.get_status()["sequence_state"] == SequenceState.READY_FOR_TLS.value
        )
        run_id = ctrl.get_status()["active_run_id"]
        assert run_id is not None

        mock.inject_beam_loss(True)
        _wait_until(
            lambda: ctrl.get_status()["sequence_state"] == SequenceState.FAULT_LATCHED.value
        )
        status = ctrl.get_status()
        assert status["fault_state"] == FaultState.BEAM_LOST.value
        assert mock.estop_count >= 1

        csv_path = Path(tmp_path) / "data" / "raw" / "runs" / run_id / "sequence.csv"
        rows = list(csv.DictReader(csv_path.open("r", encoding="utf-8")))
        assert len(rows) == 1
        assert rows[0]["step_status"] == "ABORTED"
        assert rows[0]["ifm_post_mm"] == ""
        assert rows[0]["temp_post_c"] == ""
    finally:
        _stop_live_server(server, thread, ctrl)


def test_estop_under_100ms_while_ifm_call_blocked(tmp_path: Path) -> None:
    server, thread, url, ctrl, mock = _start_live_server(tmp_path, ifm_poll_hz=20.0)
    token = server.session_token
    try:
        # Block IFM poll thread in _ifm_lock for 0.5 s
        mock.inject_ifm_delay(0.5)
        time.sleep(0.08)

        t0 = time.monotonic()
        code, body = _http_json(url, "POST", "/api/estop", token, {"detail": "Mid-rail test"})
        elapsed_s = time.monotonic() - t0

        assert code == 200
        assert body["sequence_state"] == SequenceState.FAULT_LATCHED.value
        assert body["fault_state"] == FaultState.ESTOP_TRIGGERED.value
        assert mock.estop_count >= 1
        assert elapsed_s < 0.10, f"ESTOP took {elapsed_s*1000:.1f} ms (>= 100 ms limit)"
    finally:
        mock.inject_ifm_delay(0.0)
        _stop_live_server(server, thread, ctrl)


def test_fault_latches_limit_comm_and_watchdogs(tmp_path: Path) -> None:
    server, thread, url, ctrl, mock = _start_live_server(
        tmp_path, move_timeout_s=0.12, settle_timeout_s=0.12
    )
    token = server.session_token
    try:
        # 1. LIMIT_HIT
        mock.inject_limit_hit(True)
        _wait_until(lambda: ctrl.get_status()["fault_state"] == FaultState.LIMIT_HIT.value)
        mock.inject_limit_hit(False)
        code, _ = _http_json(url, "POST", "/api/fault/acknowledge", token, {})
        assert code == 200

        # 2. COMM_ERROR
        mock.inject_comm_error(True)
        _wait_until(lambda: ctrl.get_status()["fault_state"] == FaultState.COMM_ERROR.value)
        mock.inject_comm_error(False)
        code, _ = _http_json(url, "POST", "/api/fault/acknowledge", token, {})
        assert code == 200

        # A start is refused until the interferometer is read successfully again
        _wait_until(lambda: ctrl.get_status()["ifm_connected"])

        # 3. move_timeout_s -> WATCHDOG_TIMEOUT
        mock.inject_stall_moving(True)
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "grey",
                "operator": "Pascal",
                "steps_mm": [0.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 200
        _wait_until(lambda: ctrl.get_status()["fault_state"] == FaultState.WATCHDOG_TIMEOUT.value)
        mock.inject_stall_moving(False)
        code, _ = _http_json(url, "POST", "/api/fault/acknowledge", token, {})
        assert code == 200

        # 4. settle_timeout_s -> WATCHDOG_TIMEOUT
        mock.inject_settle_noise(0.05)  # sigma >> 0.005 mm
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "green",
                "operator": "Pascal",
                "steps_mm": [0.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 200
        _wait_until(lambda: ctrl.get_status()["fault_state"] == FaultState.WATCHDOG_TIMEOUT.value)
        mock.inject_settle_noise(0.0)
        code, _ = _http_json(url, "POST", "/api/fault/acknowledge", token, {})
        assert code == 200
        assert ctrl.get_status()["sequence_state"] == SequenceState.IDLE.value
    finally:
        _stop_live_server(server, thread, ctrl)


def test_validation_rejections_and_auth_enforcement(tmp_path: Path) -> None:
    server, thread, url, ctrl, _mock = _start_live_server(
        tmp_path,
        pls_pillar=9,
        p9_to_stage_zero_mm=5000.0,
        min_tls_distance_mm=1500.0,
    )
    token = server.session_token
    try:
        # Unauthenticated /api/health & static web work and NEVER leak token
        code, health = _http_json(url, "GET", "/api/health")
        assert code == 200
        assert health["status"] == "ok"
        assert health["mock_mode"] is True
        assert token not in json.dumps(health)

        with urllib.request.urlopen(f"{url}/", timeout=2.0) as resp:
            assert resp.status == 200
            assert "PLStrack" in resp.read().decode("utf-8")

        # Protected endpoints reject missing/invalid token with 401
        code, _ = _http_json(url, "GET", "/api/status")
        assert code == 401
        code, _ = _http_json(url, "POST", "/api/estop", token="wrong-token", payload={})
        assert code == 401

        # Soft limits exceeded -> 400
        code, _ = _http_json(url, "POST", "/api/stage/move", token, {"target_mm": 7900.0})
        assert code == 400
        code, _ = _http_json(url, "POST", "/api/stage/jog", token, {"delta_mm": -10.0})
        assert code == 400

        # Sequence validation -> 400 (checklist false, soft limit, min_tls_distance_mm)
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "white",
                "operator": "Pascal",
                "steps_mm": [500.0],
                "checklist_confirmed": False,
            },
        )
        assert code == 400

        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "white",
                "operator": "Pascal",
                "steps_mm": [7850.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 400

        # step_mm=4000 -> 5000 - 4000 = 1000 < 1500 (min_tls_distance_mm) -> 400
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "white",
                "operator": "Pascal",
                "steps_mm": [100.0, 4000.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 400
    finally:
        _stop_live_server(server, thread, ctrl)


def test_drift_invalid_and_retry_step_preserves_step_idx(tmp_path: Path) -> None:
    server, thread, url, ctrl, mock = _start_live_server(tmp_path)
    token = server.session_token
    try:
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "black",
                "target_id": "board_black_01",
                "operator": "Pascal",
                "steps_mm": [0.0, 500.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 200
        _wait_until(
            lambda: ctrl.get_status()["sequence_state"] == SequenceState.READY_FOR_TLS.value
        )
        run_id = ctrl.get_status()["active_run_id"]

        # Inject drift > 0.02 mm -> INVALID
        mock.inject_drift(0.05)
        code, _ = _http_json(
            url, "POST", "/api/sequence/confirm-scan", token, {"scan_id": "S001_bad"}
        )
        assert code == 200

        _wait_until(lambda: ctrl.get_status()["awaiting_retry"] is True)
        status = ctrl.get_status()
        assert status["sequence_state"] == SequenceState.POST_SCAN_VERIFY.value
        assert status["current_step_idx"] == 0

        # Clear drift and retry same step
        mock.inject_drift(0.0)
        code, body = _http_json(url, "POST", "/api/sequence/retry-step", token, {})
        assert code == 200
        assert body["sequence_state"] == SequenceState.SETTLING.value

        _wait_until(
            lambda: ctrl.get_status()["sequence_state"] == SequenceState.READY_FOR_TLS.value
        )
        code, _ = _http_json(
            url, "POST", "/api/sequence/confirm-scan", token, {"scan_id": "S001_ok"}
        )
        assert code == 200

        # Step 0 should now pass and move on to step 1
        _wait_until(
            lambda: ctrl.get_status()["current_step_idx"] == 1
            and ctrl.get_status()["sequence_state"] == SequenceState.READY_FOR_TLS.value
        )

        csv_path = Path(tmp_path) / "data" / "raw" / "runs" / run_id / "sequence.csv"
        rows = list(csv.DictReader(csv_path.open("r", encoding="utf-8")))
        assert len(rows) == 2
        assert rows[0]["step_idx"] == "0"
        assert rows[0]["step_status"] == "INVALID"
        assert rows[1]["step_idx"] == "0"
        assert rows[1]["step_status"] == "OK"
    finally:
        _stop_live_server(server, thread, ctrl)


def test_full_three_point_e2e_run_reset_storage_and_abort(tmp_path: Path) -> None:
    server, thread, url, ctrl, _mock = _start_live_server(tmp_path)
    token = server.session_token
    try:
        # Reset in IDLE must fail with 409
        code, _ = _http_json(url, "POST", "/api/sequence/reset", token, {})
        assert code == 409

        # Run 3-point E2E sequence
        steps = [0.0, 500.0, 1000.0]
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "white",
                "operator": "Pascal",
                "calibration_ref_id": "calib_2026_12",
                "steps_mm": steps,
                "checklist_confirmed": True,
            },
        )
        assert code == 200
        run_id = ctrl.get_status()["active_run_id"]
        assert run_id is not None and run_id.endswith("_white")

        for idx, _pos in enumerate(steps):
            _wait_until(
                lambda i=idx: ctrl.get_status()["current_step_idx"] == i
                and ctrl.get_status()["sequence_state"] == SequenceState.READY_FOR_TLS.value
            )
            code, _ = _http_json(
                url, "POST", "/api/sequence/confirm-scan", token, {"scan_id": f"SCAN_{idx}"}
            )
            assert code == 200

        _wait_until(lambda: ctrl.get_status()["sequence_state"] == SequenceState.COMPLETED.value)

        # Reset COMPLETED -> IDLE
        code, body = _http_json(url, "POST", "/api/sequence/reset", token, {})
        assert code == 200
        assert body["sequence_state"] == SequenceState.IDLE.value

        # Verify metadata.json & sequence.csv
        run_dir = Path(tmp_path) / "data" / "raw" / "runs" / run_id
        meta = json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))
        assert meta["run_id"] == run_id
        assert meta["target_color"] == "white"
        assert meta["target_id"] == "white"
        assert meta["calibration_ref_id"] == "calib_2026_12"
        assert meta["sign_relative_to_tls"] == 1
        assert "git_commit" in meta
        assert meta["software_version"] == __version__

        with (run_dir / "sequence.csv").open("r", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            assert reader.fieldnames == CSV_COLUMNS
            rows = list(reader)
        assert len(rows) == 3
        for idx, row in enumerate(rows):
            assert int(row["step_idx"]) == idx
            assert row["step_status"] == "OK"
            assert float(row["ifm_pre_mm"]) == pytest.approx(steps[idx], abs=1e-4)
            assert float(row["ifm_post_mm"]) == pytest.approx(steps[idx], abs=1e-4)
            assert float(row["n_air_pre"]) > 1.0002
            assert float(row["n_air_post"]) > 1.0002
            assert row["timestamp_pre_utc"].endswith("Z")
            assert row["timestamp_post_utc"].endswith("Z")

        # Verify non-overwritable directory guarantee
        with pytest.raises(FileExistsError):
            RunStorage.create_run(
                data_dir=Path(tmp_path) / "data",
                os_path="mock",
                target_color="white",
                operator="Pascal",
                sign_relative_to_tls=1,
                abbe_offset_mm={"hy": 0.0, "hz": 0.0},
                run_id=run_id,
            )

        # Run second sequence (different color avoids same-second UTC run_id collision) and abort
        code, _ = _http_json(
            url,
            "POST",
            "/api/sequence/start",
            token,
            {
                "target_color": "grey",
                "operator": "Pascal",
                "steps_mm": [0.0, 500.0],
                "checklist_confirmed": True,
            },
        )
        assert code == 200
        _wait_until(
            lambda: ctrl.get_status()["sequence_state"] == SequenceState.READY_FOR_TLS.value
        )
        abort_run_id = ctrl.get_status()["active_run_id"]

        code, body = _http_json(url, "POST", "/api/sequence/abort", token, {})
        assert code == 200
        assert body["sequence_state"] == SequenceState.IDLE.value

        abort_csv = Path(tmp_path) / "data" / "raw" / "runs" / abort_run_id / "sequence.csv"
        abort_rows = list(csv.DictReader(abort_csv.open("r", encoding="utf-8")))
        assert len(abort_rows) == 1
        assert abort_rows[0]["step_status"] == "ABORTED"
        assert abort_rows[0]["ifm_post_mm"] == ""
        assert abort_rows[0]["n_air_post"] == ""
    finally:
        _stop_live_server(server, thread, ctrl)


def test_status_api_sanitizes_nan_and_fault_latch_stops_stage_only_once(tmp_path: Path) -> None:
    """NaN IFM samples must produce valid JSON (null) and active limit must not spam ESTOP."""
    server, thread, url, ctrl, mock = _start_live_server(tmp_path)
    token = server.session_token
    try:
        # Simulate laser-off NaN readings produced continuously by the IFM backend
        with mock._ifm_lock:
            mock._zero_origin_mm = float("nan")
        _wait_until(
            lambda: (
                ctrl._latest_ifm is not None
                and ctrl._latest_ifm.distance_mm != ctrl._latest_ifm.distance_mm
            )
        )

        code, status = _http_json(url, "GET", "/api/status", token)
        assert code == 200
        assert status["ifm"]["distance_mm"] is None
        assert status["ifm"]["raw_value"] is None

        # Trigger persistent hardware limit switch -> emergency_stop must fire only once
        before_estops = mock.estop_count
        mock.inject_limit_hit(True)
        _wait_until(
            lambda: ctrl.get_status()["sequence_state"] == SequenceState.FAULT_LATCHED.value
        )
        time.sleep(0.15)
        assert mock.estop_count == before_estops + 1
    finally:
        with mock._ifm_lock:
            mock._zero_origin_mm = 0.0
        mock.inject_limit_hit(False)
        _stop_live_server(server, thread, ctrl)


def test_stage_only_mode_when_ifm_offline_at_start(tmp_path: Path) -> None:
    """When IFM connect fails at startup, stage control still works in stage-only mode."""

    class _OfflineIfm:
        def connect(self) -> Dict[str, object]:
            raise HardwareError("E1735A USB device offline")

        def disconnect(self) -> None:
            return None

        def zero(self) -> None:
            raise HardwareError("offline")

        def read_sample(self) -> InterferometerSample:
            raise HardwareError("offline")

    cfg = _make_test_config(tmp_path)
    stage_and_env = MockBackend()
    ctrl = BridgeController(
        config=cfg,
        ifm=_OfflineIfm(),
        env=stage_and_env,
        stage=stage_and_env,
    )
    ctrl.start()
    try:
        status = ctrl.get_status()
        assert status["stage_connected"] is True
        assert status["ifm_connected"] is False
        assert status["ifm"] is None
        assert status["sequence_state"] == SequenceState.IDLE.value

        # Manual stage motion must succeed without IFM
        moved = ctrl.move_stage(250.0, 100.0)
        assert moved["stage_connected"] is True

        # IFM-dependent operations must be rejected cleanly
        with pytest.raises(StateConflictError):
            ctrl.zero_interferometer()
    finally:
        ctrl.stop()


def test_version_has_one_source_and_ui_settings_persist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pyproject reads the version from the package; the window keeps localStorage on disk."""
    from ifm_bridge.desktop import webview_storage_dir

    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text("utf-8")
    assert 'version = { attr = "ifm_bridge.__version__" }' in pyproject
    assert len(__version__.split(".")) == 3

    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert webview_storage_dir() == tmp_path / "PLStrack" / "webview"

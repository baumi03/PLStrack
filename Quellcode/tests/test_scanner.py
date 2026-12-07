"""Automatic scanning with the simulated scanner: normal run, pauses, STOP and records."""

from __future__ import annotations

import csv
import hashlib
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

import pytest

from ifm_bridge.controller import BridgeController, StateConflictError, ValidationError
from ifm_bridge.hal import FaultState, MockBackend, SequenceState
from ifm_bridge.scanner import MockScannerBackend, ScanRunner, ScanSettings
from ifm_bridge.server import build_controller_from_config, create_server

SETTINGS = {"resolution": "high", "quality": "normal"}


class RecordingStage(MockBackend):
    """Mock that records all target positions."""

    def __init__(self) -> None:
        super().__init__()
        self.moves: List[float] = []
        self.on_move: Callable[[], None] = lambda: None

    def move_absolute(self, target_mm: float, speed_mm_s: float) -> None:
        self.on_move()
        self.moves.append(target_mm)
        super().move_absolute(target_mm, speed_mm_s)


def wait_until(read: Callable[[], Any], accept: Callable[[Any], bool]) -> Any:
    deadline = time.monotonic() + 5.0
    value = read()
    while not accept(value):
        if time.monotonic() > deadline:
            raise AssertionError(f"Condition not reached, last value: {value}")
        time.sleep(0.005)
        value = read()
    return value


class Rig:
    """Controller with simulated stage, interferometer and scanner."""

    def __init__(self, tmp_path: Path) -> None:
        self.stage = RecordingStage()
        self.scanner = MockScannerBackend(scan_duration_s=0.05)
        self.runner = ScanRunner(
            self.scanner, "mock", poll_interval_s=0.01, start_timeout_s=0.5, scan_timeout_s=0.5
        )
        self.data_dir = tmp_path / "data"
        config: Dict[str, Any] = {
            "data_dir": str(self.data_dir),
            "soft_limits_mm": [0.0, 4500.0],
            "default_steps_mm": [0.0, 500.0],
            "default_speed_mm_s": 10.0,
            "ifm_poll_hz": 200.0,
            "stage_poll_hz": 200.0,
            "settle_window_size": 3,
            "move_timeout_s": 60.0,
        }
        self.ctrl = BridgeController(config, self.stage, self.stage, self.stage, self.runner)

    def start(self, **overrides: Any) -> None:
        args: Dict[str, Any] = {
            "target_color": "white",
            "operator": "Test",
            "checklist_confirmed": True,
            "auto_scan": True,
            "cables_confirmed": True,
            "scan_settings": SETTINGS,
        }
        args.update(overrides)
        self.ctrl.start_sequence(**args)

    def wait(self, state: SequenceState) -> Dict[str, Any]:
        return wait_until(self.ctrl.get_status, lambda s: s["sequence_state"] == state.value)

    def wait_phase(self, phase: str) -> None:
        wait_until(lambda: self.runner.snapshot().phase.value, lambda p: p == phase)

    def rows(self, name: str) -> List[Dict[str, str]]:
        with next(self.data_dir.rglob(name)).open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))


@pytest.fixture()
def rig(tmp_path: Path) -> Iterator[Rig]:
    result = Rig(tmp_path)
    result.ctrl.start()
    result.ctrl.connect_scanner()
    try:
        yield result
    finally:
        result.ctrl.stop()


def test_automatic_run_records_verified_scans(rig: Rig) -> None:
    rig.start(scan_repetitions=2)
    rig.wait(SequenceState.COMPLETED)

    wait_until(lambda: len(rig.rows("sequence.csv")), lambda n: n == 4)
    steps, scans = rig.rows("sequence.csv"), rig.rows("scans.csv")
    assert [float(row["nominal_pos_mm"]) for row in steps] == [0.0, 0.0, 500.0, 500.0]
    assert {row["step_status"] for row in steps} == {"OK"}
    assert [row["scan_id"] for row in steps] == [row["scan_name"] for row in scans]
    assert len(set(rig.scanner.started_scans)) == 4
    assert all(name.startswith("SIM_") for name in rig.scanner.started_scans)
    scans_dir = next(rig.data_dir.rglob("scans.csv")).parent / "scans"
    for row in scans:
        data = (scans_dir / row["local_file"]).read_bytes()
        assert row["scan_status"] == "DONE"
        assert row["sha256"] == hashlib.sha256(data).hexdigest()
    metadata = json.loads(next(rig.data_dir.rglob("metadata.json")).read_text(encoding="utf-8"))
    assert metadata["scanner"]["mode"] == "mock"
    assert metadata["scanner"]["settings"]["resolution"] == "high"


def test_stage_never_moves_before_copy_is_verified(rig: Rig) -> None:
    phases: List[str] = []
    rig.stage.on_move = lambda: phases.append(rig.runner.snapshot().phase.value)
    rig.scanner.copy_delay_s = 0.2
    rig.start()
    rig.wait(SequenceState.COMPLETED)
    assert phases == ["NONE", "DONE"]


@pytest.mark.parametrize(
    "fault",
    [
        "never_starts",
        "never_ends",
        "partial_scan",
        "wrong_name",
        "copy_fails",
        "copy_truncated",
        "stop_unconfirmed",
        "frozen_revision",
    ],
)
def test_scanner_fault_pauses_without_moving_on(rig: Rig, fault: str) -> None:
    setattr(rig.scanner, fault, True)
    rig.start()
    status = rig.wait(SequenceState.PAUSED)
    time.sleep(0.1)
    assert status["pause_reason"]
    assert rig.stage.moves == [0.0]
    assert len(rig.scanner.started_scans) == 1  # no automatic retry
    assert rig.rows("sequence.csv") == []
    assert [row["scan_status"] for row in rig.rows("scans.csv")] == ["FAILED"]


def test_resume_after_connection_loss(rig: Rig) -> None:
    rig.scanner.scan_duration_s = 0.3
    rig.start()
    rig.wait_phase("SCANNING")
    rig.scanner.connection_lost = True
    status = rig.wait(SequenceState.PAUSED)
    assert status["scanner"]["connected"] is False
    assert "unbekannt" in status["pause_reason"]

    rig.scanner.connection_lost = False
    with pytest.raises(ValidationError):
        rig.ctrl.resume_sequence(cables_confirmed=False)
    with pytest.raises(StateConflictError):  # no automatic reconnect
        rig.ctrl.resume_sequence(cables_confirmed=True)
    rig.ctrl.connect_scanner()
    rig.scanner.never_ends = True
    with pytest.raises(StateConflictError):  # old scan is still rotating
        rig.ctrl.resume_sequence(cables_confirmed=True)
    rig.scanner.never_ends = False
    wait_until(lambda: rig.scanner.read_status().active, lambda active: not active)
    rig.ctrl.resume_sequence(cables_confirmed=True)
    rig.wait(SequenceState.COMPLETED)

    wait_until(lambda: len(rig.rows("sequence.csv")), lambda n: n == 2)
    names = [row["scan_name"] for row in rig.rows("scans.csv")]
    assert [name[-7:] for name in names] == ["s000_a1", "s000_a2", "s001_a1"]
    assert [row["scan_id"] for row in rig.rows("sequence.csv")] == names[1:]


def test_blocked_scanner_pauses_by_watchdog(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    release = threading.Event()
    monkeypatch.setattr(rig.scanner, "start_scan", lambda *args: release.wait(5.0))
    monkeypatch.setattr(rig.runner, "overdue", lambda job: not job.finished)
    try:
        rig.start()
        rig.wait(SequenceState.PAUSED)
        with pytest.raises(StateConflictError):
            rig.ctrl.resume_sequence(cables_confirmed=True)
    finally:
        release.set()


@pytest.mark.parametrize("stop_name", ["emergency_stop", "abort_sequence", "stop_stage"])
def test_operator_stop_ends_scan_and_run(rig: Rig, stop_name: str) -> None:
    rig.scanner.scan_duration_s = 0.3
    rig.start()
    rig.wait_phase("SCANNING")
    getattr(rig.ctrl, stop_name)()
    rig.wait_phase("ABORTED")
    time.sleep(0.4)
    expected = "FAULT_LATCHED" if stop_name == "emergency_stop" else "IDLE"
    assert rig.ctrl.get_status()["sequence_state"] == expected
    assert rig.scanner.stop_count == 1
    assert rig.stage.moves == [0.0]
    assert [row["scan_status"] for row in rig.rows("scans.csv")] == ["ABORTED"]
    assert [row["step_status"] for row in rig.rows("sequence.csv")] == ["ABORTED"]


def test_beam_loss_during_scan_stops_scanner(rig: Rig) -> None:
    rig.scanner.scan_duration_s = 0.4
    rig.start()
    rig.wait_phase("SCANNING")
    rig.stage.inject_beam_loss(True)
    status = rig.wait(SequenceState.FAULT_LATCHED)
    assert status["fault_state"] == FaultState.BEAM_LOST.value
    rig.wait_phase("ABORTED")


def test_beam_loss_ends_paused_run(rig: Rig) -> None:
    rig.scanner.copy_fails = True
    rig.start()
    rig.wait(SequenceState.PAUSED)
    rig.stage.inject_beam_loss(True)
    rig.wait(SequenceState.FAULT_LATCHED)


def test_stop_directly_before_scan_start_prevents_scan(rig: Rig) -> None:
    original = rig.ctrl._start_scan
    done = threading.Event()

    def stop_first(*args: Any) -> None:
        rig.ctrl.emergency_stop()
        original(*args)
        done.set()

    rig.ctrl._start_scan = stop_first  # type: ignore[method-assign]
    rig.start()
    assert done.wait(5.0)
    time.sleep(0.05)
    assert rig.scanner.started_scans == []
    assert rig.ctrl.get_status()["sequence_state"] == "FAULT_LATCHED"


def test_start_requirements(rig: Rig) -> None:
    invalid: List[Dict[str, Any]] = [
        {"cables_confirmed": False},
        {"scan_repetitions": 0},
        {"scan_repetitions": 21},
        {"scan_repetitions": None},
        {"scan_settings": None},
        {"scan_settings": {**SETTINGS, "hz_from_deg": 90, "hz_to_deg": 10}},
        {"scan_settings": {**SETTINGS, "v_to_deg": None}},
    ]
    for overrides in invalid:
        with pytest.raises(ValidationError):
            rig.start(**overrides)
    with pytest.raises(StateConflictError):
        rig.start(scan_settings={**SETTINGS, "resolution": "unbekannt"})
    rig.ctrl.disconnect_scanner()
    with pytest.raises(StateConflictError):
        rig.start()
    assert rig.ctrl.get_status()["sequence_state"] == "IDLE"
    assert list(rig.data_dir.rglob("sequence.csv")) == []


def test_manual_run_is_unchanged(rig: Rig) -> None:
    rig.start(auto_scan=False, cables_confirmed=False, scan_settings=None)
    for done in (0, 1):
        wait_until(
            rig.ctrl.get_status,
            lambda s: (
                s["sequence_state"] == "READY_FOR_TLS" and len(s["recent_steps"]) == done  # noqa: B023
            ),
        )
        rig.ctrl.confirm_scan(f"hand-{done}")
    rig.wait(SequenceState.COMPLETED)
    assert rig.scanner.started_scans == []
    assert list(rig.data_dir.rglob("scans.csv")) == []


def test_confirm_scan_is_rejected_in_automatic_run(rig: Rig) -> None:
    rig.scanner.scan_duration_s = 0.3
    rig.start()
    rig.wait(SequenceState.READY_FOR_TLS)
    with pytest.raises(StateConflictError):
        rig.ctrl.confirm_scan("hand")


def test_sequence_loop_error_stops_stage_and_latches(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_write(*args: Any) -> None:
        raise PermissionError("sequence.csv ist gesperrt")

    monkeypatch.setattr("ifm_bridge.storage.RunStorage.append_step", broken_write)
    rig.start()
    status = rig.wait(SequenceState.FAULT_LATCHED)
    time.sleep(0.05)
    assert "gesperrt" in status["fault_detail"]
    assert rig.stage.moves == [0.0]
    assert all(thread.is_alive() for thread in rig.ctrl._threads)


def test_api_routes_and_scanner_mode(tmp_path: Path) -> None:
    config: Dict[str, Any] = {
        "data_dir": str(tmp_path / "data"),
        "interferometer_mode": "mock",
        "stage_mode": "mock",
        "env_mode": "mock",
        "soft_limits_mm": [0.0, 4500.0],
        "default_steps_mm": [0.0],
    }
    assert build_controller_from_config(config).get_status()["scanner"]["mode"] == "manual"
    with pytest.raises(ValueError):
        build_controller_from_config({**config, "scanner_mode": "zf"})

    config["scanner_mode"] = "mock"
    ctrl = build_controller_from_config(config)
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    server = create_server(config, ctrl, session_token="t", port=0, config_path=config_path)
    ctrl.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(path: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}{path}",
            data=json.dumps(payload or {}).encode(),
            headers={"Authorization": "Bearer t", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5.0) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    try:
        assert post("/api/scanner/connect")[1]["scanner"]["connected"] is True
        assert post("/api/scanner/disconnect")[1]["scanner"]["connected"] is False
        assert post("/api/sequence/resume", {"cables_confirmed": "true"})[0] == 400
        assert post("/api/sequence/resume", {"cables_confirmed": True})[0] == 409
        assert post("/api/settings", {"scanner_mode": "zf"})[0] == 400

        # A PLS change keeps the other devices connected and writes only its own key.
        disk = {**config, "stage_mode": "phytron"}
        config_path.write_text(json.dumps(disk), encoding="utf-8")
        assert post("/api/scanner/connect")[0] == 200
        previous = ctrl._scanner
        assert post("/api/settings", {"scanner_mode": "mock"})[1]["scanner"]["connected"] is True
        assert post("/api/settings", {"scanner_mode": "manual"})[1]["scanner"]["mode"] == "manual"
        assert server.controller is ctrl
        assert previous is not None and previous.to_dict()["connected"] is False
        assert json.loads(config_path.read_text(encoding="utf-8")) == {
            **disk,
            "scanner_mode": "manual",
        }
        assert post("/api/scanner/connect")[0] == 409
        assert post("/api/settings", {"scanner_mode": "mock"})[1]["scanner"]["mode"] == "mock"

        # The pillar decides the PLS distance: from P9 only 4500 - 1500 = 3000 mm are allowed.
        for wrong in (0, 10, True, "3"):
            assert post("/api/settings", {"pls_pillar": wrong})[0] == 400
        run = {"target_color": "white", "operator": "T", "checklist_confirmed": True}
        assert post("/api/settings", {"pls_pillar": 9})[1]["pls_pillar"] == 9
        assert server.controller is ctrl
        assert json.loads(config_path.read_text(encoding="utf-8"))["pls_pillar"] == 9
        assert "P9" in str(post("/api/sequence/start", {**run, "steps_mm": [3100.0]})[1])
        assert post("/api/settings", {"pls_pillar": 8})[0] == 200
        assert post("/api/sequence/start", {**run, "steps_mm": [3100.0]})[0] == 200
        metadata = next((tmp_path / "data").rglob("metadata.json"))
        assert json.loads(metadata.read_text(encoding="utf-8"))["pls_pillar"] == "P8"
        assert post("/api/settings", {"pls_pillar": 1})[0] == 409
        assert post("/api/sequence/abort")[0] == 200

        # Other devices are reconnected with a new controller; PLS mode and pillar are kept.
        status = post("/api/settings", {"soft_limits_mm": [0.0, 4000.0]})[1]
        assert server.controller is not ctrl
        assert status["scanner"]["mode"] == "mock"
        assert status["pls_pillar"] == 8
    finally:
        server.shutdown()
        server.server_close()
        server.controller.stop()


def test_default_scan_settings_are_valid() -> None:
    assert ScanSettings.from_payload(SETTINGS) == ScanSettings("high", "normal")


# --- Manual head alignment ---


def wait_head(rig: Rig) -> Dict[str, Any]:
    return wait_until(lambda: rig.ctrl.get_status()["scanner"]["head"], lambda h: not h["action"])


def turn_head(rig: Rig, angle_deg: float) -> Dict[str, Any]:
    rig.scanner.head_speed_deg_s = 5000.0
    rig.ctrl.control_scanner_head("move", angle_deg, cables_confirmed=True)
    return wait_head(rig)


def test_first_move_initializes_the_motor(rig: Rig) -> None:
    assert rig.ctrl.get_status()["scanner"]["head"]["angle_deg"] is None
    with pytest.raises(StateConflictError, match="unbekannt"):
        rig.ctrl.control_scanner_head("hold")
    with pytest.raises(ValidationError, match="Kabel"):
        rig.ctrl.control_scanner_head("move", 90.5)
    with pytest.raises(ValidationError, match="360"):
        rig.ctrl.control_scanner_head("move", 361.0, cables_confirmed=True)
    head = turn_head(rig, 90.5)
    assert head["angle_deg"] == 90.5 and head["error"] == ""
    rig.ctrl.control_scanner_head("hold")
    assert wait_head(rig)["holding"]


def test_motor_can_be_initialized_separately(rig: Rig) -> None:
    rig.scanner.head_speed_deg_s = 5000.0
    with pytest.raises(ValidationError, match="Kabel"):
        rig.ctrl.control_scanner_head("initialize")
    rig.ctrl.control_scanner_head("initialize", cables_confirmed=True)
    head = wait_head(rig)
    assert head["referenced"] and head["angle_deg"] == 0.0 and head["error"] == ""


@pytest.mark.parametrize("stop_name", ["stop_scanner_head", "emergency_stop"])
def test_stop_ends_head_rotation(rig: Rig, stop_name: str) -> None:
    turn_head(rig, 5.0)
    rig.scanner.head_speed_deg_s = 10.0
    rig.ctrl.control_scanner_head("move", 300.0, cables_confirmed=True)
    with pytest.raises(StateConflictError, match="beschäftigt"):
        rig.start()  # no run while the head turns
    getattr(rig.ctrl, stop_name)()
    head = wait_head(rig)
    assert "STOP" in head["error"] and not head["moving"]
    assert head["angle_deg"] < 100.0
    assert rig.scanner.stop_count == 1


def test_head_is_locked_during_run_and_after_fault(rig: Rig) -> None:
    rig.scanner.scan_duration_s = 0.4
    rig.start()
    rig.wait_phase("SCANNING")
    with pytest.raises(StateConflictError, match="laufende Messreihe"):
        rig.ctrl.control_scanner_head("move", 10.0, cables_confirmed=True)
    rig.ctrl.stop_scanner_head()  # must not touch the scan of the run
    rig.wait_phase("DONE")
    assert rig.scanner.stop_count == 0
    rig.ctrl.emergency_stop()
    with pytest.raises(StateConflictError):
        rig.ctrl.control_scanner_head("move", 10.0, cables_confirmed=True)


def test_connection_loss_while_turning_disconnects(rig: Rig) -> None:
    rig.scanner.head_speed_deg_s = 1.0
    rig.ctrl.control_scanner_head("move", 10.0, cables_confirmed=True)
    rig.scanner.connection_lost = True
    assert "PLS-Zustand unbekannt" in wait_head(rig)["error"]
    assert not rig.ctrl.get_status()["scanner"]["connected"]


# --- Time plan ---


def make_plan(rig: Rig, delay_s: float = 0.2, interval: float = 0, duration: float = 0) -> None:
    request: Dict[str, Any] = {
        "target_color": "white",
        "operator": "Test",
        "checklist_confirmed": True,
        "auto_scan": True,
        "cables_confirmed": True,
        "scan_settings": SETTINGS,
        "steps_mm": [0.0],
    }
    rig.ctrl.plan_sequence(time.time() + delay_s, interval, duration, request)


def test_plan_starts_run_at_the_given_time(rig: Rig) -> None:
    make_plan(rig, delay_s=0.5)
    assert rig.ctrl.get_status()["plan"]["total"] == 1
    with pytest.raises(StateConflictError, match="Zeitplan"):
        rig.start()
    with pytest.raises(StateConflictError, match="Zeitplan"):
        rig.ctrl.create_project("Neu")
    assert rig.ctrl.get_status()["sequence_state"] == "IDLE"
    status = rig.wait(SequenceState.COMPLETED)
    assert status["plan"] is None and "1 von 1" in status["plan_message"]
    metadata = json.loads(next(rig.data_dir.rglob("metadata.json")).read_text(encoding="utf-8"))
    assert metadata["scanner"]["plan"]["total"] == 1


def test_plan_repeats_and_skips_missed_times(rig: Rig) -> None:
    make_plan(rig, interval=15, duration=60)
    plan = wait_until(lambda: rig.ctrl.get_status()["plan"], lambda p: p["started"] == 1)
    assert plan["total"] == 4
    assert plan["next_ts"] == pytest.approx(plan["start_ts"] + 900)
    rig.wait(SequenceState.COMPLETED)

    active = rig.ctrl._plan
    assert active is not None
    active.next_ts = time.time() - 3600  # computer was asleep
    wait_until(lambda: rig.ctrl.get_status()["plan"], lambda p: p["skipped"] == 1)
    assert len(rig.scanner.started_scans) == 1

    # Run folders are named by the second.
    time.sleep(1.0)
    active.next_ts = time.time()  # due: starts from COMPLETED without operator input
    wait_until(lambda: rig.ctrl.get_status()["plan"], lambda p: p["started"] == 2)


@pytest.mark.parametrize("stop_name", ["emergency_stop", "abort_sequence", "stop_stage"])
def test_stop_during_planned_run_ends_plan(rig: Rig, stop_name: str) -> None:
    rig.scanner.scan_duration_s = 0.4
    make_plan(rig, interval=1, duration=10)
    rig.wait_phase("SCANNING")
    getattr(rig.ctrl, stop_name)()
    assert rig.ctrl.get_status()["plan"] is None


@pytest.mark.parametrize("stop_name", ["emergency_stop", "cancel_plan"])
def test_cancelled_plan_never_starts(rig: Rig, stop_name: str) -> None:
    make_plan(rig, delay_s=0.4)
    getattr(rig.ctrl, stop_name)()
    if stop_name == "emergency_stop":
        rig.ctrl.acknowledge_fault()
    time.sleep(0.7)
    assert rig.ctrl.get_status()["sequence_state"] == "IDLE"
    assert rig.scanner.started_scans == []


def test_plan_ends_with_reason_if_scanner_is_missing(rig: Rig) -> None:
    make_plan(rig, delay_s=0.3)
    rig.ctrl.disconnect_scanner()
    status = wait_until(rig.ctrl.get_status, lambda s: s["plan"] is None)
    assert "PLS ist nicht verbunden" in status["plan_message"]
    assert status["sequence_state"] == "IDLE"


def test_plan_rejects_invalid_times(rig: Rig) -> None:
    for delay, interval, duration in ((-5, 0, 0), (60, 0.5, 10), (60, 30, 10), (1e9, 0, 0)):
        with pytest.raises(ValidationError):
            make_plan(rig, delay, interval, duration)
    assert rig.ctrl.get_status()["plan"] is None

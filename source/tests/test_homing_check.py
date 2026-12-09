"""Zero point check: repeated reference runs from a start position."""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest

from ifm_bridge import __version__
from ifm_bridge.controller import BridgeController, StateConflictError, ValidationError
from ifm_bridge.hal import MockBackend
from ifm_bridge.storage import ProjectManager


class SlowHomeBackend(MockBackend):
    """Mock whose reference run takes a little time and ends a few micrometres apart."""

    def __init__(self, home_delay_s: float = 0.0) -> None:
        super().__init__()
        self.calls: List[str] = []
        self.home_delay_s = home_delay_s
        self.home_offsets_mm: List[float] = []

    def home(self) -> None:
        time.sleep(self.home_delay_s)
        super().home()
        if self.home_offsets_mm:
            with self._stage_lock:
                self._position_mm = self.home_offsets_mm.pop(0)
        self.calls.append("home")

    def move_absolute(self, target_mm: float, speed_mm_s: float) -> None:
        self.calls.append(f"move {target_mm:.0f} @{speed_mm_s:.0f}")
        super().move_absolute(target_mm, speed_mm_s)


def _config(tmp_path: Path) -> Dict[str, Any]:
    return {
        "data_dir": str(tmp_path / "data"),
        "soft_limits_mm": [0.0, 4500.0],
        "default_speed_mm_s": 10.0,
        "ifm_poll_hz": 200.0,
        "stage_poll_hz": 200.0,
        "settle_window_size": 3,
        "move_timeout_s": 60.0,
        "homing_check_dwell_s": 0.0,
        "homing_check_start_grace_s": 0.02,
    }


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[tuple]:
    backend = SlowHomeBackend()
    ctrl = BridgeController(_config(tmp_path), backend, backend, backend)
    ctrl.start()
    try:
        yield ctrl, backend
    finally:
        ctrl.stop()


def _wait_check_end(ctrl: BridgeController, timeout_s: float = 10.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status = ctrl.get_status()
        if status["homing_check"] and not status["homing_check"]["active"]:
            return status
        time.sleep(0.01)
    raise AssertionError("zero point check did not end")


def _wait_rows(ctrl: BridgeController, rows: int) -> None:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if len(ctrl.get_status()["homing_check"]["rows"]) >= rows:
            return
        time.sleep(0.005)
    raise AssertionError(f"{rows} rows not reached")


def test_check_runs_all_cycles_and_saves_csv_and_summary(rig: tuple) -> None:
    ctrl, backend = rig
    # reference run, then three runs ending 0, +4 and -2 micrometres from it
    backend.home_offsets_mm = [0.0, 0.0, 0.004, -0.002]
    status = ctrl.start_homing_check(cycles=3, start_mm=200.0, speed_mm_s=12.0)
    assert status["sequence_state"] == "HOMING_CHECK"

    status = _wait_check_end(ctrl)
    hc = status["homing_check"]
    assert status["sequence_state"] == "IDLE"
    assert hc["message"] == "Abgeschlossen"
    assert backend.calls == ["home"] + ["move 200 @12", "home"] * 3
    devs = [round(r["home_deviation_um"], 3) for r in hc["rows"]]
    assert devs == [0.0, 4.0, -2.0]
    assert hc["summary"]["runs"] == 3
    assert hc["summary"]["range_um"] == pytest.approx(6.0)
    assert hc["summary"]["sd_um"] == pytest.approx(3.0551, abs=1e-3)  # empirical, n - 1
    assert all(r["ifm_at_start_mm"] == pytest.approx(200.0) for r in hc["rows"])

    csv_path = Path(hc["csv_path"])
    assert csv_path.parent.name == "homing"
    with csv_path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["run"] for r in rows] == ["1", "2", "3"]
    summary = json.loads(csv_path.with_suffix(".json").read_text(encoding="utf-8"))
    assert summary["message"] == "Abgeschlossen" and summary["summary"]["runs"] == 3
    assert summary["start_mm"] == 200.0 and summary["cycles"] == 3
    assert summary["software_version"] == __version__

    artifacts = ProjectManager.list_artifacts(Path(status["active_project_path"]))
    assert artifacts["homing"][0]["name"] == csv_path.name
    assert artifacts["homing"][0]["rows"] == 3


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cycles": 0},
        {"cycles": 51},
        {"cycles": True},
        {"cycles": 2.5},
        {"start_mm": 5.0},
        {"start_mm": 5000.0},
        {"speed_mm_s": 0.0},
    ],
)
def test_invalid_parameters_are_rejected(rig: tuple, kwargs: Dict[str, Any]) -> None:
    ctrl, _ = rig
    with pytest.raises(ValidationError):
        ctrl.start_homing_check(**kwargs)
    assert ctrl.get_status()["sequence_state"] == "IDLE"


def test_check_blocks_other_motion_and_second_start(tmp_path: Path) -> None:
    backend = SlowHomeBackend(home_delay_s=0.05)
    ctrl = BridgeController(_config(tmp_path), backend, backend, backend)
    ctrl.start()
    try:
        ctrl.start_homing_check(cycles=20)
        with pytest.raises(StateConflictError):
            ctrl.start_homing_check(cycles=2)
        with pytest.raises(StateConflictError):
            ctrl.move_stage(100.0)
        with pytest.raises(StateConflictError):
            ctrl.home_stage()
        ctrl.stop_homing_check()
        _wait_check_end(ctrl)
    finally:
        ctrl.stop()


@pytest.mark.parametrize("stop_name", ["stop_homing_check", "stop_stage", "abort_sequence"])
def test_stop_ends_the_check_and_keeps_the_rows(tmp_path: Path, stop_name: str) -> None:
    backend = SlowHomeBackend(home_delay_s=0.02)
    ctrl = BridgeController(_config(tmp_path), backend, backend, backend)
    ctrl.start()
    try:
        ctrl.start_homing_check(cycles=50)
        _wait_rows(ctrl, 1)
        getattr(ctrl, stop_name)()
        status = _wait_check_end(ctrl)
        hc = status["homing_check"]
        assert status["sequence_state"] == "IDLE" and status["fault_state"] == "NONE"
        assert hc["message"] in ("Abgebrochen", "Beendet durch STOP")
        assert 1 <= len(hc["rows"]) < 50
        summary = json.loads(Path(hc["csv_path"]).with_suffix(".json").read_text("utf-8"))
        assert summary["summary"]["runs"] == len(hc["rows"])
        # Afterwards the stage can be driven by hand again.
        ctrl.move_stage(50.0)
    finally:
        ctrl.stop()


def test_emergency_stop_latches_and_ends_the_check(tmp_path: Path) -> None:
    backend = SlowHomeBackend(home_delay_s=0.02)
    ctrl = BridgeController(_config(tmp_path), backend, backend, backend)
    ctrl.start()
    try:
        ctrl.start_homing_check(cycles=50)
        _wait_rows(ctrl, 1)
        ctrl.emergency_stop("Test")
        status = _wait_check_end(ctrl)
        assert status["sequence_state"] == "FAULT_LATCHED"
        assert status["fault_state"] == "ESTOP_TRIGGERED"
        assert "Fehlersperre" in status["homing_check"]["message"]
    finally:
        ctrl.stop()


def test_beam_loss_latches_and_ends_the_check(tmp_path: Path) -> None:
    backend = SlowHomeBackend(home_delay_s=0.02)
    ctrl = BridgeController(_config(tmp_path), backend, backend, backend)
    ctrl.start()
    try:
        ctrl.start_homing_check(cycles=50)
        _wait_rows(ctrl, 1)
        backend._beam_loss_active = True
        status = _wait_check_end(ctrl)
        assert status["sequence_state"] == "FAULT_LATCHED"
        assert status["fault_state"] == "BEAM_LOST"
        assert backend.estop_count >= 1
    finally:
        ctrl.stop()


def test_check_needs_a_valid_beam(rig: tuple) -> None:
    ctrl, backend = rig
    backend._beam_loss_active = True
    time.sleep(0.05)
    with pytest.raises(StateConflictError, match="Strahl"):
        ctrl.start_homing_check(cycles=2)
    assert ctrl.get_status()["homing_check"] is None

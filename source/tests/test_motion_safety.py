"""Regression tests: STOP interlock, stale homing status and distance-based time limits."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from ifm_bridge.adapters import PhytronStageBackend
from ifm_bridge.controller import BridgeController, StateConflictError
from ifm_bridge.hal import MockBackend, SequenceState, StageStatus
from ifm_bridge.storage import RunStorage


class RecordingBackend(MockBackend):
    """Mock that records the order of motion, stop and zero commands."""

    def __init__(self, home_delay_s: float = 0.0) -> None:
        super().__init__()
        self.calls: List[str] = []
        self.home_delay_s = home_delay_s

    def home(self) -> None:
        time.sleep(self.home_delay_s)
        super().home()
        self.calls.append("home")

    def move_absolute(self, target_mm: float, speed_mm_s: float) -> None:
        self.calls.append(f"move {target_mm:.0f}")
        super().move_absolute(target_mm, speed_mm_s)

    def emergency_stop(self) -> None:
        self.calls.append("stop")
        super().emergency_stop()

    def zero(self) -> None:
        self.calls.append("zero")
        super().zero()


def _config(tmp_path: Path) -> Dict[str, Any]:
    return {
        "data_dir": str(tmp_path / "data"),
        "soft_limits_mm": [0.0, 4500.0],
        "default_steps_mm": [0.0, 500.0],
        "default_speed_mm_s": 10.0,
        "ifm_poll_hz": 200.0,
        "stage_poll_hz": 200.0,
        "settle_window_size": 3,
        "move_timeout_s": 60.0,
    }


def _wait_for(ctrl: BridgeController, state: SequenceState) -> None:
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if ctrl.get_status()["sequence_state"] == state.value:
            return
        time.sleep(0.005)
    raise AssertionError(f"State {state.value} not reached")


def _start_run(ctrl: BridgeController) -> None:
    ctrl.start_sequence(target_color="white", operator="Test", checklist_confirmed=True)


@pytest.mark.parametrize("stop_name", ["emergency_stop", "abort_sequence", "stop_stage"])
def test_queued_sequence_move_is_discarded_after_stop(tmp_path: Path, stop_name: str) -> None:
    mock = RecordingBackend()
    ctrl = BridgeController(_config(tmp_path), mock, mock, mock)
    ctrl.start()
    try:
        _start_run(ctrl)
        _wait_for(ctrl, SequenceState.READY_FOR_TLS)
        original = ctrl._issue_stage_move
        done = threading.Event()

        def stop_before_send(*args: Any) -> None:
            getattr(ctrl, stop_name)()
            original(*args)
            done.set()

        ctrl._issue_stage_move = stop_before_send  # type: ignore[method-assign]
        ctrl.confirm_scan("scan-1")
        assert done.wait(3.0)
        assert "move 500" not in mock.calls
    finally:
        ctrl.stop()


def test_manual_move_waiting_for_stage_is_discarded_after_stop(tmp_path: Path) -> None:
    mock = RecordingBackend()
    ctrl = BridgeController(_config(tmp_path), mock, mock, mock)
    mock.connect()
    errors: List[Exception] = []

    def move() -> None:
        try:
            ctrl.move_stage(1000.0)
        except StateConflictError as exc:
            errors.append(exc)

    ctrl._stage_lock.acquire()
    move_thread = threading.Thread(target=move)
    stop_thread = threading.Thread(target=ctrl.emergency_stop)
    move_thread.start()
    time.sleep(0.05)
    stop_thread.start()
    time.sleep(0.05)
    ctrl._stage_lock.release()
    move_thread.join(2.0)
    stop_thread.join(2.0)

    assert mock.calls == ["stop"]
    assert len(errors) == 1


def test_stop_during_start_preparation_is_not_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mock = RecordingBackend()
    ctrl = BridgeController(_config(tmp_path), mock, mock, mock)
    ctrl.start()
    try:
        original = RunStorage.create_run

        def stop_while_preparing(**kwargs: Any) -> RunStorage:
            ctrl.emergency_stop()
            return original(**kwargs)

        monkeypatch.setattr(RunStorage, "create_run", stop_while_preparing)
        with pytest.raises(StateConflictError):
            _start_run(ctrl)
        assert ctrl.get_status()["sequence_state"] == SequenceState.FAULT_LATCHED.value
        assert "home" not in mock.calls
    finally:
        ctrl.stop()


def test_new_run_does_not_use_previous_homed_status(tmp_path: Path) -> None:
    mock = RecordingBackend(home_delay_s=0.15)
    ctrl = BridgeController(_config(tmp_path), mock, mock, mock)
    ctrl.start()
    try:
        ctrl.home_stage()
        ctrl.move_stage(1000.0)
        mock.calls.clear()
        _start_run(ctrl)
        _wait_for(ctrl, SequenceState.READY_FOR_TLS)
        assert mock.calls == ["home", "zero", "move 0"]
    finally:
        ctrl.stop()


def test_time_limits_follow_distance_and_real_speed(tmp_path: Path) -> None:
    mock = MockBackend()
    stage = PhytronStageBackend()  # never connected: only the calculation is used
    ctrl = BridgeController(_config(tmp_path), mock, mock, stage)

    def status(position_mm: float, is_homed: bool) -> StageStatus:
        return StageStatus(
            position_mm=position_mm,
            is_moving=False,
            is_homed=is_homed,
            limit_min_hit=False,
            limit_max_hit=False,
            fault_code=0,
        )

    home_speed = 200 * 8 * 0.00549863
    ctrl._latest_stage = status(1000.0, True)
    assert ctrl._homing_timeout_locked() == pytest.approx(1.25 * 1000.0 / home_speed + 15.0)
    assert ctrl._move_timeout_locked(4000.0) == pytest.approx(390.0, abs=1.0)
    # Short moves keep the configured minimum.
    assert ctrl._move_timeout_locked(1010.0) == 60.0
    # Unknown position: allow the whole configured travel.
    ctrl._latest_stage = status(0.0, False)
    assert ctrl._homing_timeout_locked() == pytest.approx(1.25 * 4500.0 / home_speed + 15.0)


def test_mock_freerun_direction_matches_real_stage() -> None:
    mock = MockBackend()
    mock.connect()
    mock.freerun("-", 15.0)
    mock.read_status()  # must not stop at the zero point it is leaving
    time.sleep(0.05)
    assert mock.read_status().position_mm > 0.0

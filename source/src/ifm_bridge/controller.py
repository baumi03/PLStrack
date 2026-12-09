"""Safety controller, thread synchronization, and sequence state machine."""

from __future__ import annotations

import logging
import math
import statistics
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Deque, Dict, Iterator, List, Optional, Tuple

from ifm_bridge.ciddor import apply_air_compensation, compute_refractive_index
from ifm_bridge.hal import (
    EnvironmentBackend,
    EnvSample,
    FaultState,
    HardwareError,
    InterferometerBackend,
    InterferometerSample,
    SequenceState,
    StageBackend,
    StageStatus,
    utc_now_iso,
)
from ifm_bridge.scanner import ScanJob, ScannerError, ScanPhase, ScanRunner, ScanSettings
from ifm_bridge.storage import (
    HomingCheckStorage,
    ManualMeasurementStorage,
    ProjectManager,
    RunStorage,
)

_LOGGER = logging.getLogger("ifm_bridge.controller")

VALID_TARGET_COLORS = ("white", "grey", "green", "black")
ACTIVE_SEQUENCE_STATES = {
    SequenceState.HOMING,
    SequenceState.MOVING_TO_STEP,
    SequenceState.SETTLING,
    SequenceState.READY_FOR_TLS,
    SequenceState.POST_SCAN_VERIFY,
    SequenceState.PAUSED,
}
# A lost beam stops the stage in these states.
BEAM_GUARDED_STATES = ACTIVE_SEQUENCE_STATES | {SequenceState.HOMING_CHECK}
MAX_SCAN_REPETITIONS = 20
# Zero point check: repeated reference runs, each started from the same position.
HOMING_CHECK_MAX_CYCLES = 50
HOMING_CHECK_MIN_START_MM = 10.0
HOMING_CHECK_DWELL_S = 1.0  # wait after each stop before averaging
HOMING_CHECK_START_GRACE_S = 1.5  # time for the stage poll to report a started motion
HOMING_CHECK_SAMPLES = 20  # interferometer samples averaged per position (1 s at 20 Hz)
# A planned run never starts late, e.g. after the computer woke up from sleep.
MAX_PLAN_DELAY_S = 30.0
MAX_PLAN_SPAN_S = 30 * 86400.0


class ValidationError(ValueError):
    """Raised on invalid input arguments or safety limit violations (HTTP 400)."""


class StateConflictError(RuntimeError):
    """Raised when an operation is invalid in the current controller state (HTTP 409)."""


class HardwareIOError(RuntimeError):
    """Raised when a hardware backend call fails (HTTP 503)."""


@dataclass
class RunPlan:
    """``total`` automatic runs at start, start + interval, ... (Unix time, seconds)."""

    request: Dict[str, Any]  # arguments for start_sequence
    cables_confirmed_utc: str
    start_ts: float
    interval_s: float  # 0 = single run
    next_ts: float
    total: int
    started: int = 0
    skipped: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "start_ts": self.start_ts,
            "interval_s": self.interval_s,
            "next_ts": self.next_ts,
            "total": self.total,
            "started": self.started,
            "skipped": self.skipped,
        }


# Pillars P1 to P9: horizontal distance from P1 in mm (network measurement, 2026-11-17).
# P9 is next to the stage, the interferometer stands behind it.
PILLARS_MM = (0, 3737, 7482, 11240, 14996, 18737, 22483, 26230, 29980)


class BridgeController:
    """Thread-safe controller coordinating interferometer, environment, and stage backends."""

    def __init__(
        self,
        config: Dict[str, Any],
        ifm: InterferometerBackend,
        env: EnvironmentBackend,
        stage: StageBackend,
        scanner: Optional[ScanRunner] = None,
    ) -> None:
        self._config = dict(config)
        # None = manual scanner operation with confirm_scan()
        self._scanner = scanner
        self._ifm = ifm
        self._env = env
        self._stage = stage

        # IFM I/O and stage I/O never share a lock. The only permitted nesting is
        # _stage_lock -> _state_lock; never acquire _stage_lock while holding _state_lock.
        # The same applies to the scanner: never call self._scanner holding _state_lock.
        self._ifm_lock = threading.Lock()
        self._stage_lock = threading.Lock()
        self._state_lock = threading.Lock()

        # Configuration parameters
        soft_limits = self._config["soft_limits_mm"]
        self._soft_min_mm = float(soft_limits[0])
        self._soft_max_mm = float(soft_limits[1])
        self._target_tolerance_mm = float(self._config.get("target_tolerance_mm", 0.25))
        self._default_speed_mm_s = float(self._config.get("default_speed_mm_s", 100.0))
        self._freerun_slow_mm_s = float(self._config.get("freerun_slow_mm_s", 5.0))
        self._freerun_fast_mm_s = float(self._config.get("freerun_fast_mm_s", 10.0))
        self._min_beam_strength_pct = float(self._config.get("min_beam_strength_pct", 50.0))
        self._ifm_poll_hz = float(self._config.get("ifm_poll_hz", 20.0))
        self._stage_poll_hz = float(self._config.get("stage_poll_hz", 10.0))
        self._dll_returns_compensated_air = bool(
            self._config.get("dll_returns_compensated_air", True)
        )
        self._pls_pillar = self.validate_pillar(self._config.get("pls_pillar", 1))
        self._p9_to_stage_zero_mm = float(self._config.get("p9_to_stage_zero_mm", 4500.0))
        self._min_tls_distance_mm = float(self._config.get("min_tls_distance_mm", 1500.0))
        self._settle_window_size = max(1, int(self._config.get("settle_window_size", 10)))
        self._settle_sigma_mm = float(self._config.get("settle_sigma_mm", 0.005))
        self._settle_timeout_s = float(self._config.get("settle_timeout_s", 15.0))
        self._move_timeout_s = float(self._config.get("move_timeout_s", 60.0))
        self._max_drift_mm = float(self._config.get("max_drift_mm", 0.02))
        self._sign_relative_to_tls = int(self._config.get("sign_relative_to_tls", 1))
        self._abbe_offset_mm: Dict[str, float] = dict(
            self._config.get("abbe_offset_mm", {"hy": 0.0, "hz": 0.0})
        )

        # Runtime state
        self._sequence_state: SequenceState = SequenceState.IDLE
        self._fault_state: FaultState = FaultState.NONE
        self._fault_detail: str = ""
        self._limit_acknowledged: bool = False
        self._stage_fault_acknowledged_code: int = 0

        self._latest_ifm: Optional[InterferometerSample] = None
        self._latest_env: Optional[EnvSample] = None
        self._latest_stage: Optional[StageStatus] = None
        self._ifm_sample_seq: int = 0

        # Active sequence state
        self._run_storage: Optional[RunStorage] = None
        self._active_target_id: Optional[str] = None
        self._steps_mm: List[float] = []
        self._current_step_idx: int = 0
        self._state_entered_monotonic: float = time.monotonic()
        self._homing_issued: bool = False
        self._move_issued_for_step: Optional[int] = None
        self._motion_timeout_s: float = self._move_timeout_s

        # STOP interlock: a motion command is only sent if no STOP began or ended since
        # the command was authorized (see _stop_interlock / _motion_permitted).
        self._motion_generation: int = 0
        self._stops_in_progress: int = 0

        self._settle_window: Deque[float] = deque(maxlen=self._settle_window_size)
        self._settle_last_seq: int = 0
        self._post_window: Deque[float] = deque(maxlen=self._settle_window_size)
        self._post_last_seq: int = 0

        self._current_scan_id: Optional[str] = None
        self._stage_reported_pos_mm: Optional[float] = None
        self._ifm_pre_mm: Optional[float] = None
        self._settle_sigma_measured_mm: Optional[float] = None
        self._env_pre: Optional[EnvSample] = None
        self._timestamp_pre_utc: Optional[str] = None
        self._beam_strength_min_pct: Optional[float] = None
        self._awaiting_retry: bool = False
        self._last_drift_mm: Optional[float] = None
        self._recent_steps: List[Dict[str, Any]] = []
        self._post_result: Optional[tuple] = None

        # Automatic scanning (None = manual confirmation for this run)
        self._scan_settings: Optional[ScanSettings] = None
        self._scan_requested: bool = False
        self._scan_attempt: int = 1
        self._pause_reason: str = ""

        # Time plan for automatic runs. Emergency stop, abort and faults end it.
        self._plan: Optional[RunPlan] = None
        self._plan_message: str = ""

        # Project management (each project owns its own raw/runs & raw/manual tree)
        self._project_manager = ProjectManager(Path(self._config["data_dir"]))
        default_proj = self._project_manager.ensure_default_project()
        self._active_project_id: str = str(default_proj["project_id"])

        # Zero point check (repeated reference runs); see start_homing_check()
        self._homing_check: Dict[str, Any] = {}
        self._homing_check_cancel: bool = False
        self._hc_dwell_s = float(self._config.get("homing_check_dwell_s", HOMING_CHECK_DWELL_S))
        self._hc_grace_s = float(
            self._config.get("homing_check_start_grace_s", HOMING_CHECK_START_GRACE_S)
        )

        # Manual ad-hoc measurement session state
        self._manual_storage: Optional[ManualMeasurementStorage] = None
        self._manual_measurements: List[Dict[str, Any]] = []

        # Background polling & state threads
        self._ifm_connected: bool = False
        self._ifm_ever_connected: bool = False
        self._stage_connected: bool = False
        self._last_pushed_env: Optional[tuple] = None
        self._stop_event = threading.Event()
        self._threads: List[threading.Thread] = []
        self._started = False

    def start(self) -> None:
        """Connect hardware backends and start background polling/sequence threads."""
        if self._started:
            return
        try:
            with self._stage_lock:
                self._stage.connect()
                initial_stage = self._stage.read_status()
        except HardwareError as exc:
            raise HardwareIOError(str(exc)) from exc

        initial_ifm: Optional[InterferometerSample] = None
        initial_env: Optional[EnvSample] = None
        ifm_connected = False
        try:
            with self._ifm_lock:
                self._ifm.connect()
                initial_ifm, initial_env = self._read_ifm_and_env_locked()
                update_env = getattr(self._ifm, "update_environment", None)
                if callable(update_env):
                    update_env(
                        initial_env.temp_c,
                        initial_env.pressure_hpa,
                        initial_env.rh_pct,
                    )
                    initial_ifm, initial_env = self._read_ifm_and_env_locked()
            ifm_connected = True
        except HardwareError as exc:
            _LOGGER.warning(
                "Interferometer connect failed (%s); continuing in stage-only mode",
                exc,
            )
            try:
                initial_env = self._env.read_environment()
            except Exception:
                initial_env = None

        with self._state_lock:
            self._latest_ifm = initial_ifm
            self._latest_env = initial_env
            self._latest_stage = initial_stage
            self._ifm_connected = ifm_connected
            self._ifm_ever_connected = ifm_connected
            self._stage_connected = True
            self._ifm_sample_seq = 1 if ifm_connected else 0

        self._stop_event.clear()
        self._threads = [
            threading.Thread(
                target=self._ifm_poll_loop,
                name="ifm-poll",
                daemon=True,
            ),
            threading.Thread(
                target=self._stage_poll_loop,
                name="stage-poll",
                daemon=True,
            ),
            threading.Thread(
                target=self._sequence_loop,
                name="sequence-loop",
                daemon=True,
            ),
            threading.Thread(
                target=self._plan_loop,
                name="plan-loop",
                daemon=True,
            ),
        ]
        for thread in self._threads:
            thread.start()
        self._started = True
        _LOGGER.info(
            "BridgeController started (ifm_hz=%.1f, stage_hz=%.1f)",
            self._ifm_poll_hz,
            self._stage_poll_hz,
        )

    def stop(self) -> None:
        """Stop background threads cleanly and disconnect backends."""
        if not self._started:
            return
        self._stop_event.set()
        for thread in self._threads:
            thread.join(timeout=1.5)
        self._threads = []
        self._started = False

        try:
            with self._stage_lock:
                self._stage.emergency_stop()
                self._stage.disconnect()
        except Exception as exc:  # pragma: no cover - defensive shutdown
            _LOGGER.warning("Error during stage shutdown: %s", exc)

        if self._scanner is not None:
            self._scanner.shutdown()

        try:
            with self._ifm_lock:
                self._ifm.disconnect()
        except Exception as exc:  # pragma: no cover - defensive shutdown
            _LOGGER.warning("Error during IFM shutdown: %s", exc)

    # --- Internal polling & helpers ---

    @contextmanager
    def _stop_interlock(self) -> Iterator[None]:
        """Invalidate all authorized but unsent motion commands while a STOP is handled.

        The generation changes at entry and exit, so a command authorized before or
        during the STOP is rejected. A command already being sent holds ``_stage_lock``;
        the halt telegram then follows it. Must not be entered holding ``_state_lock``.
        """
        with self._state_lock:
            self._motion_generation += 1
            self._stops_in_progress += 1
        try:
            yield
        finally:
            with self._state_lock:
                self._motion_generation += 1
                self._stops_in_progress -= 1

    def _motion_permitted(self, generation: int) -> bool:
        """Check under ``_stage_lock``, directly before sending a motion command."""
        with self._state_lock:
            return self._stops_in_progress == 0 and self._motion_generation == generation

    def _require_motion_permitted(self, generation: int) -> None:
        if not self._motion_permitted(generation):
            raise StateConflictError("Fahrbefehl verworfen: STOP wurde ausgelöst")

    def _motion_timeout_locked(
        self, distance_mm: float, speed_mm_s: Optional[float] = None
    ) -> float:
        """Return the time limit for a motion (under ``_state_lock``).

        ``move_timeout_s`` is the lower bound. Backends that know their real speed
        extend it to the expected duration + 25 % + 15 s. ``speed_mm_s=None`` = homing.
        """
        estimate = getattr(self._stage, "estimate_duration_s", None)
        if not callable(estimate):
            return self._move_timeout_s
        return max(self._move_timeout_s, 1.25 * estimate(distance_mm, speed_mm_s) + 15.0)

    def _homing_timeout_locked(self) -> float:
        """Use the known position if referenced, otherwise the full configured travel."""
        stage = self._latest_stage
        if stage is not None and stage.is_homed:
            distance_mm = abs(stage.position_mm)
        else:
            distance_mm = self._soft_max_mm - self._soft_min_mm
        return self._motion_timeout_locked(distance_mm)

    def _move_timeout_locked(self, target_mm: float) -> float:
        stage = self._latest_stage
        if stage is None:
            return self._move_timeout_s
        return self._motion_timeout_locked(
            abs(target_mm - stage.position_mm), self._default_speed_mm_s
        )

    def _read_ifm_and_env_locked(self) -> tuple:
        """Read IFM + env while holding ``self._ifm_lock`` and normalize n_air."""
        env_sample = self._env.read_environment()
        env_tuple = (env_sample.temp_c, env_sample.pressure_hpa, env_sample.rh_pct)
        update_env = getattr(self._ifm, "update_environment", None)
        if callable(update_env) and (
            self._last_pushed_env is None
            or any(abs(a - b) >= 0.005 for a, b in zip(env_tuple, self._last_pushed_env))
        ):
            update_env(env_sample.temp_c, env_sample.pressure_hpa, env_sample.rh_pct)
            self._last_pushed_env = env_tuple

        sample = self._ifm.read_sample()
        n_air = (
            env_sample.n_air
            if env_sample.n_air is not None
            else compute_refractive_index(
                env_sample.temp_c,
                env_sample.pressure_hpa,
                env_sample.rh_pct,
            )
        )
        normalized_env = EnvSample(
            timestamp_utc=env_sample.timestamp_utc,
            temp_c=env_sample.temp_c,
            pressure_hpa=env_sample.pressure_hpa,
            rh_pct=env_sample.rh_pct,
            n_air=n_air,
            source_mode=env_sample.source_mode,
        )

        if (
            not sample.is_air_compensated
            and not self._dll_returns_compensated_air
            and math.isfinite(sample.distance_mm)
        ):
            compensated_distance = apply_air_compensation(sample.distance_mm, n_air)
            normalized_ifm = InterferometerSample(
                timestamp_utc=sample.timestamp_utc,
                raw_value=sample.raw_value,
                distance_mm=compensated_distance,
                beam_strength_pct=sample.beam_strength_pct,
                is_beam_valid=sample.is_beam_valid,
                error_flags=sample.error_flags,
                is_air_compensated=True,
            )
        else:
            normalized_ifm = sample

        return normalized_ifm, normalized_env

    def _active_data_dir(self) -> Path:
        """Return storage base directory for the active project."""
        if self._active_project_id == "Standard":
            return Path(self._config["data_dir"])
        return self._project_manager.get_project_dir(self._active_project_id)

    def _is_beam_sample_ok(self, sample: InterferometerSample) -> bool:
        """Check whether beam validity flag and minimum signal threshold are satisfied."""
        return sample.is_beam_valid and sample.beam_strength_pct >= self._min_beam_strength_pct

    def _build_aborted_row_locked(
        self,
        timestamp_post_utc: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Construct an ABORTED CSV row snapshot under ``_state_lock`` if a run is active."""
        if self._run_storage is None:
            return None
        nominal = (
            self._steps_mm[self._current_step_idx]
            if 0 <= self._current_step_idx < len(self._steps_mm)
            else None
        )
        stage_pos = (
            self._stage_reported_pos_mm
            if self._stage_reported_pos_mm is not None
            else (self._latest_stage.position_mm if self._latest_stage is not None else None)
        )
        row: Dict[str, Any] = {
            "step_idx": self._current_step_idx,
            "run_id": self._run_storage.run_id,
            "target_id": self._active_target_id or "",
            "scan_id": self._current_scan_id or "",
            "nominal_pos_mm": nominal,
            "stage_reported_pos_mm": stage_pos,
            "ifm_pre_mm": self._ifm_pre_mm,
            "ifm_post_mm": None,
            "ifm_delta_drift_mm": None,
            "settle_sigma_mm": self._settle_sigma_measured_mm,
            "temp_pre_c": self._env_pre.temp_c if self._env_pre is not None else None,
            "pressure_pre_hpa": self._env_pre.pressure_hpa if self._env_pre is not None else None,
            "rh_pre_pct": self._env_pre.rh_pct if self._env_pre is not None else None,
            "n_air_pre": self._env_pre.n_air if self._env_pre is not None else None,
            "temp_post_c": None,
            "pressure_post_hpa": None,
            "rh_post_pct": None,
            "n_air_post": None,
            "beam_strength_min_pct": self._beam_strength_min_pct,
            "step_status": "ABORTED",
            "timestamp_pre_utc": self._timestamp_pre_utc or "",
            "timestamp_post_utc": timestamp_post_utc or utc_now_iso(),
        }
        return row

    def _clear_active_run_locked(self) -> None:
        """Reset per-run state fields (must be called under ``_state_lock``)."""
        self._run_storage = None
        self._active_target_id = None
        self._steps_mm = []
        self._current_step_idx = 0
        self._homing_issued = False
        self._move_issued_for_step = None
        self._settle_window.clear()
        self._post_window.clear()
        self._current_scan_id = None
        self._stage_reported_pos_mm = None
        self._ifm_pre_mm = None
        self._settle_sigma_measured_mm = None
        self._env_pre = None
        self._timestamp_pre_utc = None
        self._beam_strength_min_pct = None
        self._awaiting_retry = False
        self._last_drift_mm = None
        self._post_result = None
        self._scan_settings = None
        self._scan_requested = False
        self._scan_attempt = 1
        self._pause_reason = ""

    def _stop_scanner(self) -> None:
        """Request a scan stop without waiting; always called after the stage STOP."""
        scanner = self._scanner
        if scanner is not None:
            scanner.request_stop()

    def _restart_step_locked(self) -> None:
        """Repeat the current step from SETTLING (under ``_state_lock``)."""
        self._awaiting_retry = False
        self._current_scan_id = None
        self._ifm_pre_mm = None
        self._settle_sigma_measured_mm = None
        self._env_pre = None
        self._timestamp_pre_utc = None
        self._post_result = None
        self._scan_requested = False
        self._scan_attempt += 1
        self._pause_reason = ""
        self._settle_window.clear()
        self._settle_last_seq = self._ifm_sample_seq
        self._state_entered_monotonic = time.monotonic()
        self._sequence_state = SequenceState.SETTLING

    def _enter_post_scan_locked(self) -> None:
        self._post_window.clear()
        self._post_result = None
        self._post_last_seq = self._ifm_sample_seq
        self._awaiting_retry = False
        self._state_entered_monotonic = time.monotonic()
        self._sequence_state = SequenceState.POST_SCAN_VERIFY

    def _pause_locked(self, reason: str) -> None:
        self._pause_reason = reason
        self._state_entered_monotonic = time.monotonic()
        self._sequence_state = SequenceState.PAUSED
        _LOGGER.error("Sequence paused: %s", reason)

    def _start_scan(
        self,
        scan_name: str,
        step_idx: int,
        settings: ScanSettings,
        storage: RunStorage,
        motion_generation: int,
    ) -> None:
        assert self._scanner is not None

        def record(job: ScanJob) -> None:
            storage.append_scan(
                {
                    "step_idx": job.step_idx,
                    "scan_name": job.scan_name,
                    "scan_status": job.phase.value,
                    "standstill_confirmed": job.standstill_confirmed,
                    "remote_path": job.remote_path,
                    "local_file": job.local_file,
                    "size_bytes": job.size_bytes,
                    "sha256": job.sha256,
                    "started_utc": job.started_utc,
                    "ended_utc": job.ended_utc,
                    "detail": job.detail,
                }
            )

        try:
            started = self._scanner.start(
                scan_name=scan_name,
                step_idx=step_idx,
                settings=settings,
                target_dir=storage.scans_dir,
                permitted=lambda: self._motion_permitted(motion_generation),
                on_finished=record,
            )
            reason = "Scanstart durch STOP verworfen"
        except ScannerError as exc:
            started = False
            reason = str(exc)
        if not started:
            with self._state_lock:
                if (
                    self._sequence_state == SequenceState.READY_FOR_TLS
                    and self._current_scan_id == scan_name
                ):
                    self._pause_locked(reason)

    def _latch_fault(
        self,
        fault_state: FaultState,
        detail: str,
        stop_stage: bool = True,
    ) -> None:
        """Stop stage (if requested) and latch FAULT_LATCHED with optional ABORTED row."""
        with self._state_lock:
            if self._sequence_state == SequenceState.FAULT_LATCHED:
                # Already latched: avoid spamming emergency_stop() on every poll tick.
                return

        with self._stop_interlock():
            if stop_stage:
                try:
                    with self._stage_lock:
                        self._stage.emergency_stop()
                except Exception as exc:
                    _LOGGER.error("Stage emergency_stop failed during fault latch: %s", exc)

            aborted_row: Optional[Dict[str, Any]] = None
            storage_ref: Optional[RunStorage] = None

            with self._state_lock:
                if self._sequence_state == SequenceState.FAULT_LATCHED:
                    # Preserve the original primary fault cause once latched.
                    return
                was_active = self._sequence_state in ACTIVE_SEQUENCE_STATES
                if was_active and self._run_storage is not None:
                    storage_ref = self._run_storage
                    aborted_row = self._build_aborted_row_locked()
                    if aborted_row is not None:
                        self._recent_steps.append(aborted_row)
                        self._recent_steps = self._recent_steps[-50:]

                self._sequence_state = SequenceState.FAULT_LATCHED
                self._fault_state = fault_state
                self._fault_detail = detail
                self._end_plan_locked("Fehlersperre")
                self._clear_active_run_locked()

        self._stop_scanner()
        if storage_ref is not None and aborted_row is not None:
            storage_ref.append_step(aborted_row)
        _LOGGER.error("Fault latched (%s): %s", fault_state.value, detail)

    def _ifm_poll_loop(self) -> None:
        interval = 1.0 / max(1.0, self._ifm_poll_hz)
        reconnect_interval = 3.0
        last_reconnect_attempt = 0.0
        while not self._stop_event.is_set():
            started = time.monotonic()
            with self._state_lock:
                stage_only_wait = not self._ifm_connected and not self._ifm_ever_connected
            if stage_only_wait:
                if started - last_reconnect_attempt >= reconnect_interval:
                    last_reconnect_attempt = started
                    try:
                        with self._ifm_lock:
                            self._ifm.connect()
                            ifm_sample, env_sample = self._read_ifm_and_env_locked()
                        with self._state_lock:
                            self._ifm_connected = True
                            self._ifm_ever_connected = True
                            self._latest_ifm = ifm_sample
                            self._latest_env = env_sample
                            self._ifm_sample_seq += 1
                        _LOGGER.info(
                            "Interferometer connected dynamically; leaving stage-only mode"
                        )
                    except Exception:
                        pass
                self._stop_event.wait(min(0.5, reconnect_interval))
                continue

            try:
                with self._ifm_lock:
                    ifm_sample, env_sample = self._read_ifm_and_env_locked()
            except Exception as exc:
                with self._state_lock:
                    self._ifm_connected = False
                self._latch_fault(FaultState.COMM_ERROR, f"IFM/Env read failed: {exc}", True)
                self._stop_event.wait(interval)
                continue

            beam_lost_in_active = False
            with self._state_lock:
                self._ifm_connected = True
                self._latest_ifm = ifm_sample
                self._latest_env = env_sample
                self._ifm_sample_seq += 1

                if self._sequence_state in (
                    SequenceState.READY_FOR_TLS,
                    SequenceState.POST_SCAN_VERIFY,
                ):
                    if self._beam_strength_min_pct is None:
                        self._beam_strength_min_pct = ifm_sample.beam_strength_pct
                    else:
                        self._beam_strength_min_pct = min(
                            self._beam_strength_min_pct, ifm_sample.beam_strength_pct
                        )

                if (
                    self._sequence_state in BEAM_GUARDED_STATES
                    and not self._is_beam_sample_ok(ifm_sample)
                ):
                    beam_lost_in_active = True

            if beam_lost_in_active:
                self._latch_fault(
                    FaultState.BEAM_LOST,
                    f"Laser beam invalid or weak ({ifm_sample.beam_strength_pct:.1f}%)",
                    stop_stage=True,
                )

            elapsed = time.monotonic() - started
            if elapsed < interval:
                self._stop_event.wait(interval - elapsed)

    def _stage_poll_loop(self) -> None:
        interval = 1.0 / max(1.0, self._stage_poll_hz)
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                with self._stage_lock:
                    status = self._stage.read_status()
                    # Publish before releasing the stage lock: an older status must not
                    # overwrite the one read after a newly issued homing command.
                    with self._state_lock:
                        self._latest_stage = status
            except Exception as exc:
                with self._state_lock:
                    self._stage_connected = False
                self._latch_fault(FaultState.COMM_ERROR, f"Stage read failed: {exc}", True)
                self._stop_event.wait(interval)
                continue

            with self._state_lock:
                self._stage_connected = True

            limit_active = status.limit_min_hit or status.limit_max_hit
            if not limit_active:
                with self._state_lock:
                    self._limit_acknowledged = False
            else:
                with self._state_lock:
                    already_ack = self._limit_acknowledged
                if not already_ack:
                    self._latch_fault(
                        FaultState.LIMIT_HIT,
                        f"Hardware limit switch active "
                        f"(min={status.limit_min_hit}, max={status.limit_max_hit})",
                        stop_stage=True,
                    )
            if status.fault_code == 0:
                with self._state_lock:
                    self._stage_fault_acknowledged_code = 0
            elif not limit_active:
                with self._state_lock:
                    ack_code = self._stage_fault_acknowledged_code
                if status.fault_code != ack_code:
                    self._latch_fault(
                        FaultState.COMM_ERROR,
                        f"Stage controller fault code: {status.fault_code}",
                        stop_stage=True,
                    )

            elapsed = time.monotonic() - started
            if elapsed < interval:
                self._stop_event.wait(interval - elapsed)

    def _sequence_loop(self) -> None:
        tick = min(0.02, 0.5 / max(1.0, self._ifm_poll_hz))
        while not self._stop_event.is_set():
            try:
                self._step_sequence_machine()
            except Exception as exc:
                # The loop also carries the watchdogs and must therefore never end.
                _LOGGER.exception("Sequence step failed")
                try:
                    self._latch_fault(
                        FaultState.COMM_ERROR, f"Ablaufsteuerung: {exc}", stop_stage=True
                    )
                except Exception:
                    _LOGGER.exception("Fault record could not be written")
            self._stop_event.wait(tick)

    def _step_sequence_machine(self) -> None:
        action: Optional[str] = None
        target_mm: float = 0.0
        motion_generation = 0
        motion_timeout_s = 0.0
        post_row: Optional[Dict[str, Any]] = None
        post_storage: Optional[RunStorage] = None
        scan_request: Optional[tuple] = None

        # Scanner locks are taken before _state_lock is held (see lock order).
        scanner = self._scanner
        job = scanner.snapshot() if scanner is not None else ScanJob()
        job_overdue = scanner is not None and scanner.overdue(job)

        with self._state_lock:
            state = self._sequence_state
            if state not in ACTIVE_SEQUENCE_STATES:
                return

            motion_generation = self._motion_generation
            motion_timeout_s = self._motion_timeout_s
            now = time.monotonic()
            stage = self._latest_stage
            ifm = self._latest_ifm
            env = self._latest_env
            seq = self._ifm_sample_seq

            if state == SequenceState.HOMING:
                if now - self._state_entered_monotonic > self._motion_timeout_s:
                    action = "TIMEOUT_MOVE"
                elif (
                    self._homing_issued
                    and stage is not None
                    and stage.is_homed
                    and not stage.is_moving
                ):
                    action = "COMPLETE_HOMING"
                    target_mm = self._steps_mm[0]

            elif state == SequenceState.MOVING_TO_STEP:
                target_mm = self._steps_mm[self._current_step_idx]
                if now - self._state_entered_monotonic > self._motion_timeout_s:
                    action = "TIMEOUT_MOVE"
                elif (
                    stage is not None
                    and not stage.is_moving
                    and abs(stage.position_mm - target_mm) <= self._target_tolerance_mm
                ):
                    self._settle_window.clear()
                    self._settle_last_seq = seq
                    self._state_entered_monotonic = now
                    self._sequence_state = SequenceState.SETTLING

            elif state == SequenceState.SETTLING:
                if now - self._state_entered_monotonic > self._settle_timeout_s:
                    action = "TIMEOUT_SETTLE"
                elif ifm is not None and env is not None and seq > self._settle_last_seq:
                    self._settle_last_seq = seq
                    self._settle_window.append(ifm.distance_mm)
                    if len(self._settle_window) == self._settle_window_size:
                        sigma = self._compute_sigma(self._settle_window)
                        if sigma < self._settle_sigma_mm:
                            self._ifm_pre_mm = sum(self._settle_window) / len(self._settle_window)
                            self._settle_sigma_measured_mm = sigma
                            self._env_pre = env
                            self._timestamp_pre_utc = utc_now_iso()
                            self._beam_strength_min_pct = ifm.beam_strength_pct
                            self._stage_reported_pos_mm = (
                                stage.position_mm if stage is not None else None
                            )
                            self._state_entered_monotonic = now
                            self._sequence_state = SequenceState.READY_FOR_TLS

            elif (
                state in (SequenceState.READY_FOR_TLS, SequenceState.POST_SCAN_VERIFY)
                and self._scan_requested
                and not self._awaiting_retry
                and job.scan_name == self._current_scan_id
                and (job_overdue or job.phase in (ScanPhase.FAILED, ScanPhase.ABORTED))
            ):
                self._pause_locked(
                    "PLS antwortet nicht innerhalb des Zeitlimits – Zustand unbekannt"
                    if job_overdue
                    else job.detail
                )
                if job_overdue:
                    action = "STOP_SCANNER"

            elif state == SequenceState.READY_FOR_TLS and self._scan_settings is not None:
                if not self._scan_requested and self._run_storage is not None:
                    self._scan_requested = True
                    # Simulated scans must be recognizable in sequence.csv as well.
                    prefix = "SIM_" if scanner is not None and scanner.mode == "mock" else ""
                    self._current_scan_id = (
                        f"{prefix}{self._run_storage.run_id}_s{self._current_step_idx:03d}"
                        f"_a{self._scan_attempt}"
                    )
                    scan_request = (
                        self._current_scan_id,
                        self._current_step_idx,
                        self._scan_settings,
                        self._run_storage,
                        motion_generation,
                    )
                elif job.scan_name == self._current_scan_id and job.phase in (
                    ScanPhase.COPYING,
                    ScanPhase.DONE,
                ):
                    # Scan ended, standstill confirmed: measure now, copy in parallel.
                    self._enter_post_scan_locked()

            elif state == SequenceState.POST_SCAN_VERIFY and not self._awaiting_retry:
                if self._post_result is None:
                    if now - self._state_entered_monotonic > self._settle_timeout_s:
                        action = "TIMEOUT_SETTLE"
                    elif ifm is not None and env is not None and seq > self._post_last_seq:
                        self._post_last_seq = seq
                        self._post_window.append(ifm.distance_mm)
                        if len(self._post_window) == self._settle_window_size:
                            self._post_result = (
                                sum(self._post_window) / len(self._post_window),
                                env,
                                utc_now_iso(),
                            )
                # Automatic scans: move on only with a copied and verified file.
                scan_ready = self._scan_settings is None or (
                    job.scan_name == self._current_scan_id and job.phase == ScanPhase.DONE
                )
                if self._post_result is not None and scan_ready and ifm is not None:
                    ifm_post_mm, env_post, timestamp_post = self._post_result
                    self._post_result = None
                    ifm_pre_mm = (
                        self._ifm_pre_mm if self._ifm_pre_mm is not None else ifm_post_mm
                    )
                    drift_mm = ifm_post_mm - ifm_pre_mm
                    beam_min = (
                        self._beam_strength_min_pct
                        if self._beam_strength_min_pct is not None
                        else ifm.beam_strength_pct
                    )
                    is_invalid = abs(drift_mm) > self._max_drift_mm
                    post_storage = self._run_storage
                    post_row = {
                        "step_idx": self._current_step_idx,
                        "run_id": self._run_storage.run_id if self._run_storage else "",
                        "target_id": self._active_target_id or "",
                        "scan_id": self._current_scan_id or "",
                        "nominal_pos_mm": self._steps_mm[self._current_step_idx],
                        "stage_reported_pos_mm": (
                            self._stage_reported_pos_mm
                            if self._stage_reported_pos_mm is not None
                            else (stage.position_mm if stage is not None else None)
                        ),
                        "ifm_pre_mm": ifm_pre_mm,
                        "ifm_post_mm": ifm_post_mm,
                        "ifm_delta_drift_mm": drift_mm,
                        "settle_sigma_mm": self._settle_sigma_measured_mm,
                        "temp_pre_c": self._env_pre.temp_c if self._env_pre else None,
                        "pressure_pre_hpa": (
                            self._env_pre.pressure_hpa if self._env_pre else None
                        ),
                        "rh_pre_pct": self._env_pre.rh_pct if self._env_pre else None,
                        "n_air_pre": self._env_pre.n_air if self._env_pre else None,
                        "temp_post_c": env_post.temp_c,
                        "pressure_post_hpa": env_post.pressure_hpa,
                        "rh_post_pct": env_post.rh_pct,
                        "n_air_post": env_post.n_air,
                        "beam_strength_min_pct": beam_min,
                        "step_status": "INVALID" if is_invalid else "OK",
                        "timestamp_pre_utc": self._timestamp_pre_utc or "",
                        "timestamp_post_utc": timestamp_post,
                    }
                    self._recent_steps.append(post_row)
                    self._recent_steps = self._recent_steps[-50:]
                    self._last_drift_mm = drift_mm

                    if is_invalid:
                        self._awaiting_retry = True
                    else:
                        self._current_step_idx += 1
                        self._current_scan_id = None
                        self._scan_requested = False
                        self._scan_attempt = 1
                        self._ifm_pre_mm = None
                        self._settle_sigma_measured_mm = None
                        self._env_pre = None
                        self._timestamp_pre_utc = None
                        self._beam_strength_min_pct = None
                        self._stage_reported_pos_mm = None
                        if self._current_step_idx < len(self._steps_mm):
                            self._sequence_state = SequenceState.MOVING_TO_STEP
                            self._state_entered_monotonic = now
                            target_mm = self._steps_mm[self._current_step_idx]
                            self._motion_timeout_s = self._move_timeout_locked(target_mm)
                            action = "MOVE_NEXT"
                        else:
                            self._sequence_state = SequenceState.COMPLETED
                            self._state_entered_monotonic = now

        # Perform external storage/hardware actions outside _state_lock
        if post_storage is not None and post_row is not None:
            post_storage.append_step(post_row)

        if scan_request is not None:
            self._start_scan(*scan_request)

        if action == "STOP_SCANNER":
            self._stop_scanner()
        elif action == "TIMEOUT_MOVE":
            self._latch_fault(
                FaultState.WATCHDOG_TIMEOUT,
                f"Stage motion exceeded time limit ({motion_timeout_s:.1f} s)",
                stop_stage=True,
            )
        elif action == "TIMEOUT_SETTLE":
            self._latch_fault(
                FaultState.WATCHDOG_TIMEOUT,
                f"IFM settling exceeded settle_timeout_s ({self._settle_timeout_s:.1f} s)",
                stop_stage=True,
            )
        elif action == "COMPLETE_HOMING":
            self._complete_homing_and_move_first(target_mm, motion_generation)
        elif action == "MOVE_NEXT":
            self._issue_stage_move(target_mm, motion_generation)

    @staticmethod
    def _compute_sigma(values: Deque[float]) -> float:
        """Compute sample standard deviation (returns 0.0 for single-sample windows)."""
        import statistics

        if len(values) < 2:
            return 0.0
        return float(statistics.stdev(values))

    def _complete_homing_and_move_first(
        self, first_target_mm: float, motion_generation: int
    ) -> None:
        beam_ok = True
        try:
            with self._ifm_lock:
                sample, env_sample = self._read_ifm_and_env_locked()
                if not self._is_beam_sample_ok(sample):
                    beam_ok = False
                else:
                    self._ifm.zero()
                    sample, env_sample = self._read_ifm_and_env_locked()
        except Exception as exc:
            self._latch_fault(
                FaultState.COMM_ERROR,
                f"Failed zeroing IFM after homing: {exc}",
                True,
            )
            return

        if not beam_ok:
            self._latch_fault(
                FaultState.BEAM_LOST,
                "Laser beam lost prior to post-homing interferometer zeroing",
                stop_stage=True,
            )
            return

        with self._state_lock:
            if self._sequence_state != SequenceState.HOMING:
                return
            self._latest_ifm = sample
            self._latest_env = env_sample
            self._ifm_sample_seq += 1
            self._settle_window.clear()
            self._settle_last_seq = self._ifm_sample_seq
            self._sequence_state = SequenceState.MOVING_TO_STEP
            self._state_entered_monotonic = time.monotonic()
            self._motion_timeout_s = self._move_timeout_locked(first_target_mm)

        self._issue_stage_move(first_target_mm, motion_generation)

    def _issue_stage_move(self, target_mm: float, motion_generation: int) -> None:
        try:
            with self._stage_lock:
                if not self._motion_permitted(motion_generation):
                    _LOGGER.warning("Sequence move to %.3f mm discarded after STOP", target_mm)
                    return
                self._stage.move_absolute(target_mm, self._default_speed_mm_s)
                stage_status = self._stage.read_status()
        except Exception as exc:
            self._latch_fault(FaultState.COMM_ERROR, f"Stage move_absolute failed: {exc}", True)
            return

        with self._state_lock:
            self._latest_stage = stage_status

    # --- Public command API ---

    def get_status(self) -> Dict[str, Any]:
        """Return thread-safe snapshot of controller, telemetry, and recent step records."""
        runner = self._scanner
        scanner = runner.to_dict() if runner is not None else {"mode": "manual"}
        with self._state_lock:
            scanner["automatic_run"] = self._scan_settings is not None
            return {
                "scanner": scanner,
                "pause_reason": self._pause_reason,
                "plan": self._plan.to_dict() if self._plan is not None else None,
                "plan_message": self._plan_message,
                "sequence_state": self._sequence_state.value,
                "fault_state": self._fault_state.value,
                "fault_detail": self._fault_detail,
                "active_run_id": self._run_storage.run_id if self._run_storage else None,
                "current_step_idx": self._current_step_idx,
                "total_steps": len(self._steps_mm),
                "current_target_mm": (
                    self._steps_mm[self._current_step_idx]
                    if 0 <= self._current_step_idx < len(self._steps_mm)
                    else None
                ),
                "awaiting_retry": self._awaiting_retry,
                "last_drift_mm": self._last_drift_mm,
                "ifm_connected": self._ifm_connected,
                "stage_connected": self._stage_connected,
                "soft_limits_mm": [self._soft_min_mm, self._soft_max_mm],
                "pillars_mm": list(PILLARS_MM),
                "pls_pillar": self._pls_pillar,
                "ifm": self._latest_ifm.to_dict() if self._latest_ifm is not None else None,
                "env": self._latest_env.to_dict() if self._latest_env is not None else None,
                "stage": self._latest_stage.to_dict() if self._latest_stage is not None else None,
                "recent_steps": list(self._recent_steps),
                "manual_measurements": list(self._manual_measurements),
                "homing_check": (
                    dict(self._homing_check, rows=list(self._homing_check.get("rows", [])))
                    if self._homing_check
                    else None
                ),
                "manual_csv_path": (
                    str(self._manual_storage.csv_path) if self._manual_storage else None
                ),
                "active_project_id": self._active_project_id,
                "active_project_path": str(self._active_data_dir()),
                "projects": self._project_manager.list_projects(),
                "project_artifacts": self._project_manager.list_artifacts(self._active_data_dir()),
            }

    def emergency_stop(self, detail: str = "Operator ESTOP triggered") -> Dict[str, Any]:
        """Priority software STOP bypassing IFM lock and latching ESTOP_TRIGGERED."""
        with self._stop_interlock():
            try:
                with self._stage_lock:
                    self._stage.emergency_stop()
                    stage_status = self._stage.read_status()
            except Exception as exc:
                _LOGGER.error("Stage emergency_stop error: %s", exc)
                stage_status = None

            aborted_row: Optional[Dict[str, Any]] = None
            storage_ref: Optional[RunStorage] = None

            with self._state_lock:
                if stage_status is not None:
                    self._latest_stage = stage_status
                if self._sequence_state in ACTIVE_SEQUENCE_STATES and self._run_storage is not None:
                    storage_ref = self._run_storage
                    aborted_row = self._build_aborted_row_locked()
                    if aborted_row is not None:
                        self._recent_steps.append(aborted_row)
                        self._recent_steps = self._recent_steps[-50:]
                self._sequence_state = SequenceState.FAULT_LATCHED
                self._fault_state = FaultState.ESTOP_TRIGGERED
                self._fault_detail = detail
                self._end_plan_locked("STOP")
                self._clear_active_run_locked()

        self._stop_scanner()
        if storage_ref is not None and aborted_row is not None:
            storage_ref.append_step(aborted_row)

        _LOGGER.warning("ESTOP executed: %s", detail)
        return self.get_status()

    def acknowledge_fault(self) -> Dict[str, Any]:
        """Clear FAULT_LATCHED, return to IDLE, and clear Phytron initiator/status."""
        with self._state_lock:
            if self._sequence_state != SequenceState.FAULT_LATCHED:
                raise StateConflictError("No latched fault to acknowledge")
            was_limit_fault = self._fault_state == FaultState.LIMIT_HIT
            latest_fault_code = (
                self._latest_stage.fault_code if self._latest_stage is not None else 0
            )
            self._sequence_state = SequenceState.IDLE
            self._fault_state = FaultState.NONE
            self._fault_detail = ""
            if was_limit_fault:
                self._limit_acknowledged = True
            if latest_fault_code != 0:
                self._stage_fault_acknowledged_code = latest_fault_code
            self._clear_active_run_locked()

        if (was_limit_fault or latest_fault_code != 0) and hasattr(self._stage, "clear_initiator"):
            try:
                with self._stage_lock:
                    self._stage.clear_initiator()  # type: ignore[attr-defined]
            except Exception as exc:
                _LOGGER.warning("clear_initiator() during fault acknowledge failed: %s", exc)

        return self.get_status()

    def zero_interferometer(self) -> Dict[str, Any]:
        """Zero the interferometer in IDLE; latches BEAM_LOST if beam is currently invalid."""
        with self._state_lock:
            if not self._ifm_connected:
                raise StateConflictError(
                    "Interferometer ist nicht verbunden (Nur-Motor-Modus aktiv)"
                )
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    f"Cannot zero interferometer in state {self._sequence_state.value}"
                )

        beam_lost = False
        try:
            with self._ifm_lock:
                sample, env_sample = self._read_ifm_and_env_locked()
                # Allow zeroing (E1735A_ResetDevice) when beam strength is back above
                # threshold even if the card still holds a latched beam-loss error code.
                can_zero = sample.beam_strength_pct >= self._min_beam_strength_pct and (
                    sample.is_beam_valid or sample.error_flags != 0
                )
                if not can_zero:
                    beam_lost = True
                else:
                    self._ifm.zero()
                    sample, env_sample = self._read_ifm_and_env_locked()
        except HardwareError as exc:
            self._latch_fault(FaultState.COMM_ERROR, f"IFM zero failed: {exc}", stop_stage=False)
            raise HardwareIOError(str(exc)) from exc

        if beam_lost:
            with self._state_lock:
                self._latest_ifm = sample
                self._latest_env = env_sample
                self._ifm_sample_seq += 1
            self._latch_fault(
                FaultState.BEAM_LOST,
                "Cannot zero interferometer: beam invalid or below threshold",
                stop_stage=False,
            )
            raise StateConflictError(
                "Interferometer zero blocked: beam lost (FAULT_LATCHED)"
            )

        with self._state_lock:
            self._latest_ifm = sample
            self._latest_env = env_sample
            self._ifm_sample_seq += 1
        return self.get_status()

    def home_stage(self) -> Dict[str, Any]:
        """Execute manual stage homing in IDLE (allowed even if laser beam is interrupted)."""
        with self._state_lock:
            motion_generation = self._motion_generation
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    f"Cannot home stage in state {self._sequence_state.value}"
                )

        try:
            with self._stage_lock:
                self._require_motion_permitted(motion_generation)
                self._stage.home()
                stage_status = self._stage.read_status()
        except HardwareError as exc:
            self._latch_fault(FaultState.COMM_ERROR, f"Stage home failed: {exc}", stop_stage=False)
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_stage = stage_status
        return self.get_status()

    def move_stage(
        self,
        target_mm: float,
        speed_mm_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Move stage manually to target_mm inside soft_limits_mm (allowed without beam)."""
        target = self._validate_finite_float(target_mm, "target_mm")
        speed = self._validate_speed(speed_mm_s)
        self._validate_soft_limit(target)

        with self._state_lock:
            motion_generation = self._motion_generation
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    f"Cannot move stage manually in state {self._sequence_state.value}"
                )

        try:
            with self._stage_lock:
                self._require_motion_permitted(motion_generation)
                self._stage.move_absolute(target, speed)
                stage_status = self._stage.read_status()
        except HardwareError as exc:
            self._latch_fault(FaultState.COMM_ERROR, f"Stage move failed: {exc}", stop_stage=False)
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_stage = stage_status
        return self.get_status()

    def jog_stage(
        self,
        delta_mm: float,
        speed_mm_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Jog stage manually by delta_mm inside soft_limits_mm (allowed without beam)."""
        delta = self._validate_finite_float(delta_mm, "delta_mm")
        speed = self._validate_speed(speed_mm_s)

        with self._state_lock:
            motion_generation = self._motion_generation
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    f"Cannot jog stage manually in state {self._sequence_state.value}"
                )

        try:
            with self._stage_lock:
                current_status = self._stage.read_status()
                projected_target = current_status.position_mm + delta
                self._validate_soft_limit(projected_target)
                self._require_motion_permitted(motion_generation)
                self._stage.jog(delta, speed)
                stage_status = self._stage.read_status()
        except ValidationError:
            raise
        except HardwareError as exc:
            self._latch_fault(FaultState.COMM_ERROR, f"Stage jog failed: {exc}", stop_stage=False)
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_stage = stage_status
        return self.get_status()

    def _validate_run_request(
        self,
        target_color: str,
        operator: str,
        checklist_confirmed: bool,
        steps_mm: Optional[List[float]] = None,
        auto_scan: bool = False,
        scan_settings: Optional[Dict[str, Any]] = None,
        scan_repetitions: int = 1,
        cables_confirmed: bool = False,
    ) -> Tuple[List[float], Optional[ScanSettings]]:
        """Return the steps (repetitions expanded) and scan settings (None = manual)."""
        if checklist_confirmed is not True:
            raise ValidationError("Pre-run safety checklist must be explicitly confirmed")
        if not isinstance(target_color, str) or target_color not in VALID_TARGET_COLORS:
            raise ValidationError(
                f"target_color must be one of {VALID_TARGET_COLORS}, got {target_color!r}"
            )
        if not isinstance(operator, str) or not operator.strip():
            raise ValidationError("operator must be a non-empty string")

        raw_steps = steps_mm if steps_mm is not None else list(self._config["default_steps_mm"])
        if not isinstance(raw_steps, list) or len(raw_steps) == 0:
            raise ValidationError("steps_mm must be a non-empty list of target positions in mm")

        validated_steps: List[float] = []
        for idx, val in enumerate(raw_steps):
            step_val = self._validate_finite_float(val, f"steps_mm[{idx}]")
            self._validate_soft_limit(step_val)
            # The PLS stands opposite the interferometer: positive positions approach it.
            pls_dist = (
                PILLARS_MM[-1]
                - PILLARS_MM[self._pls_pillar - 1]
                + self._p9_to_stage_zero_mm
                - step_val
            )
            if pls_dist < self._min_tls_distance_mm:
                raise ValidationError(
                    f"Position {step_val:.0f} mm: Abstand zum PLS auf P{self._pls_pillar} "
                    f"wäre {pls_dist:.0f} mm, "
                    f"Mindestabstand ist {self._min_tls_distance_mm:.0f} mm"
                )
            validated_steps.append(step_val)

        settings: Optional[ScanSettings] = None
        if auto_scan:
            if self._scanner is None:
                raise ValidationError("Automatischer Scan: PLS ist auf 'Manuell' eingestellt")
            if cables_confirmed is not True:
                raise ValidationError("Kabel am drehenden Scankopf müssen bestätigt werden")
            if (
                isinstance(scan_repetitions, bool)
                or not isinstance(scan_repetitions, int)
                or not 1 <= scan_repetitions <= MAX_SCAN_REPETITIONS
            ):
                raise ValidationError(f"Scans je Position: 1 bis {MAX_SCAN_REPETITIONS}")
            try:
                settings = ScanSettings.from_payload(scan_settings)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            # Each repetition is a separate step: the evaluation keeps one row per step_idx.
            validated_steps = [s for s in validated_steps for _ in range(scan_repetitions)]
        return validated_steps, settings

    def start_sequence(
        self,
        target_color: str,
        operator: str,
        checklist_confirmed: bool,
        target_id: Optional[str] = None,
        calibration_ref_id: Optional[str] = None,
        steps_mm: Optional[List[float]] = None,
        auto_scan: bool = False,
        scan_settings: Optional[Dict[str, Any]] = None,
        scan_repetitions: int = 1,
        cables_confirmed: bool = False,
        plan: Optional[RunPlan] = None,
    ) -> Dict[str, Any]:
        """Validate safety checklist & limits, create non-overwritable run, and start HOMING.

        ``plan`` is set only by the time plan; the run is refused if that plan has ended.
        """
        validated_steps, settings = self._validate_run_request(
            target_color=target_color,
            operator=operator,
            checklist_confirmed=checklist_confirmed,
            steps_mm=steps_mm,
            auto_scan=auto_scan,
            scan_settings=scan_settings,
            scan_repetitions=scan_repetitions,
            cables_confirmed=cables_confirmed,
        )

        with self._state_lock:
            motion_generation = self._motion_generation
            if not self._ifm_connected:
                raise StateConflictError(
                    "Interferometer ist nicht verbunden (Nur-Motor-Modus aktiv)"
                )
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    f"Cannot start sequence in state {self._sequence_state.value}"
                )
            if self._plan is not plan:
                raise StateConflictError("Zuerst den laufenden Zeitplan beenden")

        try:
            with self._ifm_lock:
                sample, env_sample = self._read_ifm_and_env_locked()
        except HardwareError as exc:
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_ifm = sample
            self._latest_env = env_sample
            self._ifm_sample_seq += 1

        if not self._is_beam_sample_ok(sample):
            raise StateConflictError(
                "Cannot start measurement sequence: interferometer beam is invalid or too weak"
            )

        scanner_metadata: Optional[Dict[str, Any]] = None
        if settings is not None:
            scanner = self._scanner
            if scanner is None:
                raise StateConflictError("PLS ist auf 'Manuell' eingestellt")
            try:
                scanner.require_ready(settings)
            except ScannerError as exc:
                raise StateConflictError(str(exc)) from exc
            scanner_metadata = {
                "mode": scanner.mode,
                "device": scanner.to_dict()["info"],
                "settings": asdict(settings),
                "repetitions": scan_repetitions,
                "cables_confirmed_utc": plan.cables_confirmed_utc if plan else utc_now_iso(),
            }
            if plan is not None:
                scanner_metadata["plan"] = plan.to_dict()

        try:
            storage = RunStorage.create_run(
                data_dir=self._active_data_dir(),
                os_path=str(self._config.get("os_path", "mock")),
                target_color=target_color,
                operator=operator,
                sign_relative_to_tls=self._sign_relative_to_tls,
                abbe_offset_mm=self._abbe_offset_mm,
                target_id=target_id,
                calibration_ref_id=calibration_ref_id,
                scanner_metadata=scanner_metadata,
                pls_pillar=f"P{self._pls_pillar}",
            )
        except FileExistsError as exc:
            raise StateConflictError(f"Run directory already exists: {exc}") from exc

        resolved_target_id = (
            target_id.strip() if isinstance(target_id, str) and target_id.strip() else target_color
        )

        with self._state_lock:
            # A STOP or fault during the preparation above must not be overwritten.
            if (
                self._sequence_state != SequenceState.IDLE
                or self._fault_state != FaultState.NONE
                or self._stops_in_progress != 0
                or self._motion_generation != motion_generation
                or self._plan is not plan
            ):
                raise StateConflictError("Messreihe nicht gestartet: STOP oder Fehler beim Start")
            self._run_storage = storage
            self._active_target_id = resolved_target_id
            self._steps_mm = validated_steps
            self._current_step_idx = 0
            self._recent_steps = []
            self._awaiting_retry = False
            self._last_drift_mm = None
            self._scan_settings = settings
            self._scan_requested = False
            self._scan_attempt = 1
            self._homing_issued = False
            self._motion_timeout_s = self._homing_timeout_locked()
            self._sequence_state = SequenceState.HOMING
            self._state_entered_monotonic = time.monotonic()

        try:
            with self._stage_lock:
                self._require_motion_permitted(motion_generation)
                self._stage.home()
                stage_status = self._stage.read_status()
                with self._state_lock:
                    self._latest_stage = stage_status
                    # Only now may the state machine evaluate is_homed; before this the
                    # status could still stem from the previous reference run.
                    self._homing_issued = self._sequence_state == SequenceState.HOMING
        except HardwareError as exc:
            self._latch_fault(
                FaultState.COMM_ERROR,
                f"Stage home failed at sequence start: {exc}",
                stop_stage=True,
            )
            raise HardwareIOError(str(exc)) from exc

        return self.get_status()

    # --- Time plan ---

    def plan_sequence(
        self, start_ts: Any, interval_min: Any, duration_min: Any, request: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Plan automatic runs; ``request`` holds the arguments of :meth:`start_sequence`."""
        start = self._validate_finite_float(start_ts, "Startzeit")
        interval_s = 60.0 * self._validate_finite_float(interval_min, "Intervall")
        duration_s = 60.0 * self._validate_finite_float(duration_min, "Gesamtdauer")
        now = time.time()
        if not now < start <= now + MAX_PLAN_SPAN_S:
            raise ValidationError("Der Start muss in der Zukunft liegen, höchstens 30 Tage voraus")
        if interval_s != 0.0:
            if interval_s < 60.0:
                raise ValidationError("Intervall: mindestens 1 Minute")
            if not interval_s <= duration_s <= MAX_PLAN_SPAN_S:
                raise ValidationError("Gesamtdauer: mindestens ein Intervall, höchstens 30 Tage")
        if request.get("auto_scan") is not True:
            raise ValidationError("Ein Zeitplan braucht automatische Scans („Automatik“)")
        _, settings = self._validate_run_request(
            **{k: v for k, v in request.items() if k not in ("target_id", "calibration_ref_id")}
        )
        scanner = self._scanner
        if scanner is None:
            raise StateConflictError("PLS ist auf 'Manuell' eingestellt")
        try:
            scanner.require_ready(settings)
        except ScannerError as exc:
            raise StateConflictError(str(exc)) from exc

        plan = RunPlan(
            request=dict(request),
            cables_confirmed_utc=utc_now_iso(),
            start_ts=start,
            interval_s=interval_s,
            next_ts=start,
            total=math.ceil(duration_s / interval_s - 1e-9) if interval_s else 1,
        )
        with self._state_lock:
            if self._plan is not None:
                raise StateConflictError("Zuerst den laufenden Zeitplan beenden")
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError("Planen ist nur im Zustand „Bereit“ möglich")
            if self._scanner is not scanner:
                raise StateConflictError("PLS-Modus wurde gerade geändert")
            self._plan = plan
            self._plan_message = ""
        _LOGGER.info("Time plan set: %d run(s), interval %.0f s", plan.total, interval_s)
        return self.get_status()

    def cancel_plan(self) -> Dict[str, Any]:
        """End the time plan. A run that is already active continues."""
        with self._state_lock:
            if self._plan is None:
                raise StateConflictError("Es ist kein Zeitplan aktiv")
            self._end_plan_locked("von Hand beendet")
        return self.get_status()

    def _end_plan_locked(self, reason: str) -> None:
        plan = self._plan
        if plan is None:
            return
        self._plan = None
        self._plan_message = (
            f"Zeitplan beendet ({reason}): {plan.started} von {plan.total} Messreihen gestartet"
            + (f", {plan.skipped} ausgelassen" if plan.skipped else "")
        )
        _LOGGER.info("%s", self._plan_message)

    def _advance_plan_locked(self, plan: RunPlan) -> None:
        done = plan.started + plan.skipped
        if done >= plan.total:
            self._end_plan_locked("letzter Termin erreicht")
        else:
            plan.next_ts = plan.start_ts + done * plan.interval_s

    def _plan_loop(self) -> None:
        while not self._stop_event.wait(0.1):
            try:
                self._step_plan()
            except Exception:
                _LOGGER.exception("Time plan failed")
                with self._state_lock:
                    self._end_plan_locked("interner Fehler")

    def _step_plan(self) -> None:
        with self._state_lock:
            plan = self._plan
            if plan is None or time.time() < plan.next_ts:
                return
            state = self._sequence_state
            if state in ACTIVE_SEQUENCE_STATES or time.time() > plan.next_ts + MAX_PLAN_DELAY_S:
                _LOGGER.warning("Planned run skipped (state %s)", state.value)
                plan.skipped += 1
                self._advance_plan_locked(plan)
                return
        try:
            if state == SequenceState.COMPLETED:
                self.reset_sequence()
            self.start_sequence(**plan.request, plan=plan)
        except (ValidationError, StateConflictError, HardwareIOError) as exc:
            with self._state_lock:
                if self._plan is plan:
                    self._end_plan_locked(f"Start nicht möglich: {exc}")
            return
        with self._state_lock:
            if self._plan is plan:
                plan.started += 1
                self._advance_plan_locked(plan)

    def _require_no_plan_locked(self) -> None:
        if self._plan is not None:
            raise StateConflictError("Während eines Zeitplans nicht möglich")

    def confirm_scan(self, scan_id: str) -> Dict[str, Any]:
        """Confirm completed manual TLS scan in READY_FOR_TLS and verify post-scan stability."""
        if not isinstance(scan_id, str) or not scan_id.strip():
            raise ValidationError("scan_id must be a non-empty string")

        with self._state_lock:
            if self._sequence_state != SequenceState.READY_FOR_TLS:
                raise StateConflictError(
                    f"confirm-scan requires READY_FOR_TLS, got {self._sequence_state.value}"
                )
            if self._scan_settings is not None:
                raise StateConflictError("Automatischer Scan: keine manuelle Bestätigung möglich")
            self._current_scan_id = scan_id.strip()
            self._enter_post_scan_locked()

        return self.get_status()

    def retry_step(self) -> Dict[str, Any]:
        """Retry current step after an INVALID drift check, returning to SETTLING."""
        with self._state_lock:
            if self._sequence_state != SequenceState.POST_SCAN_VERIFY or not self._awaiting_retry:
                raise StateConflictError(
                    "retry-step is only permitted in POST_SCAN_VERIFY after an INVALID drift check"
                )
            self._restart_step_locked()

        return self.get_status()

    def resume_sequence(self, cables_confirmed: bool) -> Dict[str, Any]:
        """Repeat the current step after a scanner pause; needs a new cable confirmation."""
        if cables_confirmed is not True:
            raise ValidationError("Kabel am drehenden Scankopf müssen erneut bestätigt werden")
        with self._state_lock:
            if self._sequence_state != SequenceState.PAUSED:
                raise StateConflictError("Fortsetzen ist nur nach einer Pause möglich")
            settings = self._scan_settings
        assert self._scanner is not None
        try:
            self._scanner.require_ready(settings)
        except ScannerError as exc:
            raise StateConflictError(str(exc)) from exc
        with self._state_lock:
            if self._sequence_state != SequenceState.PAUSED:
                raise StateConflictError("Messreihe wurde inzwischen beendet")
            self._restart_step_locked()
        _LOGGER.info("Sequence resumed after operator confirmation")
        return self.get_status()

    def connect_scanner(self) -> Dict[str, Any]:
        """Connect the scanner in IDLE or while the run is paused."""
        return self._scanner_command("connect")

    def disconnect_scanner(self) -> Dict[str, Any]:
        """Disconnect the scanner in IDLE or while the run is paused."""
        return self._scanner_command("disconnect")

    @staticmethod
    def validate_pillar(value: Any) -> int:
        """Return the pillar number 1..9 the PLS stands on."""
        is_int = isinstance(value, int) and not isinstance(value, bool)
        if not is_int or not 1 <= value <= len(PILLARS_MM):
            raise ValidationError(f"Standort des PLS: Pfeiler 1 bis {len(PILLARS_MM)}")
        return value

    def set_pls_pillar(self, pillar: int) -> None:
        """Set the pillar the PLS stands on; only without run and time plan."""
        pillar = self.validate_pillar(pillar)
        with self._state_lock:
            if self._sequence_state != SequenceState.IDLE or self._plan is not None:
                raise StateConflictError("Standort nur ohne Messreihe und Zeitplan änderbar")
            self._pls_pillar = pillar
            # Rejects a run whose distances were checked for the previous pillar.
            self._motion_generation += 1

    def replace_scanner(self, scanner: Optional[ScanRunner]) -> None:
        """Swap the PLS in IDLE without touching stage and interferometer."""
        with self._state_lock:
            if self._sequence_state != SequenceState.IDLE or self._plan is not None:
                raise StateConflictError("PLS-Modus nur ohne Messreihe und Zeitplan änderbar")
            previous, self._scanner = self._scanner, scanner
            # Rejects a run or head rotation that was authorized with the previous PLS.
            self._motion_generation += 1
        if previous is not None:
            previous.shutdown()

    def control_scanner_head(self, action: str, angle_deg: Any = None) -> Dict[str, Any]:
        """Align the scan head by hand: initialize, move, hold or release."""
        scanner = self._scanner
        if scanner is None:
            raise StateConflictError("PLS ist auf 'Manuell' eingestellt")
        angle = self._validate_finite_float(angle_deg, "angle_deg") if action == "move" else None
        with self._state_lock:
            if (
                self._sequence_state not in (SequenceState.IDLE, SequenceState.COMPLETED)
                or self._fault_state != FaultState.NONE
            ):
                raise StateConflictError("Ausrichten ist nur ohne laufende Messreihe möglich")
            generation = self._motion_generation
        try:
            scanner.start_head_action(
                action, angle, lambda: self._motion_permitted(generation)
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        except ScannerError as exc:
            raise StateConflictError(str(exc)) from exc
        return self.get_status()

    def stop_scanner_head(self) -> Dict[str, Any]:
        """Stop a manual head rotation. Scans of a run are ended with the run instead."""
        scanner = self._scanner
        if scanner is not None:
            scanner.request_head_stop()
        return self.get_status()

    def _scanner_command(self, name: str) -> Dict[str, Any]:
        scanner = self._scanner
        if scanner is None:
            raise StateConflictError("PLS ist auf 'Manuell' eingestellt")
        with self._state_lock:
            state = self._sequence_state
            if state in ACTIVE_SEQUENCE_STATES and state != SequenceState.PAUSED:
                raise StateConflictError("Während einer laufenden Messreihe nicht möglich")
        try:
            getattr(scanner, name)()
        except ScannerError as exc:
            raise HardwareIOError(str(exc)) from exc
        return self.get_status()

    def abort_sequence(self) -> Dict[str, Any]:
        """Abort active measurement run, stop motor, log ABORTED row, and return to IDLE."""
        with self._state_lock:
            homing_check = self._sequence_state == SequenceState.HOMING_CHECK
        if homing_check:
            return self.stop_homing_check()
        with self._state_lock:
            if self._sequence_state not in ACTIVE_SEQUENCE_STATES:
                raise StateConflictError(
                    f"No active sequence to abort in state {self._sequence_state.value}"
                )
            self._end_plan_locked("Messreihe abgebrochen")

        with self._stop_interlock():
            try:
                with self._stage_lock:
                    self._stage.emergency_stop()
                    stage_status = self._stage.read_status()
            except Exception as exc:
                _LOGGER.warning("Stage stop error during abort: %s", exc)
                stage_status = None

            aborted_row: Optional[Dict[str, Any]] = None
            storage_ref: Optional[RunStorage] = None

            with self._state_lock:
                if stage_status is not None:
                    self._latest_stage = stage_status
                if self._sequence_state in ACTIVE_SEQUENCE_STATES and self._run_storage is not None:
                    storage_ref = self._run_storage
                    aborted_row = self._build_aborted_row_locked()
                    if aborted_row is not None:
                        self._recent_steps.append(aborted_row)
                        self._recent_steps = self._recent_steps[-50:]
                self._sequence_state = SequenceState.IDLE
                self._clear_active_run_locked()

        self._stop_scanner()
        if storage_ref is not None and aborted_row is not None:
            storage_ref.append_step(aborted_row)

        return self.get_status()

    def reset_sequence(self) -> Dict[str, Any]:
        """Reset COMPLETED sequence back to IDLE so a new run/target board can start."""
        with self._state_lock:
            if self._sequence_state != SequenceState.COMPLETED:
                raise StateConflictError(
                    f"reset requires COMPLETED state, current state is {self._sequence_state.value}"
                )
            self._sequence_state = SequenceState.IDLE
            self._clear_active_run_locked()
        return self.get_status()

    def set_environment(
        self,
        temp_c: Any,
        pressure_hpa: Any,
        rh_pct: Any,
    ) -> Dict[str, Any]:
        """Update ambient T, p, RH in environment backend and push to E1735A DLL."""
        t_val = self._validate_finite_float(temp_c, "temp_c")
        p_val = self._validate_finite_float(pressure_hpa, "pressure_hpa")
        rh_val = self._validate_finite_float(rh_pct, "rh_pct")
        if not (0.0 <= t_val <= 40.0):
            raise ValidationError("temp_c must be between 0.0 and 40.0 deg C")
        if not (700.0 <= p_val <= 1100.0):
            raise ValidationError("pressure_hpa must be between 700.0 and 1100.0 hPa")
        if not (0.0 <= rh_val <= 100.0):
            raise ValidationError("rh_pct must be between 0.0 and 100.0 %")

        with self._state_lock:
            ifm_connected = self._ifm_connected

        try:
            with self._ifm_lock:
                env_setter = getattr(self._env, "set_environment", None)
                if callable(env_setter):
                    env_setter(t_val, p_val, rh_val)
                if ifm_connected:
                    ifm_updater = getattr(self._ifm, "update_environment", None)
                    if callable(ifm_updater):
                        ifm_updater(t_val, p_val, rh_val)
                    ifm_sample, env_sample = self._read_ifm_and_env_locked()
                else:
                    ifm_sample = None
                    env_sample = self._env.read_environment()
        except HardwareError as exc:
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            if ifm_sample is not None:
                self._latest_ifm = ifm_sample
                self._ifm_sample_seq += 1
            self._latest_env = env_sample

        _LOGGER.info(
            "Updated ambient environment: T=%.2f C, p=%.2f hPa, RH=%.1f %%, n_air=%.8f",
            env_sample.temp_c,
            env_sample.pressure_hpa,
            env_sample.rh_pct,
            env_sample.n_air or 0.0,
        )
        return self.get_status()

    def clear_initiator(self) -> Dict[str, Any]:
        """Send ClearInitiator (0CI?) to the stage controller (allowed in IDLE or FAULT_LATCHED)."""
        with self._state_lock:
            if self._sequence_state not in (SequenceState.IDLE, SequenceState.FAULT_LATCHED):
                raise StateConflictError(
                    "clear_initiator is only permitted in IDLE or FAULT_LATCHED, "
                    f"current state is {self._sequence_state.value}"
                )

        try:
            with self._stage_lock:
                clear_fn = getattr(self._stage, "clear_initiator", None)
                if callable(clear_fn):
                    clear_fn()
                stage_status = self._stage.read_status()
        except HardwareError as exc:
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_stage = stage_status

        _LOGGER.info("Stage ClearInitiator (0CI) executed")
        return self.get_status()

    def freerun_stage(self, direction: str, fast: bool = False) -> Dict[str, Any]:
        """Start manual continuous freerun in IDLE at the configured slow or fast speed."""
        if direction not in ("+", "-"):
            raise ValidationError("direction must be '+' or '-'")
        with self._state_lock:
            motion_generation = self._motion_generation
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    "Manual freerun is only permitted in IDLE without active fault, "
                    f"current state is {self._sequence_state.value}"
                )

        speed_mm_s = self._freerun_fast_mm_s if fast else self._freerun_slow_mm_s
        try:
            with self._stage_lock:
                freerun_fn = getattr(self._stage, "freerun", None)
                if not callable(freerun_fn):
                    raise HardwareError("Stage backend does not support freerun")
                self._require_motion_permitted(motion_generation)
                freerun_fn(direction, speed_mm_s)
                stage_status = self._stage.read_status()
        except HardwareError as exc:
            raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_stage = stage_status

        _LOGGER.info("Manual freerun started (dir=%s, %.1f mm/s)", direction, speed_mm_s)
        return self.get_status()

    def stop_stage(self) -> Dict[str, Any]:
        """Halt manual stage motion without latching FAULT_LATCHED (normal Stop button).

        During an automatic run it also ends the run. Otherwise the run would drive on by
        itself after the current scan, although the operator pressed STOP.
        """
        with self._state_lock:
            automatic_run = (
                self._scan_settings is not None and self._sequence_state in ACTIVE_SEQUENCE_STATES
            )
        if automatic_run:
            try:
                return self.abort_sequence()
            except StateConflictError:
                pass  # run ended meanwhile: plain stage stop below

        with self._stop_interlock():
            try:
                with self._stage_lock:
                    stop_fn = getattr(self._stage, "stop_motion", None)
                    if callable(stop_fn):
                        stop_fn()
                    else:
                        self._stage.emergency_stop()
                    stage_status = self._stage.read_status()
            except HardwareError as exc:
                raise HardwareIOError(str(exc)) from exc

        with self._state_lock:
            self._latest_stage = stage_status

        _LOGGER.info("Manual stage stop executed")
        return self.get_status()

    def record_manual_measurement(self, label: str = "") -> Dict[str, Any]:
        """Take an immediate single-point snapshot (IFM + Stage + Env) and log to CSV."""
        with self._state_lock:
            if not self._ifm_connected:
                raise StateConflictError(
                    "Interferometer ist nicht verbunden (Nur-Motor-Modus aktiv)"
                )
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    "Manual measurement is only permitted in IDLE without active fault, "
                    f"current state is {self._sequence_state.value}"
                )

        try:
            with self._ifm_lock:
                ifm_sample, env_sample = self._read_ifm_and_env_locked()
            with self._stage_lock:
                stage_status = self._stage.read_status()
        except HardwareError as exc:
            raise HardwareIOError(str(exc)) from exc

        if not self._is_beam_sample_ok(ifm_sample):
            raise StateConflictError(
                "Cannot record manual measurement: laser beam invalid or below threshold"
            )

        with self._state_lock:
            self._latest_ifm = ifm_sample
            self._latest_env = env_sample
            self._latest_stage = stage_status
            self._ifm_sample_seq += 1

            if self._manual_storage is None:
                self._manual_storage = ManualMeasurementStorage.create(self._active_data_dir())
            storage_ref = self._manual_storage
            idx = len(self._manual_measurements) + 1
            clean_label = str(label).strip() if label is not None else ""
            if not clean_label:
                clean_label = f"M{idx:03d}"

            row: Dict[str, Any] = {
                "point_idx": idx,
                "label": clean_label,
                "timestamp_utc": ifm_sample.timestamp_utc,
                "stage_pos_mm": stage_status.position_mm,
                "ifm_distance_mm": ifm_sample.distance_mm,
                "beam_strength_pct": ifm_sample.beam_strength_pct,
                "is_beam_valid": ifm_sample.is_beam_valid,
                "temp_c": env_sample.temp_c,
                "pressure_hpa": env_sample.pressure_hpa,
                "rh_pct": env_sample.rh_pct,
                "n_air": env_sample.n_air,
            }
            self._manual_measurements.append(row)
            self._manual_measurements = self._manual_measurements[-100:]

        storage_ref.append_measurement(row)
        _LOGGER.info(
            "Recorded manual measurement #%d (%s): stage=%.3f mm, ifm=%.4f mm",
            row["point_idx"],
            row["label"],
            row["stage_pos_mm"],
            row["ifm_distance_mm"],
        )
        return self.get_status()

    def reset_manual_measurements(self) -> Dict[str, Any]:
        """Clear in-memory manual measurement list so next capture starts a fresh CSV file."""
        with self._state_lock:
            self._manual_storage = None
            self._manual_measurements = []
        return self.get_status()

    # --- Zero point check: repeated reference runs ---

    def start_homing_check(
        self,
        cycles: Any = 10,
        start_mm: Any = 200.0,
        speed_mm_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Run ``cycles`` reference runs, each started from ``start_mm``, in the background.

        The interferometer measures where each reference run ends. The deviations are
        given relative to the first reference run, so the result does not depend on when
        the interferometer was zeroed. Every STOP, fault or beam loss ends the check.
        """
        if isinstance(cycles, bool) or not isinstance(cycles, (int, float)):
            raise ValidationError("Anzahl der Referenzfahrten muss eine Zahl sein")
        if int(cycles) != cycles or not 1 <= int(cycles) <= HOMING_CHECK_MAX_CYCLES:
            raise ValidationError(
                f"Anzahl der Referenzfahrten: 1 bis {HOMING_CHECK_MAX_CYCLES}"
            )
        n_cycles = int(cycles)
        start = self._validate_finite_float(start_mm, "start_mm")
        self._validate_soft_limit(start)
        if start - self._soft_min_mm < HOMING_CHECK_MIN_START_MM:
            raise ValidationError(
                f"Startposition mindestens {HOMING_CHECK_MIN_START_MM:.0f} mm "
                "vom Nullpunkt entfernt wählen"
            )
        speed = self._validate_speed(speed_mm_s)

        with self._state_lock:
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError(
                    f"Nullstellungsprüfung nur im Zustand IDLE möglich "
                    f"(aktuell {self._sequence_state.value})"
                )
            self._require_no_plan_locked()
            if not self._ifm_connected:
                raise StateConflictError("Interferometer ist nicht verbunden")
            if self._latest_ifm is None or not self._is_beam_sample_ok(self._latest_ifm):
                raise StateConflictError("Nullstellungsprüfung gesperrt: Strahl ungültig")
            data_dir = self._active_data_dir()

        storage = HomingCheckStorage.create(data_dir)
        with self._state_lock:
            if self._sequence_state != SequenceState.IDLE or self._fault_state != FaultState.NONE:
                raise StateConflictError("Zustand hat sich geändert, bitte erneut starten")
            generation = self._motion_generation
            self._sequence_state = SequenceState.HOMING_CHECK
            self._homing_check_cancel = False
            self._homing_check = {
                "active": True,
                "cycles": n_cycles,
                "start_mm": start,
                "speed_mm_s": speed,
                "cycle": 0,
                "phase": "Referenzfahrt",
                "started_utc": utc_now_iso(),
                "project_id": self._active_project_id,
                "csv_path": str(storage.csv_path),
                "reference_ifm_mm": None,
                "rows": [],
                "summary": None,
                "message": "",
            }

        threading.Thread(
            target=self._homing_check_worker,
            args=(storage, n_cycles, start, speed, generation),
            name="homing-check",
            daemon=True,
        ).start()
        _LOGGER.info(
            "Zero point check started (%d runs from %.1f mm at %.1f mm/s)",
            n_cycles,
            start,
            speed,
        )
        return self.get_status()

    def stop_homing_check(self) -> Dict[str, Any]:
        """End a running zero point check and halt the stage."""
        with self._state_lock:
            if self._sequence_state != SequenceState.HOMING_CHECK:
                raise StateConflictError("Keine Nullstellungsprüfung aktiv")
            self._homing_check_cancel = True
        return self.stop_stage()

    class _HomingCheckEnded(Exception):
        """Raised inside the worker when the check must end early."""

    def _hc_check_running(self, generation: int) -> None:
        """Raise _HomingCheckEnded if a STOP, fault or cancel request ended the check."""
        with self._state_lock:
            if self._sequence_state != SequenceState.HOMING_CHECK:
                detail = self._fault_detail or self._sequence_state.value
                raise self._HomingCheckEnded(f"Beendet durch Fehlersperre: {detail}")
            if self._homing_check_cancel:
                raise self._HomingCheckEnded("Abgebrochen")
            if self._stops_in_progress or self._motion_generation != generation:
                raise self._HomingCheckEnded("Beendet durch STOP")

    def _hc_set(self, **fields: Any) -> None:
        with self._state_lock:
            self._homing_check.update(fields)

    def _hc_wait(self, seconds: float, generation: int) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._hc_check_running(generation)
            if self._stop_event.wait(0.05):
                raise self._HomingCheckEnded("Programm beendet")

    def _hc_motion(self, generation: int, homing: bool, target_mm: float, speed: float) -> float:
        """Send one motion, wait until the axis stands still again; return its duration."""
        self._hc_check_running(generation)
        with self._state_lock:
            timeout_s = (
                self._homing_timeout_locked()
                if homing
                else self._motion_timeout_locked(
                    abs(target_mm - (self._latest_stage.position_mm if self._latest_stage else 0)),
                    speed,
                )
            )
        try:
            with self._stage_lock:
                self._require_motion_permitted(generation)
                if homing:
                    self._stage.home()
                else:
                    self._stage.move_absolute(target_mm, speed)
                status = self._stage.read_status()
        except StateConflictError as exc:
            raise self._HomingCheckEnded("Beendet durch STOP") from exc
        with self._state_lock:
            self._latest_stage = status

        started = time.monotonic()
        seen_moving = status.is_moving
        while True:
            self._hc_wait(0.05, generation)
            with self._state_lock:
                stage = self._latest_stage
            elapsed = time.monotonic() - started
            if stage is None:
                continue
            seen_moving = seen_moving or stage.is_moving
            # The poll thread may not have seen the motion yet: give it the grace time.
            if not stage.is_moving and (seen_moving or elapsed > self._hc_grace_s):
                break
            if elapsed > timeout_s:
                self.stop_stage()
                raise self._HomingCheckEnded(
                    f"Zeitlimit überschritten ({timeout_s:.0f} s)"
                )
        if homing and not stage.is_homed:
            raise self._HomingCheckEnded("Referenzfahrt nicht abgeschlossen")
        return elapsed

    def _hc_measure(self, generation: int) -> Dict[str, Any]:
        """Wait, then average fresh interferometer samples at the current position."""
        self._hc_wait(self._hc_dwell_s, generation)
        values: List[float] = []
        beam_min = math.inf
        last_seq = -1
        ifm: Optional[InterferometerSample] = None
        env: Optional[EnvSample] = None
        deadline = time.monotonic() + 10.0
        while len(values) < HOMING_CHECK_SAMPLES:
            self._hc_wait(0.02, generation)
            with self._state_lock:
                seq = self._ifm_sample_seq
                ifm = self._latest_ifm
                env = self._latest_env
                stage = self._latest_stage
            if seq == last_seq or ifm is None:
                if time.monotonic() > deadline:
                    raise self._HomingCheckEnded("Keine Messwerte vom Interferometer")
                continue
            last_seq = seq
            if not self._is_beam_sample_ok(ifm):
                raise self._HomingCheckEnded("Strahl ungültig")
            values.append(ifm.distance_mm)
            beam_min = min(beam_min, ifm.beam_strength_pct)
        return {
            "ifm_mm": statistics.mean(values),
            "ifm_sd_um": statistics.stdev(values) * 1000.0,
            "stage_mm": stage.position_mm if stage is not None else None,
            "is_homed": bool(stage.is_homed) if stage is not None else False,
            "beam_min_pct": beam_min,
            "env": env,
        }

    @staticmethod
    def _hc_summary(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Statistics of the zero point deviations (empirical sd with n - 1)."""
        dev = [float(r["home_deviation_um"]) for r in rows]
        if not dev:
            return None
        at_start = [float(r["ifm_at_start_mm"]) for r in rows]
        return {
            "runs": len(dev),
            "mean_um": statistics.mean(dev),
            "sd_um": statistics.stdev(dev) if len(dev) > 1 else 0.0,
            "min_um": min(dev),
            "max_um": max(dev),
            "range_um": max(dev) - min(dev),
            "start_ifm_mean_mm": statistics.mean(at_start),
            "start_ifm_sd_um": statistics.stdev(at_start) * 1000.0 if len(at_start) > 1 else 0.0,
        }

    def _homing_check_worker(
        self,
        storage: HomingCheckStorage,
        n_cycles: int,
        start_mm: float,
        speed: float,
        generation: int,
    ) -> None:
        message = "Abgeschlossen"
        rows: List[Dict[str, Any]] = []
        reference: Optional[float] = None
        try:
            self._hc_set(cycle=0, phase="Referenzfahrt")
            self._hc_motion(generation, True, 0.0, speed)
            ref = self._hc_measure(generation)
            reference = ref["ifm_mm"]
            self._hc_set(reference_ifm_mm=reference)

            for k in range(1, n_cycles + 1):
                self._hc_set(cycle=k, phase=f"Fahrt auf {start_mm:g} mm")
                self._hc_motion(generation, False, start_mm, speed)
                at_start = self._hc_measure(generation)
                self._hc_set(phase="Referenzfahrt")
                duration = self._hc_motion(generation, True, 0.0, speed)
                at_home = self._hc_measure(generation)
                env = at_home["env"]
                row = {
                    "run": k,
                    "timestamp_utc": utc_now_iso(),
                    "start_target_mm": start_mm,
                    "stage_at_start_mm": at_start["stage_mm"],
                    "ifm_at_start_mm": at_start["ifm_mm"],
                    "ifm_sd_at_start_um": at_start["ifm_sd_um"],
                    "stage_at_home_mm": at_home["stage_mm"],
                    "ifm_at_home_mm": at_home["ifm_mm"],
                    "home_deviation_um": (at_home["ifm_mm"] - reference) * 1000.0,
                    "ifm_sd_at_home_um": at_home["ifm_sd_um"],
                    "home_duration_s": duration,
                    "is_homed": at_home["is_homed"],
                    "beam_min_pct": min(at_start["beam_min_pct"], at_home["beam_min_pct"]),
                    "temp_c": env.temp_c if env is not None else None,
                    "pressure_hpa": env.pressure_hpa if env is not None else None,
                    "rh_pct": env.rh_pct if env is not None else None,
                }
                storage.append_row(row)
                rows.append(row)
                with self._state_lock:
                    self._homing_check["rows"] = list(rows)
                    self._homing_check["summary"] = self._hc_summary(rows)
        except self._HomingCheckEnded as exc:
            message = str(exc)
        except HardwareError as exc:
            message = f"Hardwarefehler: {exc}"
            self._latch_fault(FaultState.COMM_ERROR, f"Nullstellungsprüfung: {exc}", True)
        except Exception as exc:  # pragma: no cover - defensive: never leave the state set
            _LOGGER.exception("Zero point check failed")
            message = f"Fehler: {exc}"

        summary = self._hc_summary(rows)
        with self._state_lock:
            if self._sequence_state == SequenceState.HOMING_CHECK:
                self._sequence_state = SequenceState.IDLE
            self._homing_check.update(active=False, phase="", summary=summary, message=message)
            record = dict(self._homing_check, rows=None)
        record.pop("rows", None)
        record["ended_utc"] = utc_now_iso()
        try:
            storage.write_summary(record)
        except Exception as exc:
            _LOGGER.warning("Zero point check summary not written: %s", exc)
        _LOGGER.info(
            "Zero point check ended (%s): %d/%d runs, sd %s um",
            message,
            len(rows),
            n_cycles,
            f"{summary['sd_um']:.1f}" if summary else "-",
        )

    def create_project(self, name: str, description: str = "") -> Dict[str, Any]:
        """Create a new project folder and immediately select it (only in IDLE)."""
        with self._state_lock:
            if self._sequence_state != SequenceState.IDLE:
                raise StateConflictError(
                    "Cannot create/switch project while a sequence is active "
                    f"(state={self._sequence_state.value})"
                )
            self._require_no_plan_locked()
        try:
            meta = self._project_manager.create_project(name=name, description=description)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        except FileExistsError as exc:
            raise StateConflictError(str(exc)) from exc

        with self._state_lock:
            self._active_project_id = str(meta["project_id"])
            self._manual_storage = None
            self._manual_measurements = []
            self._recent_steps = []
        _LOGGER.info("Created and selected project '%s'", self._active_project_id)
        return self.get_status()

    def select_project(self, project_id: str) -> Dict[str, Any]:
        """Switch active project folder (only in IDLE)."""
        with self._state_lock:
            if self._sequence_state != SequenceState.IDLE:
                raise StateConflictError(
                    "Cannot switch project while a sequence is active "
                    f"(state={self._sequence_state.value})"
                )
            self._require_no_plan_locked()
        try:
            proj_dir = self._project_manager.get_project_dir(project_id)
        except (ValueError, FileNotFoundError) as exc:
            raise ValidationError(str(exc)) from exc

        with self._state_lock:
            self._active_project_id = proj_dir.name
            self._manual_storage = None
            self._manual_measurements = []
            self._recent_steps = []
        _LOGGER.info("Selected project '%s'", self._active_project_id)
        return self.get_status()

    # --- Validation helpers ---

    @staticmethod
    def _validate_finite_float(value: Any, name: str) -> float:
        if isinstance(value, bool):
            raise ValidationError(f"{name} must be a numeric value, got bool")
        try:
            num = float(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"{name} must be a numeric value") from exc
        if not math.isfinite(num):
            raise ValidationError(f"{name} must be finite")
        return num

    def _validate_soft_limit(self, target_mm: float) -> None:
        if target_mm < self._soft_min_mm or target_mm > self._soft_max_mm:
            raise ValidationError(
                f"Target position {target_mm:.3f} mm outside soft limits "
                f"[{self._soft_min_mm:.1f}, {self._soft_max_mm:.1f}] mm"
            )

    def _validate_speed(self, speed_mm_s: Optional[float]) -> float:
        if speed_mm_s is None:
            return self._default_speed_mm_s
        speed = self._validate_finite_float(speed_mm_s, "speed_mm_s")
        if speed <= 0.0:
            raise ValidationError("speed_mm_s must be positive")
        return speed

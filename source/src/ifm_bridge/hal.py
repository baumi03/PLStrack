"""Hardware abstraction layer protocols, datatypes, and in-memory mock backend."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, Optional, Protocol

from ifm_bridge.ciddor import compute_refractive_index


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SS.fffZ."""
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


class HardwareError(RuntimeError):
    """Raised when a hardware backend experiences an I/O or communication error."""


class FaultState(str, Enum):
    """Latched safety fault reasons."""

    NONE = "NONE"
    BEAM_LOST = "BEAM_LOST"
    ESTOP_TRIGGERED = "ESTOP_TRIGGERED"
    LIMIT_HIT = "LIMIT_HIT"
    WATCHDOG_TIMEOUT = "WATCHDOG_TIMEOUT"
    COMM_ERROR = "COMM_ERROR"


class SequenceState(str, Enum):
    """Controller state machine states."""

    IDLE = "IDLE"
    HOMING = "HOMING"
    MOVING_TO_STEP = "MOVING_TO_STEP"
    SETTLING = "SETTLING"
    READY_FOR_TLS = "READY_FOR_TLS"
    POST_SCAN_VERIFY = "POST_SCAN_VERIFY"
    PAUSED = "PAUSED"  # scanner or copy error: stage stands still, run is kept
    HOMING_CHECK = "HOMING_CHECK"  # repeated reference runs to check the zero point
    COMPLETED = "COMPLETED"
    FAULT_LATCHED = "FAULT_LATCHED"


@dataclass
class InterferometerSample:
    """Single interferometer reading (distances in mm, beam strength in %)."""

    timestamp_utc: str
    raw_value: float
    distance_mm: float
    beam_strength_pct: float
    is_beam_valid: bool
    error_flags: int
    is_air_compensated: bool

    def to_dict(self) -> Dict[str, object]:
        """Serialize dataclass fields to a JSON-friendly dictionary."""
        return {
            k: (None if isinstance(v, float) and not math.isfinite(v) else v)
            for k, v in asdict(self).items()
        }


@dataclass
class EnvSample:
    """Environmental sensor reading (deg C, hPa, % RH, optional n_air)."""

    timestamp_utc: str
    temp_c: float
    pressure_hpa: float
    rh_pct: float
    n_air: Optional[float]
    source_mode: str

    def to_dict(self) -> Dict[str, object]:
        """Serialize dataclass fields to a JSON-friendly dictionary."""
        return {
            k: (None if isinstance(v, float) and not math.isfinite(v) else v)
            for k, v in asdict(self).items()
        }


@dataclass
class StageStatus:
    """Linear stage telemetry (position in mm)."""

    position_mm: float
    is_moving: bool
    is_homed: bool
    limit_min_hit: bool
    limit_max_hit: bool
    fault_code: int

    def to_dict(self) -> Dict[str, object]:
        """Serialize dataclass fields to a JSON-friendly dictionary."""
        return {
            k: (None if isinstance(v, float) and not math.isfinite(v) else v)
            for k, v in asdict(self).items()
        }


class InterferometerBackend(Protocol):
    """Protocol for interferometer hardware or mock backends."""

    def connect(self) -> Dict[str, object]: ...

    def disconnect(self) -> None: ...

    def zero(self) -> None: ...

    def read_sample(self) -> InterferometerSample: ...


class EnvironmentBackend(Protocol):
    """Protocol for ambient air/climate sensor backends."""

    def read_environment(self) -> EnvSample: ...


class StageBackend(Protocol):
    """Protocol for motorized linear stage backends."""

    def connect(self) -> Dict[str, object]: ...

    def disconnect(self) -> None: ...

    def home(self) -> None: ...

    def move_absolute(self, target_mm: float, speed_mm_s: float) -> None: ...

    def jog(self, delta_mm: float, speed_mm_s: float) -> None: ...

    def emergency_stop(self) -> None: ...

    def read_status(self) -> StageStatus: ...


class MockBackend:
    """In-memory mock implementing Interferometer, Environment, and Stage protocols.

    Uses separate internal locks for interferometer/env and stage state so simulated
    IFM latency never blocks stage emergency_stop() or read_status().
    """

    def __init__(
        self,
        sign_relative_to_tls: int = 1,
        dll_returns_compensated_air: bool = True,
    ) -> None:
        self._ifm_lock = threading.Lock()
        self._stage_lock = threading.Lock()

        self._sign = sign_relative_to_tls
        self._dll_returns_compensated_air = dll_returns_compensated_air

        self._ifm_connected = False
        self._stage_connected = False

        # Stage state
        self._position_mm = 0.0
        self._is_moving = False
        self._is_homed = False
        self._limit_min_hit = False
        self._limit_max_hit = False
        self._fault_code = 0
        self._freerun_vel_mm_s = 0.0
        self._freerun_last_ts = time.monotonic()

        # Interferometer & fault-injection state
        self._zero_origin_mm = 0.0
        self._beam_loss_active = False
        self._drift_mm = 0.0
        self._comm_error_active = False
        self._ifm_delay_s = 0.0
        self._stall_moving = False
        self._settle_noise_amplitude_mm = 0.0
        self._sample_toggle = 0

        # Environment state
        self._temp_c = 20.0
        self._pressure_hpa = 1013.25
        self._rh_pct = 50.0
        self._explicit_n_air: Optional[float] = None

        # Test instrumentation counters
        self.estop_count = 0
        self.last_estop_monotonic: Optional[float] = None

    def connect(self) -> Dict[str, object]:
        """Connect mock interferometer and stage handles."""
        with self._ifm_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during connect")
            self._ifm_connected = True
        with self._stage_lock:
            self._stage_connected = True
        return {"backend": "mock", "connected": True}

    def disconnect(self) -> None:
        """Disconnect mock handles."""
        with self._ifm_lock:
            self._ifm_connected = False
        with self._stage_lock:
            self._stage_connected = False

    def zero(self) -> None:
        """Zero mock interferometer at current stage position."""
        with self._stage_lock:
            current_pos = self._position_mm
        with self._ifm_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during zero")
            if self._beam_loss_active:
                raise HardwareError("Cannot zero mock interferometer while beam is lost")
            self._zero_origin_mm = current_pos
            self._drift_mm = 0.0

    def read_sample(self) -> InterferometerSample:
        """Read simulated interferometer distance and beam signal."""
        delay = self._ifm_delay_s
        if delay > 0.0:
            time.sleep(delay)

        with self._stage_lock:
            current_pos = self._position_mm

        with self._ifm_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during IFM read")
            self._sample_toggle += 1
            noise = (
                self._settle_noise_amplitude_mm
                if (self._sample_toggle % 2 == 0)
                else -self._settle_noise_amplitude_mm
            )
            geom_mm = (current_pos - self._zero_origin_mm) * float(self._sign)
            geom_mm += self._drift_mm + noise

            if self._dll_returns_compensated_air:
                distance_mm = geom_mm
                is_compensated = True
            else:
                n_air = (
                    self._explicit_n_air
                    if self._explicit_n_air is not None
                    else compute_refractive_index(self._temp_c, self._pressure_hpa, self._rh_pct)
                )
                distance_mm = geom_mm * n_air
                is_compensated = False

            beam_valid = not self._beam_loss_active
            strength = 85.0 if beam_valid else 0.0
            error_flags = 0 if beam_valid else 0x01
            return InterferometerSample(
                timestamp_utc=utc_now_iso(),
                raw_value=distance_mm,
                distance_mm=distance_mm,
                beam_strength_pct=strength,
                is_beam_valid=beam_valid,
                error_flags=error_flags,
                is_air_compensated=is_compensated,
            )

    def read_environment(self) -> EnvSample:
        """Read simulated environmental sensor values."""
        with self._ifm_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during env read")
            return EnvSample(
                timestamp_utc=utc_now_iso(),
                temp_c=self._temp_c,
                pressure_hpa=self._pressure_hpa,
                rh_pct=self._rh_pct,
                n_air=self._explicit_n_air,
                source_mode="mock",
            )

    def home(self) -> None:
        """Move mock stage immediately to home position 0.0 mm."""
        with self._stage_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during home")
            self._position_mm = 0.0
            self._is_homed = True
            self._is_moving = self._stall_moving

    def move_absolute(self, target_mm: float, speed_mm_s: float) -> None:
        """Move mock stage immediately to target_mm."""
        del speed_mm_s
        with self._stage_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during move")
            if self._stall_moving:
                self._is_moving = True
                return
            self._position_mm = float(target_mm)
            self._is_moving = False

    def jog(self, delta_mm: float, speed_mm_s: float) -> None:
        """Jog mock stage relative to current position."""
        del speed_mm_s
        with self._stage_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during jog")
            if self._stall_moving:
                self._is_moving = True
                return
            self._position_mm += float(delta_mm)
            self._is_moving = False

    def freerun(self, direction: str, speed_mm_s: float) -> None:
        """Simulate continuous manual freerun until stop_motion() or emergency_stop()."""
        # Like the real LK5 stage (phytron_step_sign -1): motor "-" increases the position.
        sign = -1.0 if direction == "+" else 1.0
        speed_mm_s = max(1.0, abs(float(speed_mm_s)))
        with self._stage_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during freerun")
            self._freerun_vel_mm_s = sign * speed_mm_s
            self._freerun_last_ts = time.monotonic()
            self._is_moving = True

    def stop_motion(self) -> None:
        """Stop simulated manual freerun without incrementing estop_count."""
        with self._stage_lock:
            self._freerun_vel_mm_s = 0.0
            self._is_moving = False

    def emergency_stop(self) -> None:
        """Immediately halt mock stage without waiting on IFM lock."""
        with self._stage_lock:
            self._freerun_vel_mm_s = 0.0
            self._is_moving = False
            self.estop_count += 1
            self.last_estop_monotonic = time.monotonic()

    def clear_initiator(self) -> None:
        """Clear simulated hardware end-limit switch flags."""
        with self._stage_lock:
            self._limit_min_hit = False
            self._limit_max_hit = False

    def read_status(self) -> StageStatus:
        """Return current mock stage status."""
        with self._stage_lock:
            if self._comm_error_active:
                raise HardwareError("Injected mock communication error during stage read")
            if self._freerun_vel_mm_s != 0.0:
                now = time.monotonic()
                dt = max(0.0, now - self._freerun_last_ts)
                self._freerun_last_ts = now
                next_pos = self._position_mm + self._freerun_vel_mm_s * dt
                if next_pos <= 0.0 and self._freerun_vel_mm_s < 0.0:
                    self._position_mm = 0.0
                    self._freerun_vel_mm_s = 0.0
                    self._is_moving = False
                elif next_pos >= 4500.0 and self._freerun_vel_mm_s > 0.0:
                    self._position_mm = 4500.0
                    self._freerun_vel_mm_s = 0.0
                    self._is_moving = False
                else:
                    self._position_mm = next_pos
            return StageStatus(
                position_mm=self._position_mm,
                is_moving=self._is_moving or self._stall_moving,
                is_homed=self._is_homed,
                limit_min_hit=self._limit_min_hit,
                limit_max_hit=self._limit_max_hit,
                fault_code=self._fault_code,
            )

    # --- Test fault-injection helpers ---

    def inject_beam_loss(self, active: bool) -> None:
        """Simulate laser beam obstruction or dropout."""
        with self._ifm_lock:
            self._beam_loss_active = bool(active)

    def inject_limit_hit(self, active: bool) -> None:
        """Simulate a hardware end-limit switch activation."""
        with self._stage_lock:
            self._limit_max_hit = bool(active)
            if not active:
                self._limit_min_hit = False

    def inject_drift(self, delta_mm: float) -> None:
        """Inject an optical drift offset in mm onto interferometer readings."""
        with self._ifm_lock:
            self._drift_mm = float(delta_mm)

    def inject_comm_error(self, active: bool) -> None:
        """Simulate a hardware communication / USB disconnect failure."""
        with self._ifm_lock:
            self._comm_error_active = bool(active)

    def inject_ifm_delay(self, delay_s: float) -> None:
        """Inject artificial sleep in read_sample() to test non-blocking ESTOP."""
        self._ifm_delay_s = max(0.0, float(delay_s))

    def inject_stall_moving(self, active: bool) -> None:
        """Simulate a stage that stays in is_moving=True to test move timeout."""
        with self._stage_lock:
            self._stall_moving = bool(active)
            if not active:
                self._is_moving = False

    def inject_settle_noise(self, amplitude_mm: float) -> None:
        """Inject alternating +/- amplitude_mm noise to test settle timeout."""
        with self._ifm_lock:
            self._settle_noise_amplitude_mm = float(amplitude_mm)

    def set_environment(
        self,
        temp_c: float,
        pressure_hpa: float,
        rh_pct: float,
        n_air: Optional[float] = None,
    ) -> None:
        """Override simulated ambient environment readings for tests."""
        with self._ifm_lock:
            self._temp_c = float(temp_c)
            self._pressure_hpa = float(pressure_hpa)
            self._rh_pct = float(rh_pct)
            self._explicit_n_air = n_air

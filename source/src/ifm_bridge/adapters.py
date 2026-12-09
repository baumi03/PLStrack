"""Real hardware HAL adapters for Agilent E1735A, Phytron stage, and W&T Webthermograph."""

from __future__ import annotations

import ctypes
import logging
import math
import os
import socket
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from ifm_bridge.ciddor import compute_refractive_index
from ifm_bridge.hal import (
    EnvSample,
    HardwareError,
    InterferometerSample,
    StageStatus,
    utc_now_iso,
)

_LOGGER = logging.getLogger("ifm_bridge.adapters")

# ---------------------------------------------------------------------------
# Agilent E1735A constants (verified from E1735APub.H & E1735AAPI.h)
# ---------------------------------------------------------------------------

TB_SOFTWARE = 0x02
OT_LINEAR = 0

OP_WAVELENGTH = 0
OP_AIRTEMP = 1
OP_AIRPRES = 2  # Unit in E1735A.DLL is kPa (default 101.325)
OP_RELHUMI = 3
OP_MATTEMP = 5
OP_MATEXPN = 6
OP_LASERSENSE = 9
OP_DEADPATH = 16

EC_NOERROR = 0
EC_LASEROFF = 21
EC_NORETURN = 22
EC_REFSIGLOST = 23
EC_MEASIGLOST = 24
EC_BADREFSIG = 25
EC_BADMEASIG = 26

_BEAM_LOSS_ERROR_CODES = {
    EC_LASEROFF,
    EC_NORETURN,
    EC_REFSIGLOST,
    EC_MEASIGLOST,
    EC_BADREFSIG,
    EC_BADMEASIG,
}

# ---------------------------------------------------------------------------
# Phytron protocol constants (verified from De.Mag.Motor.dll & LK5 logs)
# ---------------------------------------------------------------------------

STX = 0x02
ETX = 0x03
SEP = 0x3A  # ':'

# Bit order measured on the lab controller (2026-12-09). It is the mirror image of the
# order in De.Mag.Motor.dll's EnumShortStatus: running reads 0x01 while the axis moves,
# the plus initiator sets 0x02 together with AnyError 0x40, and a rejected command
# leaves RXError 0x20 latched.
SHORT_STATUS_RUNNING = 0x01
SHORT_STATUS_INITIATOR_PLUS = 0x02
SHORT_STATUS_INITIATOR_MINUS = 0x04
SHORT_STATUS_ELECTRIC_FAILURE = 0x08
SHORT_STATUS_STEP_FAILURE = 0x10
SHORT_STATUS_RX_ERROR = 0x20
SHORT_STATUS_ANY_ERROR = 0x40
SHORT_STATUS_COLDSTART = 0x80

# RXError only says that a telegram was refused, for example a move sent while the axis
# was busy. It stays set until 0CI and does not stop the axis, so it is no fault.
_FAULT_STATUS_MASK = (
    SHORT_STATUS_ANY_ERROR
    | SHORT_STATUS_STEP_FAILURE
    | SHORT_STATUS_ELECTRIC_FAILURE
)

# Seconds a reference run may take to show "running" before a still axis counts as done.
_HOMING_START_GRACE_S = 1.0


@dataclass(frozen=True)
class PhytronTelegram:
    """Decoded Phytron RX telegram."""

    device_address: str
    short_status: int
    optional_data: str


def compute_phytron_checksum(payload: bytes) -> int:
    """Compute bytewise XOR checksum over payload bytes (matching De.Mag.Motor.dll)."""
    if not payload:
        return 0
    acc = 0
    for b in payload:
        acc ^= b
    return acc & 0xFF


def compose_phytron_telegram(command: str, param: str = "?") -> bytes:
    """Build STX + command + param + ':' + XOR_HEX2 + ETX telegram."""
    body = f"{command}{param}:".encode("ascii")
    checksum = compute_phytron_checksum(body)
    return bytes([STX]) + body + f"{checksum:02X}".encode("ascii") + bytes([ETX])


def parse_phytron_telegram(raw: bytes) -> PhytronTelegram:
    """Validate framing and XOR checksum of a Phytron RX telegram and decode fields."""
    if len(raw) < 8 or raw[0] != STX or raw[-1] != ETX or raw[4] != SEP:
        raise HardwareError(f"Invalid Phytron telegram framing: {raw!r}")

    payload = raw[1:-3]
    expected_cs = f"{compute_phytron_checksum(payload):02X}"
    received_cs = raw[-3:-1].decode("ascii", errors="replace").upper()
    if received_cs != expected_cs:
        raise HardwareError(
            f"Phytron checksum mismatch: received {received_cs!r}, expected {expected_cs!r}"
        )

    inner = raw[1:-3].decode("ascii", errors="replace")
    # Format: "<Addr:1><ShortStatus:2>:<OptionalData>:" (or "<Addr:1><ShortStatus:2>:")
    header, _, rest = inner.partition(":")
    if len(header) != 3:
        raise HardwareError(f"Unexpected Phytron header field: {header!r}")

    device_address = header[0]
    try:
        short_status = int(header[1:3], 16)
    except ValueError as exc:
        raise HardwareError(f"Invalid Phytron short status hex: {header[1:3]!r}") from exc

    optional_data = rest[:-1] if rest.endswith(":") else rest
    return PhytronTelegram(
        device_address=device_address,
        short_status=short_status,
        optional_data=optional_data,
    )


class E1735AInterferometerBackend:
    """InterferometerBackend wrapping the 32-bit Agilent E1735A.DLL via ctypes.WinDLL."""

    def __init__(
        self,
        dll_path: str,
        device_index: int = 0,
        wavelength_nm: float = 632.991374,
        deadpath_mm: float = 50.0,
        laser_sense: int = -1,
        dll_returns_compensated_air: bool = True,
        min_beam_strength_pct: float = 50.0,
        beam_strength_scale: float = 1.0,
        dll_loader: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self._dll_path = dll_path
        self._device_index = int(device_index)
        self._wavelength_nm = float(wavelength_nm)
        self._deadpath_mm = float(deadpath_mm)
        self._laser_sense = int(laser_sense)
        self._dll_returns_compensated_air = bool(dll_returns_compensated_air)
        self._min_beam_strength_pct = float(min_beam_strength_pct)
        self._beam_strength_scale = float(beam_strength_scale)
        self._dll_loader = dll_loader
        self._dll: Any = None
        self._lock = threading.Lock()

    def _load_dll(self) -> Any:
        if self._dll_loader is not None:
            return self._dll_loader(self._dll_path)
        if not self._dll_path:
            raise HardwareError("e1735a_dll_path is empty; configure path to 32-bit E1735A.DLL")
        path = Path(self._dll_path).resolve()
        if not path.is_file():
            raise HardwareError(f"E1735A.DLL not found at {path}")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(path.parent))
        try:
            dll = ctypes.WinDLL(str(path))
        except OSError as exc:
            bitness = struct.calcsize("P") * 8
            raise HardwareError(
                f"Failed to load E1735A.DLL ({path}) in {bitness}-bit Python. "
                "E1735A.DLL is 32-bit (x86) and requires 32-bit Python: "
                f"{exc}"
            ) from exc

        dll.E1735A_ReadDeviceCount.argtypes = []
        dll.E1735A_ReadDeviceCount.restype = ctypes.c_int

        dll.E1735A_SelectDevice.argtypes = [ctypes.c_int]
        dll.E1735A_SelectDevice.restype = ctypes.c_bool

        dll.E1735A_ResetDevice.argtypes = []
        dll.E1735A_ResetDevice.restype = ctypes.c_bool

        dll.E1735A_ReadLastError.argtypes = []
        dll.E1735A_ReadLastError.restype = ctypes.c_int

        dll.E1735A_ReadSample.argtypes = []
        dll.E1735A_ReadSample.restype = ctypes.c_double

        dll.E1735A_ReadBeamStrength.argtypes = []
        dll.E1735A_ReadBeamStrength.restype = ctypes.c_double

        dll.E1735A_SetSampleTriggers.argtypes = [ctypes.c_int]
        dll.E1735A_SetSampleTriggers.restype = ctypes.c_bool

        dll.E1735A_SetOptics.argtypes = [ctypes.c_int]
        dll.E1735A_SetOptics.restype = ctypes.c_bool

        dll.E1735A_SetParameter.argtypes = [ctypes.c_int, ctypes.c_double]
        dll.E1735A_SetParameter.restype = ctypes.c_bool

        dll.E1735A_GetParameter.argtypes = [ctypes.c_int]
        dll.E1735A_GetParameter.restype = ctypes.c_double
        return dll

    def connect(self) -> Dict[str, object]:
        """Load E1735A.DLL, select USB axis card, and configure linear optics parameters."""
        with self._lock:
            dll = self._load_dll()
            count = int(dll.E1735A_ReadDeviceCount())
            if count < 1:
                raise HardwareError(
                    "No Agilent E1735A USB axis card detected (E1735A_ReadDeviceCount() < 1)"
                )
            if not bool(dll.E1735A_SelectDevice(self._device_index)):
                raise HardwareError(f"E1735A_SelectDevice({self._device_index}) failed")

            dll.E1735A_SetSampleTriggers(TB_SOFTWARE)
            dll.E1735A_SetOptics(OT_LINEAR)
            dll.E1735A_SetParameter(OP_MATEXPN, 0.0)
            dll.E1735A_SetParameter(OP_WAVELENGTH, self._wavelength_nm)
            dll.E1735A_SetParameter(OP_DEADPATH, self._deadpath_mm)
            dll.E1735A_SetParameter(OP_LASERSENSE, float(self._laser_sense))
            self._dll = dll
            _LOGGER.info(
                "Connected to Agilent E1735A (devices=%d, index=%d, sense=%d)",
                count,
                self._device_index,
                self._laser_sense,
            )
            return {
                "backend": "e1735a",
                "connected": True,
                "device_count": count,
                "device_index": self._device_index,
            }

    def disconnect(self) -> None:
        """Release reference to loaded E1735A DLL."""
        with self._lock:
            self._dll = None

    def update_environment(self, temp_c: float, pressure_hpa: float, rh_pct: float) -> None:
        """Push ambient air parameters into E1735A.DLL (pressure converted hPa -> kPa)."""
        with self._lock:
            if self._dll is None:
                return
            self._dll.E1735A_SetParameter(OP_AIRTEMP, float(temp_c))
            self._dll.E1735A_SetParameter(OP_AIRPRES, float(pressure_hpa) / 10.0)
            self._dll.E1735A_SetParameter(OP_RELHUMI, float(rh_pct))

    def zero(self) -> None:
        """Reset E1735A interferometer counter to 0.0 mm if beam is valid."""
        with self._lock:
            if self._dll is None:
                raise HardwareError("E1735A backend is not connected")
            strength = float(self._dll.E1735A_ReadBeamStrength()) * self._beam_strength_scale
            if strength < self._min_beam_strength_pct:
                raise HardwareError(
                    f"Cannot zero E1735A: beam strength {strength:.1f}% < "
                    f"{self._min_beam_strength_pct:.1f}%"
                )
            if not bool(self._dll.E1735A_ResetDevice()):
                err = int(self._dll.E1735A_ReadLastError())
                raise HardwareError(f"E1735A_ResetDevice() failed (error_code={err})")

    def read_sample(self) -> InterferometerSample:
        """Read current E1735A displacement (mm), beam strength, and error flags."""
        with self._lock:
            if self._dll is None:
                raise HardwareError("E1735A backend is not connected")
            distance_mm = float(self._dll.E1735A_ReadSample())
            error_code = int(self._dll.E1735A_ReadLastError())
            strength_pct = float(self._dll.E1735A_ReadBeamStrength()) * self._beam_strength_scale
            if not math.isfinite(strength_pct):
                strength_pct = 0.0
            is_beam_valid = (
                math.isfinite(distance_mm)
                and error_code not in _BEAM_LOSS_ERROR_CODES
                and strength_pct >= self._min_beam_strength_pct
            )
            return InterferometerSample(
                timestamp_utc=utc_now_iso(),
                raw_value=distance_mm,
                distance_mm=distance_mm,
                beam_strength_pct=strength_pct,
                is_beam_valid=is_beam_valid,
                error_flags=error_code,
                is_air_compensated=self._dll_returns_compensated_air,
            )


class PhytronStageBackend:
    """StageBackend for the Phytron stepper controller (De.Mag.LK5 / COM1 28800 8N1)."""

    def __init__(
        self,
        port: str = "COM1",
        baudrate: int = 28800,
        serial_timeout_ms: float = 50.0,
        mm_per_step: float = 0.00549863,
        step_sign: int = -1,
        home_direction: str = "-",
        min_freq_hz: int = 100,
        max_freq_hz: int = 2500,
        home_freq_hz: int = 200,
        steps_per_freq_unit: int = 8,
        serial_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        if mm_per_step <= 0.0:
            raise ValueError("mm_per_step must be positive")
        if step_sign not in (-1, 1):
            raise ValueError("step_sign must be -1 or 1")
        if home_direction not in ("-", "+"):
            raise ValueError("home_direction must be '-' or '+'")
        if int(steps_per_freq_unit) < 1:
            raise ValueError("steps_per_freq_unit must be at least 1")

        self._port = port
        self._baudrate = int(baudrate)
        self._timeout_s = max(0.005, float(serial_timeout_ms) / 1000.0)
        self._mm_per_step = float(mm_per_step)
        self._step_sign = int(step_sign)
        self._home_direction = home_direction
        self._min_freq_hz = int(min_freq_hz)
        self._max_freq_hz = int(max_freq_hz)
        self._home_freq_hz = max(self._min_freq_hz, min(self._max_freq_hz, int(home_freq_hz)))
        # 0PF takes full steps per second, the 0PC counter counts microsteps: the axis
        # runs at steps_per_freq_unit counter steps per 0PF unit (measured: 8).
        self._steps_per_freq_unit = int(steps_per_freq_unit)
        self._serial_factory = serial_factory

        self._lock = threading.Lock()
        self._ser: Any = None
        self._last_position_mm = 0.0
        self._last_raw_steps = 0
        self._home_offset_steps = 0
        self._home_offset_set = False
        self._homing_in_progress = False
        self._homing_started = 0.0
        self._homing_seen_running = False
        self._is_homed = False

    def _mm_to_steps(self, mm: float) -> int:
        return int(round(float(mm) / self._mm_per_step)) * self._step_sign

    def _steps_to_mm(self, steps: int) -> float:
        return float((steps - self._home_offset_steps) * self._step_sign) * self._mm_per_step

    def _mm_per_freq_unit(self) -> float:
        return self._mm_per_step * self._steps_per_freq_unit

    def _speed_to_freq_hz(self, speed_mm_s: float) -> int:
        raw_hz = int(round(abs(float(speed_mm_s)) / self._mm_per_freq_unit()))
        return max(self._min_freq_hz, min(self._max_freq_hz, raw_hz))

    def estimate_duration_s(self, distance_mm: float, speed_mm_s: Optional[float] = None) -> float:
        """Expected motion time at the actual step frequency (``None`` = homing speed)."""
        freq_hz = (
            self._home_freq_hz if speed_mm_s is None else self._speed_to_freq_hz(speed_mm_s)
        )
        return abs(float(distance_mm)) / (freq_hz * self._mm_per_freq_unit())

    def _open_serial(self) -> Any:
        if self._serial_factory is not None:
            return self._serial_factory(
                port=self._port,
                baudrate=self._baudrate,
                bytesize=8,
                parity="N",
                stopbits=1,
                timeout=self._timeout_s,
                write_timeout=self._timeout_s,
            )
        import serial  # Imported lazily so mock-only environments do not require pyserial

        try:
            return serial.Serial(
                port=self._port,
                baudrate=self._baudrate,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=self._timeout_s,
                write_timeout=self._timeout_s,
            )
        except Exception as exc:
            raise HardwareError(
                f"Failed to open Phytron serial port {self._port}: {exc}"
            ) from exc

    def _exchange_locked(self, command: str, param: str = "?") -> PhytronTelegram:
        if self._ser is None:
            raise HardwareError("Phytron stage serial port is not connected")
        frame = compose_phytron_telegram(command, param)
        max_attempts = 2 if param == "?" else 1
        last_exc: Optional[Exception] = None
        for attempt in range(max_attempts):
            try:
                self._ser.reset_input_buffer()
                self._ser.write(frame)
                self._ser.flush()
                raw = self._ser.read_until(bytes([ETX]))
            except Exception as exc:
                raise HardwareError(f"Phytron serial I/O error on {self._port}: {exc}") from exc

            if not raw:
                last_exc = HardwareError(
                    f"Phytron timeout waiting for reply to {command}{param} on {self._port}"
                )
                if attempt + 1 < max_attempts:
                    time.sleep(0.02)
                    continue
                raise last_exc

            # Trim any leading noise before STX
            stx_idx = raw.find(bytes([STX]))
            if stx_idx > 0:
                raw = raw[stx_idx:]
            try:
                return parse_phytron_telegram(raw)
            except HardwareError as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    _LOGGER.warning(
                        "Transient Phytron framing error on %s (%s); retrying once",
                        self._port,
                        exc,
                    )
                    time.sleep(0.02)
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def connect(self) -> Dict[str, object]:
        """Open COM port and verify responsiveness with a 0PC? position query."""
        with self._lock:
            self._ser = self._open_serial()
            reply = self._exchange_locked("0PC", "?")
            if reply.optional_data:
                try:
                    self._last_position_mm = self._steps_to_mm(int(reply.optional_data))
                except ValueError:
                    pass
            _LOGGER.info(
                "Connected to Phytron stage on %s @ %d 8N1 (short_status=0x%02X)",
                self._port,
                self._baudrate,
                reply.short_status,
            )
            return {
                "backend": "phytron",
                "connected": True,
                "port": self._port,
                "baudrate": self._baudrate,
                "short_status": reply.short_status,
            }

    def disconnect(self) -> None:
        """Close serial port handle."""
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                finally:
                    self._ser = None

    def home(self) -> None:
        """Trigger Phytron hardware reference run (0GI-? or 0GI+?) at slow precision speed."""
        with self._lock:
            self._exchange_locked("0PF", str(self._home_freq_hz))
            self._exchange_locked(f"0GI{self._home_direction}", "?")
            self._homing_in_progress = True
            self._homing_started = time.monotonic()
            self._homing_seen_running = False
            self._is_homed = False

    def move_absolute(self, target_mm: float, speed_mm_s: float) -> None:
        """Set step frequency (0PF) and issue absolute move (0GA<steps>)."""
        freq_hz = self._speed_to_freq_hz(speed_mm_s)
        with self._lock:
            steps = self._home_offset_steps + self._mm_to_steps(target_mm)
            self._exchange_locked("0PF", str(freq_hz))
            self._exchange_locked("0GA", str(steps))

    def jog(self, delta_mm: float, speed_mm_s: float) -> None:
        """Set step frequency (0PF) and issue relative move (0GR<steps>)."""
        freq_hz = self._speed_to_freq_hz(speed_mm_s)
        steps = self._mm_to_steps(delta_mm)
        with self._lock:
            self._exchange_locked("0PF", str(freq_hz))
            self._exchange_locked("0GR", str(steps))

    def freerun(self, direction: str, speed_mm_s: float) -> None:
        """Start continuous Phytron freerun (0GF+? or 0GF-?) at the given speed."""
        if direction not in ("+", "-"):
            raise ValueError("direction must be '+' or '-'")
        freq_hz = self._speed_to_freq_hz(speed_mm_s)
        with self._lock:
            self._exchange_locked("0PF", str(freq_hz))
            self._exchange_locked(f"0GF{direction}", "?")

    def stop_motion(self) -> None:
        """Send Phytron stop telegram (0H?:7D) for normal manual halt."""
        self.emergency_stop()

    def emergency_stop(self) -> None:
        """Send priority halt telegram (0H?:7D) immediately under stage serial lock."""
        with self._lock:
            if self._ser is None:
                return
            frame = compose_phytron_telegram("0H", "?")
            try:
                self._ser.write(frame)
                self._ser.flush()
            except Exception as exc:
                raise HardwareError(f"Failed to send Phytron STOP telegram: {exc}") from exc
            finally:
                self._homing_in_progress = False

    def clear_initiator(self) -> None:
        """Clear latched hardware limit-switch initiator state on Phytron (0CI?)."""
        with self._lock:
            self._exchange_locked("0CI", "?")

    def read_status(self) -> StageStatus:
        """Poll position and ShortStatus via 0PC?."""
        with self._lock:
            reply = self._exchange_locked("0PC", "?")
            if reply.optional_data:
                try:
                    self._last_raw_steps = int(reply.optional_data)
                    self._last_position_mm = self._steps_to_mm(self._last_raw_steps)
                except ValueError as exc:
                    raise HardwareError(
                        f"Invalid Phytron step counter in 0PC? reply: {reply.optional_data!r}"
                    ) from exc

            ss = reply.short_status
            is_moving = bool(ss & SHORT_STATUS_RUNNING)
            limit_min_hit = bool(ss & SHORT_STATUS_INITIATOR_MINUS)
            limit_max_hit = bool(ss & SHORT_STATUS_INITIATOR_PLUS)
            fault_code = ss & _FAULT_STATUS_MASK

            if ss & SHORT_STATUS_COLDSTART:
                self._is_homed = False

            if self._homing_in_progress:
                # Do not abort hardware homing (0GI+/0GI-) when touching the target initiator
                if self._home_direction == "+":
                    limit_max_hit = False
                else:
                    limit_min_hit = False
                # Ignore transient AnyError raised by initiator contact during homing
                if fault_code == SHORT_STATUS_ANY_ERROR:
                    fault_code = 0
                if is_moving:
                    self._homing_seen_running = True
                elif (
                    self._homing_seen_running
                    or time.monotonic() - self._homing_started > _HOMING_START_GRACE_S
                ):
                    # The controller sets its counter at the initiator: that is the zero point.
                    self._homing_in_progress = False
                    if fault_code == 0:
                        self._home_offset_steps = self._last_raw_steps
                        self._home_offset_set = True
                        self._last_position_mm = self._steps_to_mm(self._last_raw_steps)
                        self._is_homed = True

            return StageStatus(
                position_mm=self._last_position_mm,
                is_moving=is_moving,
                is_homed=self._is_homed,
                limit_min_hit=limit_min_hit,
                limit_max_hit=limit_max_hit,
                fault_code=fault_code,
            )


def parse_wut_single_response(raw_text: str) -> Tuple[float, Tuple[float, ...]]:
    """Parse W&T Webthermograph 8x 'GET /Single' semicolon payload.

    Matches LK5HardwareAPI/threads.cpp: fields 2..9 are 8 sensors with comma decimals,
    and sensors 1..5 (indices 2..6) are averaged as ambient air temperature in deg C.
    """
    parts = raw_text.strip().split(";")
    if len(parts) < 10:
        raise HardwareError(
            f"Unexpected W&T Webthermograph response ({len(parts)} fields): {raw_text!r}"
        )
    temps = []
    for raw_val in parts[2:10]:
        cleaned = raw_val.strip().replace(",", ".")
        try:
            temps.append(float(cleaned))
        except ValueError as exc:
            raise HardwareError(f"Invalid W&T temperature token: {raw_val!r}") from exc
    air_avg_c = sum(temps[:5]) / 5.0
    return air_avg_c, tuple(temps)


class WuTEnvironmentBackend:
    """EnvironmentBackend reading ambient air temperature from W&T Webthermograph 8x.

    Combines live 5-sensor mean air temperature from TCP 169.254.10.11:80 (throttled
    to ``poll_interval_s``, default 5 s) with configured/fallback pressure (hPa) and
    relative humidity (% RH) and computes Ciddor-1996 refractive index n_air.
    """

    def __init__(
        self,
        host: str = "169.254.10.11",
        port: int = 80,
        timeout_s: float = 1.0,
        poll_interval_s: float = 5.0,
        fallback_pressure_hpa: float = 1013.25,
        fallback_rh_pct: float = 50.0,
    ) -> None:
        self._host = host
        self._port = int(port)
        self._timeout_s = max(0.1, float(timeout_s))
        self._poll_interval_s = max(0.5, float(poll_interval_s))
        self._pressure_hpa = float(fallback_pressure_hpa)
        self._rh_pct = float(fallback_rh_pct)
        self._cached_temp_c: Optional[float] = None
        self._last_poll_monotonic: float = 0.0
        self._lock = threading.Lock()

    def set_environment(self, temp_c: float, pressure_hpa: float, rh_pct: float) -> None:
        """Update ambient pressure (hPa) and relative humidity (% RH); temp stays live from W&T."""
        del temp_c
        with self._lock:
            self._pressure_hpa = float(pressure_hpa)
            self._rh_pct = float(rh_pct)

    def _query_wut_tcp(self) -> float:
        """Open TCP connection to W&T Webthermograph and parse 5-sensor mean air temperature."""
        try:
            with socket.create_connection(
                (self._host, self._port), timeout=self._timeout_s
            ) as sock:
                sock.settimeout(self._timeout_s)
                sock.sendall(b"GET /Single")
                chunks = []
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if b"\n" in chunk or len(chunks) > 8:
                        break
                raw_text = b"".join(chunks).decode("latin-1", errors="replace")
        except OSError as exc:
            raise HardwareError(
                f"Failed to query W&T Webthermograph at {self._host}:{self._port}: {exc}"
            ) from exc

        temp_c, _ = parse_wut_single_response(raw_text)
        return temp_c

    def read_environment(self) -> EnvSample:
        """Return W&T Webthermograph EnvSample, refreshing via TCP every ``poll_interval_s``."""
        now = time.monotonic()
        with self._lock:
            needs_refresh = (
                self._cached_temp_c is None
                or (now - self._last_poll_monotonic) >= self._poll_interval_s
            )
            cached_temp = self._cached_temp_c
            pressure_hpa = self._pressure_hpa
            rh_pct = self._rh_pct

        if needs_refresh:
            try:
                fresh_temp = self._query_wut_tcp()
                with self._lock:
                    self._cached_temp_c = fresh_temp
                    self._last_poll_monotonic = time.monotonic()
                    cached_temp = fresh_temp
                    pressure_hpa = self._pressure_hpa
                    rh_pct = self._rh_pct
            except HardwareError as exc:
                if cached_temp is None:
                    raise
                _LOGGER.warning(
                    "Transient W&T poll error (%s); keeping last valid temp %.2f C",
                    exc,
                    cached_temp,
                )
                with self._lock:
                    self._last_poll_monotonic = time.monotonic()

        assert cached_temp is not None
        n_air = compute_refractive_index(cached_temp, pressure_hpa, rh_pct)
        return EnvSample(
            timestamp_utc=utc_now_iso(),
            temp_c=cached_temp,
            pressure_hpa=pressure_hpa,
            rh_pct=rh_pct,
            n_air=n_air,
            source_mode="wut_webthermograph",
        )


class StaticEnvironmentBackend:
    """Fallback EnvironmentBackend returning configured/user-entered T, p, RH values."""

    def __init__(
        self,
        temp_c: float = 20.0,
        pressure_hpa: float = 1013.25,
        rh_pct: float = 50.0,
    ) -> None:
        self._temp_c = float(temp_c)
        self._pressure_hpa = float(pressure_hpa)
        self._rh_pct = float(rh_pct)
        self._lock = threading.Lock()

    def set_environment(self, temp_c: float, pressure_hpa: float, rh_pct: float) -> None:
        """Update ambient temperature (deg C), pressure (hPa), and relative humidity (% RH)."""
        with self._lock:
            self._temp_c = float(temp_c)
            self._pressure_hpa = float(pressure_hpa)
            self._rh_pct = float(rh_pct)

    def read_environment(self) -> EnvSample:
        """Return configured static environmental conditions with Ciddor n_air."""
        with self._lock:
            temp_c = self._temp_c
            pressure_hpa = self._pressure_hpa
            rh_pct = self._rh_pct
        n_air = compute_refractive_index(temp_c, pressure_hpa, rh_pct)
        return EnvSample(
            timestamp_utc=utc_now_iso(),
            temp_c=temp_c,
            pressure_hpa=pressure_hpa,
            rh_pct=rh_pct,
            n_air=n_air,
            source_mode="static",
        )

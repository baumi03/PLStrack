"""Scanner interface, scan worker and simulator.

The stage must only move on after a scan has demonstrably ended. All scanner I/O runs in
the worker thread of :class:`ScanRunner`, so a stage STOP never waits for the scanner.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol

from ifm_bridge.hal import HardwareError, utc_now_iso

_LOGGER = logging.getLogger("ifm_bridge.scanner")

# A scan counts as ended after this many *new* idle status revisions following activity
# (same rule as PLSmon). Repeated reports of one revision are not counted.
IDLE_REVISIONS_REQUIRED = 3

HEAD_ACTIONS = ("initialize", "move", "hold", "release")
HEAD_TOLERANCE_DEG = 0.05


class ScannerError(HardwareError):
    """Scanner communication or scan integrity error."""


class ScanPhase(str, Enum):
    """Progress of one scan job."""

    NONE = "NONE"
    STARTING = "STARTING"
    SCANNING = "SCANNING"
    FINALIZING = "FINALIZING"
    COPYING = "COPYING"  # scan ended and standstill confirmed, file not yet verified
    DONE = "DONE"
    FAILED = "FAILED"
    ABORTED = "ABORTED"


FINISHED_PHASES = (ScanPhase.NONE, ScanPhase.DONE, ScanPhase.FAILED, ScanPhase.ABORTED)


@dataclass(frozen=True)
class ScanSettings:
    """Scan window in scanner motor angles (degrees, as used by Z+F) and point density."""

    resolution: str
    quality: str
    hz_from_deg: float = 0.0
    hz_to_deg: float = 181.0
    v_from_deg: float = 20.0
    v_to_deg: float = 340.0

    @classmethod
    def from_payload(cls, payload: Any) -> ScanSettings:
        """Validate user input; raises ValueError with a message for the operator."""
        if not isinstance(payload, dict):
            raise ValueError("Scan-Einstellungen fehlen")
        angles: Dict[str, float] = {}
        for name in ("hz_from_deg", "hz_to_deg", "v_from_deg", "v_to_deg"):
            value = payload.get(name, getattr(cls, name))
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{name} muss eine Zahl sein")
            if not math.isfinite(value):
                raise ValueError(f"{name} muss endlich sein")
            angles[name] = float(value)
        if not 0.0 <= angles["hz_from_deg"] < angles["hz_to_deg"] <= 181.0:
            raise ValueError("Horizontalbereich: 0 ≤ Von < Bis ≤ 181° erforderlich")
        if not 0.0 <= angles["v_from_deg"] < angles["v_to_deg"] <= 360.0:
            raise ValueError("Vertikalbereich: 0 ≤ Von < Bis ≤ 360° erforderlich")
        return cls(
            resolution=str(payload.get("resolution", "")),
            quality=str(payload.get("quality", "")),
            **angles,
        )


@dataclass(frozen=True)
class ScannerInfo:
    """Device identity and the options it offers."""

    model: str
    serial_number: str
    resolutions: List[str]
    qualities: List[str]


@dataclass(frozen=True)
class ScannerStatus:
    """``active`` is None if the scanner did not report its activity."""

    revision: int
    active: Optional[bool]


@dataclass(frozen=True)
class HeadStatus:
    """Horizontal motor of the scan head. ``angle_deg`` is None until it is initialized."""

    angle_deg: Optional[float]
    moving: bool
    referenced: bool
    holding: bool


@dataclass(frozen=True)
class ScanResult:
    """Scanner-side result after finalizing a recording."""

    scan_name: str
    remote_path: str
    size_bytes: int
    complete: bool
    standstill: bool


class ScannerBackend(Protocol):
    """Blocking scanner access. Every call must return or raise within its own timeout."""

    def connect(self) -> ScannerInfo: ...

    def disconnect(self) -> None: ...

    def read_status(self) -> ScannerStatus: ...

    def start_scan(self, scan_name: str, settings: ScanSettings) -> None: ...

    def finalize_scan(self) -> ScanResult:
        """Close the recording after the scan ended and confirm standstill."""
        ...

    def stop(self) -> bool:
        """Abort any scan; True only if the scanner confirmed standstill."""
        ...

    def copy_scan(self, result: ScanResult, target_dir: Path) -> Path: ...

    def read_head(self) -> HeadStatus: ...

    def move_head(self, angle_deg: float) -> None:
        """Start turning to an absolute motor angle; returns without waiting."""
        ...

    def reference_head(self) -> None:
        """Start the motor initialization (it turns the head); returns without waiting."""
        ...

    def hold_head(self, enabled: bool) -> None:
        """Actively hold the current angle or release the motor."""
        ...


@dataclass(frozen=True)
class ScanJob:
    """Immutable snapshot of the current or last scan job."""

    scan_name: str = ""
    phase: ScanPhase = ScanPhase.NONE
    detail: str = ""
    step_idx: int = 0
    standstill_confirmed: bool = False
    remote_path: str = ""
    local_file: str = ""
    size_bytes: Optional[int] = None
    sha256: str = ""
    started_utc: str = ""
    ended_utc: str = ""
    phase_entered: float = field(default=0.0, compare=False)

    @property
    def finished(self) -> bool:
        return self.phase in FINISHED_PHASES


class _StopRequested(Exception):
    pass


class ScanRunner:
    """Owns the scanner backend; one worker thread runs a scan job or turns the head."""

    def __init__(
        self,
        backend: ScannerBackend,
        mode: str,
        poll_interval_s: float = 0.5,
        start_timeout_s: float = 60.0,
        scan_timeout_s: float = 1800.0,
        copy_timeout_s: float = 900.0,
        head_timeout_s: float = 180.0,
    ) -> None:
        self.mode = mode
        self._backend = backend
        self._poll_s = poll_interval_s
        self._start_timeout_s = start_timeout_s
        self._scan_timeout_s = scan_timeout_s
        self._copy_timeout_s = copy_timeout_s
        self._head_timeout_s = head_timeout_s
        # _lock protects the fields below and is never held during scanner I/O.
        self._lock = threading.Lock()
        # _io_lock serializes operator commands (connect/disconnect/ready check).
        self._io_lock = threading.Lock()
        self._info: Optional[ScannerInfo] = None
        self._job = ScanJob()
        self._head: Optional[HeadStatus] = None
        self._head_action = ""  # running head action, "" = none
        self._head_error = ""
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # --- Operator commands ---

    def connect(self) -> None:
        with self._io_lock:
            self._require_not_busy()
            info = self._backend.connect()
            head = self._backend.read_head()
            with self._lock:
                self._info = info
                self._head = head
                self._head_error = ""
        _LOGGER.info("Scanner connected: %s %s", info.model, info.serial_number)

    def disconnect(self) -> None:
        with self._io_lock:
            self._require_not_busy()
            with self._lock:
                self._info = None
            self._backend.disconnect()

    def require_ready(self, settings: Optional[ScanSettings] = None) -> None:
        """Raise unless the scanner is connected, idle and offers the chosen settings."""
        with self._io_lock:
            self._require_not_busy()
            with self._lock:
                info = self._info
            if info is None:
                raise ScannerError("Scanner ist nicht verbunden")
            try:
                status = self._backend.read_status()
            except Exception as exc:
                self._mark_disconnected()
                raise ScannerError(f"Scanner antwortet nicht: {exc}") from exc
        if status.active is not False:
            raise ScannerError("Scanner ist nicht nachweislich in Ruhe")
        if settings is not None:
            if settings.resolution not in info.resolutions:
                raise ScannerError(f"Auflösung nicht verfügbar: {settings.resolution!r}")
            if settings.quality not in info.qualities:
                raise ScannerError(f"Qualität nicht verfügbar: {settings.quality!r}")

    # --- Manual head alignment ---

    def start_head_action(
        self, action: str, angle_deg: Optional[float], permitted: Callable[[], bool]
    ) -> None:
        """Initialize, turn, hold or release the head in the worker thread.

        Initializing turns the head. A move does it first if it has not been done yet.
        ``permitted`` has the same meaning as in :meth:`start`.
        """
        if action not in HEAD_ACTIONS:
            raise ValueError(f"Unbekannter Motorbefehl: {action!r}")
        if action == "move" and (angle_deg is None or not 0.0 <= angle_deg <= 360.0):
            raise ValueError("Horizontalwinkel: 0 bis 360° erforderlich")
        with self._io_lock, self._lock:
            if not permitted():
                raise ScannerError("Motorbefehl verworfen: STOP wurde ausgelöst")
            if self._busy_locked():
                raise ScannerError("Scanner ist noch beschäftigt")
            if self._info is None or self._head is None:
                raise ScannerError("Scanner ist nicht verbunden")
            if action == "hold" and not self._head.referenced:
                raise ScannerError("Winkel noch unbekannt: zuerst den Motor initialisieren")
            self._stop = threading.Event()
            self._head_action = action
            self._head_error = ""
            self._thread = threading.Thread(
                target=self._run_head,
                args=(action, angle_deg, self._stop),
                name="scan-head",
                daemon=True,
            )
            self._thread.start()

    def request_head_stop(self) -> None:
        """Stop a manual rotation only; a scan job is left alone."""
        with self._lock:
            if self._head_action:
                self._stop.set()

    def _run_head(self, action: str, angle_deg: Optional[float], stop: threading.Event) -> None:
        error = ""
        try:
            self._turn_head(action, angle_deg, stop)
        except _StopRequested:
            error = "Drehung durch STOP abgebrochen"
        except Exception as exc:
            _LOGGER.error("Scan head action %s failed: %s", action, exc)
            error = str(exc)
        if error and not self._stop_scanner():
            error += " – Scannerzustand unbekannt"
            self._mark_disconnected()
        self._refresh_head()
        with self._lock:
            self._head_error = error
            self._head_action = ""

    def _turn_head(self, action: str, angle_deg: Optional[float], stop: threading.Event) -> None:
        if stop.is_set():
            raise _StopRequested
        if action in ("hold", "release"):
            self._backend.hold_head(action == "hold")
            if self._backend.read_head().holding != (action == "hold"):
                raise ScannerError("Halten oder Freigeben vom Scanner nicht bestätigt")
            return
        if action == "initialize" or not self._backend.read_head().referenced:
            self._backend.reference_head()
            if not self._wait_head_stopped(stop).referenced:
                raise ScannerError("Horizontalmotor konnte nicht initialisiert werden")
        if action == "initialize":
            return
        assert angle_deg is not None
        self._backend.move_head(angle_deg)
        angle = self._wait_head_stopped(stop).angle_deg
        if angle is None or abs(angle - angle_deg) > HEAD_TOLERANCE_DEG:
            raise ScannerError(f"Zielwinkel nicht erreicht (Ist {angle}°)")

    def _wait_head_stopped(self, stop: threading.Event) -> HeadStatus:
        deadline = time.monotonic() + self._head_timeout_s
        while True:
            if stop.wait(min(self._poll_s, 0.2)):
                raise _StopRequested
            head = self._backend.read_head()
            with self._lock:
                self._head = head
            if not head.moving:
                return head
            if time.monotonic() > deadline:
                raise ScannerError("Drehung nicht innerhalb des Zeitlimits beendet")

    def _refresh_head(self) -> None:
        """Update the displayed angle; without an answer it counts as unknown."""
        try:
            head: Optional[HeadStatus] = self._backend.read_head()
        except Exception as exc:
            _LOGGER.warning("Scan head position not available: %s", exc)
            head = None
        with self._lock:
            self._head = head

    # --- Scan jobs ---

    def start(
        self,
        scan_name: str,
        step_idx: int,
        settings: ScanSettings,
        target_dir: Path,
        permitted: Callable[[], bool],
        on_finished: Callable[[ScanJob], None],
    ) -> bool:
        """Start a job; returns False if a STOP intervened.

        ``permitted`` is evaluated under the lock that :meth:`request_stop` also takes.
        A STOP therefore either prevents the job or finds it running and stops it.
        """
        with self._lock:
            if not permitted():
                return False
            if self._busy_locked():
                raise ScannerError("Vorheriger Scan ist noch nicht abgeschlossen")
            if self._info is None:
                raise ScannerError("Scanner ist nicht verbunden")
            self._stop = threading.Event()
            self._job = ScanJob(
                scan_name=scan_name,
                phase=ScanPhase.STARTING,
                step_idx=step_idx,
                started_utc=utc_now_iso(),
                phase_entered=time.monotonic(),
            )
            self._thread = threading.Thread(
                target=self._run,
                args=(scan_name, settings, target_dir, self._stop, on_finished),
                name="scan-job",
                daemon=True,
            )
            self._thread.start()
        return True

    def request_stop(self) -> None:
        """Ask the running job to stop the scanner; returns immediately."""
        with self._lock:
            self._stop.set()

    def shutdown(self, timeout_s: float = 5.0) -> None:
        """Stop a running job, then release the scanner if the worker has ended."""
        self.request_stop()
        thread = self._thread
        if thread is not None:
            thread.join(timeout_s)
            if thread.is_alive():
                _LOGGER.error("Scan job did not end; scanner state is unknown")
                return
        try:
            self.disconnect()
        except Exception as exc:
            _LOGGER.warning("Scanner disconnect failed: %s", exc)

    def snapshot(self) -> ScanJob:
        with self._lock:
            return self._job

    def overdue(self, job: ScanJob) -> bool:
        """Independent watchdog in case a backend call does not return."""
        limits = {
            ScanPhase.STARTING: self._start_timeout_s,
            ScanPhase.SCANNING: self._scan_timeout_s,
            ScanPhase.FINALIZING: self._start_timeout_s,
            ScanPhase.COPYING: self._copy_timeout_s,
        }
        limit = limits.get(job.phase)
        return limit is not None and time.monotonic() - job.phase_entered > limit + 5.0

    def to_dict(self) -> Dict[str, Any]:
        with self._lock:
            info, job, busy = self._info, self._job, self._busy_locked()
            head = self._head if info is not None else None
            action, error = self._head_action, self._head_error
        return {
            "mode": self.mode,
            "connected": info is not None,
            "busy": busy,
            "info": asdict(info) if info is not None else None,
            "job": {
                "scan_name": job.scan_name,
                "phase": job.phase.value,
                "detail": job.detail,
                "standstill_confirmed": job.standstill_confirmed,
            },
            "head": {
                "angle_deg": head.angle_deg if head else None,
                "moving": bool(head and head.moving),
                "referenced": bool(head and head.referenced),
                "holding": bool(head and head.holding),
                "action": action,
                "error": error,
            },
        }

    # --- Internals ---

    def _busy_locked(self) -> bool:
        return not self._job.finished or self._head_action != ""

    def _require_not_busy(self) -> None:
        with self._lock:
            if self._busy_locked():
                raise ScannerError("Scanner ist noch beschäftigt")

    def _mark_disconnected(self) -> None:
        with self._lock:
            self._info = None

    def _update(self, **changes: Any) -> None:
        with self._lock:
            if "phase" in changes:
                changes["phase_entered"] = time.monotonic()
            self._job = replace(self._job, **changes)

    def _run(
        self,
        scan_name: str,
        settings: ScanSettings,
        target_dir: Path,
        stop: threading.Event,
        on_finished: Callable[[ScanJob], None],
    ) -> None:
        final: Dict[str, Any]
        try:
            self._scan_and_copy(scan_name, settings, target_dir, stop)
            final = {"phase": ScanPhase.DONE}
        except _StopRequested:
            final = {"phase": ScanPhase.ABORTED, "detail": "Scan durch STOP abgebrochen"}
        except Exception as exc:
            _LOGGER.error("Scan %s failed: %s", scan_name, exc)
            final = {"phase": ScanPhase.FAILED, "detail": str(exc)}

        if final["phase"] != ScanPhase.DONE and not self.snapshot().standstill_confirmed:
            final["standstill_confirmed"] = self._stop_scanner()
            if not final["standstill_confirmed"]:
                final["detail"] += " – Scannerzustand unbekannt"
                self._mark_disconnected()

        # Record first: a run may only continue once the scan is documented on disk.
        final.setdefault("ended_utc", self.snapshot().ended_utc or utc_now_iso())
        try:
            on_finished(replace(self.snapshot(), **final))
        except Exception as exc:
            _LOGGER.error("Scan record for %s could not be written: %s", scan_name, exc)
            final.update(
                phase=ScanPhase.FAILED, detail=f"Scan-Protokoll nicht gespeichert: {exc}"
            )
        self._refresh_head()  # a scan turns the head as well
        self._update(**final)

    def _stop_scanner(self) -> bool:
        try:
            return self._backend.stop() is True
        except Exception as exc:
            _LOGGER.error("Scanner stop not confirmed: %s", exc)
            return False

    def _scan_and_copy(
        self, scan_name: str, settings: ScanSettings, target_dir: Path, stop: threading.Event
    ) -> None:
        if self._backend.read_status().active is not False:
            raise ScannerError("Scanner war vor dem Start nicht in Ruhe")
        if stop.is_set():
            raise _StopRequested
        self._backend.start_scan(scan_name, settings)
        self._wait_for_scan_end(stop)

        self._update(phase=ScanPhase.FINALIZING)
        result = self._backend.finalize_scan()
        if not result.standstill:
            raise ScannerError("Scanner hat den Stillstand nicht bestätigt")
        self._update(
            standstill_confirmed=True,
            remote_path=result.remote_path,
            ended_utc=utc_now_iso(),
        )
        if result.scan_name != scan_name:
            raise ScannerError(f"Unerwarteter Scanname vom Scanner: {result.scan_name!r}")
        if not result.complete:
            raise ScannerError("Scan ist unvollständig")
        if stop.is_set():
            raise _StopRequested

        self._update(phase=ScanPhase.COPYING)
        target_dir.mkdir(parents=True, exist_ok=True)
        local = self._backend.copy_scan(result, target_dir)
        size = local.stat().st_size
        if size == 0 or size != result.size_bytes:
            raise ScannerError(f"Dateikopie unvollständig ({size} von {result.size_bytes} Byte)")
        digest = hashlib.sha256()
        with local.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        self._update(local_file=local.name, size_bytes=size, sha256=digest.hexdigest())
        if stop.is_set():
            raise _StopRequested

    def _wait_for_scan_end(self, stop: threading.Event) -> None:
        begin = time.monotonic()
        seen_active = False
        idle_count = 0
        last_revision: Optional[int] = None
        while True:
            if stop.wait(self._poll_s):
                raise _StopRequested
            elapsed = time.monotonic() - begin
            if not seen_active and elapsed > self._start_timeout_s:
                raise ScannerError("Scanner hat den Scan nicht begonnen (Zeitlimit)")
            if elapsed > self._start_timeout_s + self._scan_timeout_s:
                raise ScannerError("Scan nicht innerhalb des Zeitlimits beendet")
            status = self._backend.read_status()
            if status.revision == last_revision:
                continue
            last_revision = status.revision
            if status.active is True:
                if not seen_active:
                    seen_active = True
                    self._update(phase=ScanPhase.SCANNING)
                idle_count = 0
            elif status.active is False and seen_active:
                idle_count += 1
                if idle_count >= IDLE_REVISIONS_REQUIRED:
                    return


class MockScannerBackend:
    """In-memory scanner simulator with fault injection.

    It writes clearly marked simulation files, never files that look like real scans.
    """

    def __init__(self, scan_duration_s: float = 4.0, head_speed_deg_s: float = 30.0) -> None:
        self.scan_duration_s = scan_duration_s
        self.head_speed_deg_s = head_speed_deg_s
        self._lock = threading.Lock()
        self._connected = False
        self._revision = 0
        self._scan_started: Optional[float] = None
        self._scan_name = ""
        self._settings: Optional[ScanSettings] = None
        # Simulated head: after power-on the motor is not initialized.
        self._head_angle = 143.672
        self._head_target = self._head_angle
        self._head_time = 0.0
        self._head_referencing = False
        self._head_referenced = False
        self._head_holding = False
        # Fault injection
        self.connection_lost = False
        self.never_starts = False
        self.never_ends = False
        self.partial_scan = False
        self.wrong_name = False
        self.copy_fails = False
        self.copy_truncated = False
        self.stop_unconfirmed = False
        self.frozen_revision = False
        self.copy_delay_s = 0.0
        # Instrumentation
        self.started_scans: List[str] = []
        self.stop_count = 0

    def _check(self) -> None:
        if self.connection_lost or not self._connected:
            self._connected = False
            raise ScannerError("Verbindung zum Scanner verloren (Simulation)")

    def _active(self) -> bool:
        if self._scan_started is None or self.never_starts:
            return False
        return self.never_ends or time.monotonic() - self._scan_started < self.scan_duration_s

    def connect(self) -> ScannerInfo:
        with self._lock:
            if self.connection_lost:
                raise ScannerError("Scanner nicht erreichbar (Simulation)")
            self._connected = True
        return ScannerInfo(
            model="Simulator",
            serial_number="SIM-0001",
            resolutions=["middle", "high", "superhigh"],
            qualities=["low", "normal", "high"],
        )

    def disconnect(self) -> None:
        with self._lock:
            self._connected = False

    def read_status(self) -> ScannerStatus:
        with self._lock:
            self._check()
            self._advance_head()
            active = self._active() or self._head_angle != self._head_target
            if active or not self.frozen_revision:
                self._revision += 1
            return ScannerStatus(revision=self._revision, active=active)

    def start_scan(self, scan_name: str, settings: ScanSettings) -> None:
        with self._lock:
            self._check()
            if self._active():
                raise ScannerError("Scan läuft bereits (Simulation)")
            self._head_angle = self._head_target = settings.hz_to_deg  # where the scan ends
            self._scan_name = scan_name
            self._settings = settings
            self._scan_started = time.monotonic()
            self.started_scans.append(scan_name)

    def _payload(self) -> bytes:
        content = {
            "SIMULATION": "Keine echten Messdaten",
            "scan_name": self._scan_name,
            "settings": asdict(self._settings) if self._settings else None,
        }
        return (json.dumps(content, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    def finalize_scan(self) -> ScanResult:
        with self._lock:
            self._check()
            return ScanResult(
                scan_name="anderer_scan" if self.wrong_name else self._scan_name,
                remote_path=f"/simulation/{self._scan_name}",
                size_bytes=len(self._payload()),
                complete=not self.partial_scan,
                standstill=not self._active() and not self.stop_unconfirmed,
            )

    def stop(self) -> bool:
        with self._lock:
            self.stop_count += 1
            self._check()
            if self.stop_unconfirmed:
                return False
            self._scan_started = None
            self._advance_head()
            self._head_target = self._head_angle
            self._head_referencing = False
            return True

    def _advance_head(self) -> None:
        now = time.monotonic()
        step = self.head_speed_deg_s * (now - self._head_time)
        self._head_time = now
        delta = self._head_target - self._head_angle
        if abs(delta) > step:
            self._head_angle += math.copysign(step, delta)
            return
        self._head_angle = self._head_target
        if self._head_referencing:
            self._head_referencing = False
            self._head_referenced = True

    def read_head(self) -> HeadStatus:
        with self._lock:
            self._check()
            self._advance_head()
            return HeadStatus(
                angle_deg=round(self._head_angle, 3) if self._head_referenced else None,
                moving=self._head_angle != self._head_target,
                referenced=self._head_referenced,
                holding=self._head_holding,
            )

    def move_head(self, angle_deg: float) -> None:
        with self._lock:
            self._check()
            self._advance_head()
            self._head_target = angle_deg

    def reference_head(self) -> None:
        with self._lock:
            self._check()
            self._advance_head()
            self._head_referenced = False
            self._head_referencing = True
            self._head_target = 0.0

    def hold_head(self, enabled: bool) -> None:
        with self._lock:
            self._check()
            self._head_holding = enabled

    def copy_scan(self, result: ScanResult, target_dir: Path) -> Path:
        time.sleep(self.copy_delay_s)
        with self._lock:
            self._check()
            if self.copy_fails:
                raise ScannerError("Dateikopie fehlgeschlagen (Simulation)")
            data = self._payload()
        target = target_dir / f"{result.scan_name}.simulation.json"
        with target.open("xb") as handle:  # never overwrite existing scans
            handle.write(data[:-1] if self.copy_truncated else data)
        return target

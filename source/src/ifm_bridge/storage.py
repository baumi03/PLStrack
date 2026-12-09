"""Non-overwritable CSV/JSON measurement run storage and rotating logging setup."""

from __future__ import annotations

import csv
import json
import logging
import re
import subprocess
import sys
import threading
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from ifm_bridge import __version__
from ifm_bridge.hal import utc_now_iso

CSV_COLUMNS: List[str] = [
    "step_idx",
    "run_id",
    "target_id",
    "scan_id",
    "nominal_pos_mm",
    "stage_reported_pos_mm",
    "ifm_pre_mm",
    "ifm_post_mm",
    "ifm_delta_drift_mm",
    "settle_sigma_mm",
    "temp_pre_c",
    "pressure_pre_hpa",
    "rh_pre_pct",
    "n_air_pre",
    "temp_post_c",
    "pressure_post_hpa",
    "rh_post_pct",
    "n_air_post",
    "beam_strength_min_pct",
    "step_status",
    "timestamp_pre_utc",
    "timestamp_post_utc",
]


SCAN_CSV_COLUMNS: List[str] = [
    "step_idx",
    "scan_name",
    "scan_status",
    "standstill_confirmed",
    "remote_path",
    "local_file",
    "size_bytes",
    "sha256",
    "started_utc",
    "ended_utc",
    "detail",
]


class RingBufferLogHandler(logging.Handler):
    """Thread-safe in-memory ring buffer storing recent log lines for the UI console."""

    def __init__(self, maxlen: int = 120) -> None:
        super().__init__()
        self._buf: Deque[str] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        with self._lock:
            self._buf.append(msg)

    def get_lines(self, limit: int = 60) -> List[str]:
        with self._lock:
            return list(self._buf)[-max(1, int(limit)) :]


_RING_HANDLER: Optional[RingBufferLogHandler] = None


def get_recent_log_lines(limit: int = 60) -> List[str]:
    """Return recent formatted log lines from the in-memory UI ring buffer."""
    if _RING_HANDLER is None:
        return []
    return _RING_HANDLER.get_lines(limit=limit)


def configure_logging(
    log_dir: Path,
    max_bytes: int = 5 * 1024 * 1024,
    backup_count: int = 5,
) -> Path:
    """Configure central rotating file logging and in-memory ring buffer for ``ifm_bridge``."""
    global _RING_HANDLER
    target_dir = Path(log_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = target_dir / "bridge.log"

    logger = logging.getLogger("ifm_bridge")
    logger.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    if _RING_HANDLER is None:
        _RING_HANDLER = RingBufferLogHandler(maxlen=150)
        _RING_HANDLER.setFormatter(formatter)
        logger.addHandler(_RING_HANDLER)

    resolved_target = str(log_file.resolve())
    for handler in logger.handlers:
        if (
            isinstance(handler, RotatingFileHandler)
            and str(Path(handler.baseFilename).resolve()) == resolved_target
        ):
            return log_file

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return log_file


def detect_git_commit() -> Optional[str]:
    """Return the HEAD commit of the software repository, None without git.

    The data folder lies outside the repository, so look next to the EXE or this file.
    """
    program = sys.executable if getattr(sys, "frozen", False) else __file__
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(Path(program).resolve().parent),
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip()
    return sha if sha else None


def make_run_id(target_color: str) -> str:
    """Create UTC run identifier YYYYMMDD_HHMMSS_<target_color>."""
    from datetime import datetime, timezone

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{stamp}_{target_color}"


MANUAL_CSV_COLUMNS: List[str] = [
    "point_idx",
    "label",
    "timestamp_utc",
    "stage_pos_mm",
    "ifm_distance_mm",
    "beam_strength_pct",
    "is_beam_valid",
    "temp_c",
    "pressure_hpa",
    "rh_pct",
    "n_air",
]


_SAFE_PROJECT_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_project_id(name: str) -> str:
    """Convert a human-readable project name into a safe directory identifier."""
    cleaned = _SAFE_PROJECT_RE.sub("_", name.strip()).strip("._-")
    if not cleaned:
        raise ValueError("Project name must contain at least one letter or digit")
    return cleaned[:64]


class ProjectManager:
    """Manages isolated project folders under ``data_dir/projects/<project_id>/``."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = Path(data_dir)
        self._projects_root = self._data_dir / "projects"
        self._projects_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def ensure_default_project(self) -> Dict[str, Any]:
        """Ensure a default project exists and return its metadata."""
        existing = self.list_projects()
        if existing:
            return existing[0]
        return self.create_project("Standard", description="Standard-Laborprojekt")

    def create_project(self, name: str, description: str = "") -> Dict[str, Any]:
        """Create a new non-overwritable project folder with ``project.json``."""
        display_name = name.strip()
        if not display_name:
            raise ValueError("Project name must not be empty")
        project_id = sanitize_project_id(display_name)

        with self._lock:
            proj_dir = self._projects_root / project_id
            if proj_dir.exists():
                raise FileExistsError(f"Project '{project_id}' already exists")
            (proj_dir / "raw" / "runs").mkdir(parents=True, exist_ok=False)
            (proj_dir / "raw" / "manual").mkdir(parents=True, exist_ok=True)
            meta: Dict[str, Any] = {
                "project_id": project_id,
                "name": display_name,
                "description": description.strip(),
                "created_utc": utc_now_iso(),
                "path": str(proj_dir),
            }
            (proj_dir / "project.json").write_text(
                json.dumps(meta, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            return meta

    def list_projects(self) -> List[Dict[str, Any]]:
        """List all projects sorted by creation time (newest first, default fallback)."""
        with self._lock:
            items: List[Dict[str, Any]] = []
            if not self._projects_root.is_dir():
                return items
            for child in sorted(self._projects_root.iterdir()):
                if not child.is_dir():
                    continue
                meta_file = child / "project.json"
                if meta_file.is_file():
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                        meta["path"] = str(child)
                        items.append(meta)
                        continue
                    except (OSError, json.JSONDecodeError):
                        pass
                items.append(
                    {
                        "project_id": child.name,
                        "name": child.name,
                        "description": "",
                        "created_utc": "",
                        "path": str(child),
                    }
                )
            return items

    def get_project_dir(self, project_id: str) -> Path:
        """Return validated project directory path for ``project_id``."""
        safe_id = sanitize_project_id(project_id)
        proj_dir = self._projects_root / safe_id
        if not proj_dir.is_dir():
            raise FileNotFoundError(f"Project '{safe_id}' does not exist")
        return proj_dir

    @staticmethod
    def list_artifacts(base_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
        """List saved sequence runs, manual CSVs and zero point checks inside ``base_dir/raw/``."""
        runs: List[Dict[str, Any]] = []
        manual: List[Dict[str, Any]] = []
        homing: List[Dict[str, Any]] = []

        runs_dir = Path(base_dir) / "raw" / "runs"
        if runs_dir.is_dir():
            for child in sorted(runs_dir.iterdir(), reverse=True):
                csv_f = child / "sequence.csv"
                if child.is_dir() and csv_f.is_file():
                    rows = max(0, len(csv_f.read_text(encoding="utf-8").splitlines()) - 1)
                    runs.append({"name": child.name, "rows": rows, "path": str(child)})

        manual_dir = Path(base_dir) / "raw" / "manual"
        if manual_dir.is_dir():
            for f in sorted(manual_dir.glob("*.csv"), reverse=True):
                rows = max(0, len(f.read_text(encoding="utf-8").splitlines()) - 1)
                manual.append({"name": f.name, "rows": rows, "path": str(f)})

        homing_dir = Path(base_dir) / "raw" / "homing"
        if homing_dir.is_dir():
            for f in sorted(homing_dir.glob("homing_check_*.csv"), reverse=True):
                rows = max(0, len(f.read_text(encoding="utf-8").splitlines()) - 1)
                homing.append({"name": f.name, "rows": rows, "path": str(f)})

        return {"runs": runs[:25], "manual": manual[:25], "homing": homing[:25]}


class ManualMeasurementStorage:
    """Non-overwritable CSV writer for ad-hoc manual single-point measurements."""

    def __init__(self, csv_path: Path) -> None:
        self.csv_path = csv_path
        self._lock = threading.Lock()

    @classmethod
    def create(cls, data_dir: Path) -> ManualMeasurementStorage:
        """Create a new unique CSV file under ``data_dir/raw/manual/``."""
        from datetime import datetime, timezone

        manual_dir = Path(data_dir) / "raw" / "manual"
        manual_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        candidate = manual_dir / f"manual_{stamp}.csv"
        suffix = 1
        while candidate.exists():
            candidate = manual_dir / f"manual_{stamp}_{suffix:02d}.csv"
            suffix += 1
        with candidate.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=MANUAL_CSV_COLUMNS)
            writer.writeheader()
        return cls(candidate)

    def append_measurement(self, row: Dict[str, Any]) -> None:
        """Append one manual measurement row and flush to disk."""
        sanitized = {col: row.get(col, "") for col in MANUAL_CSV_COLUMNS}
        with self._lock:
            with self.csv_path.open("a", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=MANUAL_CSV_COLUMNS)
                writer.writerow(sanitized)
                fh.flush()


HOMING_CHECK_CSV_COLUMNS = [
    "run",
    "timestamp_utc",
    "start_target_mm",
    "stage_at_start_mm",
    "ifm_at_start_mm",
    "ifm_sd_at_start_um",
    "stage_at_home_mm",
    "ifm_at_home_mm",
    "home_deviation_um",
    "ifm_sd_at_home_um",
    "home_duration_s",
    "is_homed",
    "beam_min_pct",
    "temp_c",
    "pressure_hpa",
    "rh_pct",
]


class HomingCheckStorage:
    """Non-overwritable writer for a zero point check: one CSV row per reference run."""

    def __init__(self, csv_path: Path) -> None:
        self.csv_path = csv_path
        self.summary_path = csv_path.with_suffix(".json")
        self._lock = threading.Lock()

    @classmethod
    def create(cls, data_dir: Path) -> HomingCheckStorage:
        """Create a new unique CSV file under ``data_dir/raw/homing/``."""
        from datetime import datetime, timezone

        homing_dir = Path(data_dir) / "raw" / "homing"
        homing_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        candidate = homing_dir / f"homing_check_{stamp}.csv"
        suffix = 1
        while candidate.exists() or candidate.with_suffix(".json").exists():
            candidate = homing_dir / f"homing_check_{stamp}_{suffix:02d}.csv"
            suffix += 1
        with candidate.open("w", newline="", encoding="utf-8") as fh:
            csv.DictWriter(fh, fieldnames=HOMING_CHECK_CSV_COLUMNS).writeheader()
        return cls(candidate)

    def append_row(self, row: Dict[str, Any]) -> None:
        """Append one reference run and flush to disk."""
        sanitized = {col: row.get(col, "") for col in HOMING_CHECK_CSV_COLUMNS}
        with self._lock:
            with self.csv_path.open("a", newline="", encoding="utf-8") as fh:
                csv.DictWriter(fh, fieldnames=HOMING_CHECK_CSV_COLUMNS).writerow(sanitized)
                fh.flush()

    def write_summary(self, summary: Dict[str, Any]) -> None:
        """Write the parameters and result once, when the check has ended."""
        with self._lock:
            if self.summary_path.exists():
                raise FileExistsError(f"{self.summary_path} already exists")
            record = {**summary, "software_version": __version__}
            self.summary_path.write_text(
                json.dumps(record, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )


class RunStorage:
    """Non-overwritable raw run writer producing ``metadata.json`` and ``sequence.csv``."""

    def __init__(self, run_dir: Path, run_id: str) -> None:
        self.run_dir = run_dir
        self.run_id = run_id
        self.metadata_path = run_dir / "metadata.json"
        self.csv_path = run_dir / "sequence.csv"
        # Only created for automatic scans; sequence.csv keeps its format.
        self.scans_csv_path = run_dir / "scans.csv"
        self.scans_dir = run_dir / "scans"
        self._lock = threading.Lock()

    @classmethod
    def create_run(
        cls,
        data_dir: Path,
        os_path: str,
        target_color: str,
        operator: str,
        sign_relative_to_tls: int,
        abbe_offset_mm: Dict[str, float],
        target_id: Optional[str] = None,
        calibration_ref_id: Optional[str] = None,
        run_id: Optional[str] = None,
        git_commit: Optional[str] = None,
        scanner_metadata: Optional[Dict[str, Any]] = None,
        pls_pillar: Optional[str] = None,
    ) -> RunStorage:
        """Create a brand-new run folder; raises FileExistsError if it already exists."""
        resolved_run_id = run_id if run_id is not None else make_run_id(target_color)
        run_dir = Path(data_dir) / "raw" / "runs" / resolved_run_id

        # Non-overwritable invariant: parents created if needed, final dir must not exist.
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        run_dir.mkdir(exist_ok=False)

        resolved_target_id = target_id.strip() if target_id and target_id.strip() else target_color
        resolved_calib_id = (
            calibration_ref_id.strip()
            if calibration_ref_id and calibration_ref_id.strip()
            else "uncalibrated"
        )
        resolved_commit = git_commit if git_commit is not None else detect_git_commit()

        metadata: Dict[str, Any] = {
            "run_id": resolved_run_id,
            "created_utc": utc_now_iso(),
            "os_path": os_path,
            "target_id": resolved_target_id,
            "target_color": target_color,
            "sign_relative_to_tls": int(sign_relative_to_tls),
            "calibration_ref_id": resolved_calib_id,
            "abbe_offset_mm": {
                "hy": float(abbe_offset_mm.get("hy", 0.0)),
                "hz": float(abbe_offset_mm.get("hz", 0.0)),
            },
            "operator": operator.strip(),
            "software_version": __version__,
            "git_commit": resolved_commit,
        }
        if pls_pillar is not None:
            metadata["pls_pillar"] = pls_pillar
        if scanner_metadata is not None:
            metadata["scanner"] = scanner_metadata

        storage = cls(run_dir=run_dir, run_id=resolved_run_id)
        storage.metadata_path.write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        with storage.csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(CSV_COLUMNS)
            handle.flush()

        return storage

    def append_step(self, row: Dict[str, Any]) -> None:
        """Append one measurement/retry/abort row to sequence.csv and flush immediately."""
        formatted = []
        for col in CSV_COLUMNS:
            val = row.get(col)
            formatted.append("" if val is None else val)

        with self._lock:
            with self.csv_path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(formatted)
                handle.flush()

    def append_scan(self, row: Dict[str, Any]) -> None:
        """Append one scan attempt (successful or not) to scans.csv."""
        with self._lock:
            is_new = not self.scans_csv_path.exists()
            with self.scans_csv_path.open("a", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                if is_new:
                    writer.writerow(SCAN_CSV_COLUMNS)
                writer.writerow(
                    ["" if row.get(col) is None else row[col] for col in SCAN_CSV_COLUMNS]
                )
                handle.flush()

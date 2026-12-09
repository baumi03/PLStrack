"""PLStrack: interferometer, Phytron stage and PLS automation for the calibration track."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict

# Single source of the version: pyproject.toml, window title and run metadata read it.
__version__ = "0.1.0"

_LOGGER = logging.getLogger("ifm_bridge")


def load_config(config_path: Path, mock_override: bool = False) -> Dict[str, Any]:
    """Load and validate bridge JSON configuration, resolving relative paths."""
    resolved_path = Path(config_path).resolve()
    raw_text = resolved_path.read_text(encoding="utf-8-sig")
    config: Dict[str, Any] = json.loads(raw_text)

    base_dir = resolved_path.parent
    for key in ("data_dir", "log_dir"):
        raw_val = config.get(key)
        if not isinstance(raw_val, str) or not raw_val.strip():
            raise ValueError(f"Configuration key '{key}' must be a non-empty path string")
        path_val = Path(raw_val)
        if not path_val.is_absolute():
            path_val = (base_dir / path_val).resolve()
        config[key] = str(path_val)

    dll_val = config.get("e1735a_dll_path")
    if isinstance(dll_val, str) and dll_val.strip():
        dll_path = Path(dll_val)
        if not dll_path.is_absolute():
            config["e1735a_dll_path"] = str((base_dir / dll_path).resolve())

    soft_limits = config.get("soft_limits_mm")
    if (
        not isinstance(soft_limits, list)
        or len(soft_limits) != 2
        or float(soft_limits[0]) >= float(soft_limits[1])
    ):
        raise ValueError(
            "Configuration key 'soft_limits_mm' must be [min_mm, max_mm] with min < max"
        )

    sign = config.get("sign_relative_to_tls", 1)
    if sign not in (-1, 1):
        raise ValueError("Configuration key 'sign_relative_to_tls' must be -1 or 1")

    serial_timeout_ms = float(config.get("serial_timeout_ms", 50))
    if serial_timeout_ms <= 0:
        raise ValueError("Configuration key 'serial_timeout_ms' must be positive")
    if serial_timeout_ms > 50:
        _LOGGER.warning(
            "serial_timeout_ms=%.1f exceeds recommended <= 50 ms bound for fast ESTOP",
            serial_timeout_ms,
        )

    if mock_override:
        config["os_path"] = "mock"
        config["interferometer_mode"] = "mock"
        config["stage_mode"] = "mock"
        config["env_mode"] = "mock"
        config["scanner_mode"] = "mock"

    return config


__all__ = ["__version__", "load_config"]

"""Unit tests for real hardware HAL adapters (Phytron, Agilent E1735A, W&T Webthermograph)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Dict, List

import pytest

from ifm_bridge import load_config
from ifm_bridge.adapters import (
    EC_LASEROFF,
    EC_MEASIGLOST,
    EC_NOERROR,
    EC_NORETURN,
    OP_AIRPRES,
    OP_AIRTEMP,
    OP_DEADPATH,
    OP_LASERSENSE,
    OP_MATEXPN,
    OP_RELHUMI,
    OP_WAVELENGTH,
    SHORT_STATUS_ANY_ERROR,
    SHORT_STATUS_COLDSTART,
    SHORT_STATUS_ELECTRIC_FAILURE,
    SHORT_STATUS_INITIATOR_MINUS,
    SHORT_STATUS_INITIATOR_PLUS,
    SHORT_STATUS_RUNNING,
    E1735AInterferometerBackend,
    PhytronStageBackend,
    StaticEnvironmentBackend,
    WuTEnvironmentBackend,
    compose_phytron_telegram,
    compute_phytron_checksum,
    parse_phytron_telegram,
    parse_wut_single_response,
)
from ifm_bridge.hal import HardwareError
from ifm_bridge.server import build_controller_from_config


def _make_rx(short_status: int, opt_data: str = "", addr: str = "0") -> bytes:
    """Build a valid Phytron RX telegram matching De.Mag.LK5.Telegram."""
    body = f"{addr}{short_status:02X}:{opt_data}:".encode("ascii")
    cs = compute_phytron_checksum(body)
    return b"\x02" + body + f"{cs:02X}".encode("ascii") + b"\x03"


class _FakeSerial:
    """In-memory serial double simulating the Phytron stepper controller."""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.written: List[bytes] = []
        self.closed = False
        self.steps = 0
        self.short_status = 0x00
        self.next_reply_override: bytes = b""
        self._rx_buf = b""

    def reset_input_buffer(self) -> None:
        self._rx_buf = b""

    def write(self, data: bytes) -> int:
        self.written.append(data)
        if self.next_reply_override:
            self._rx_buf = self.next_reply_override
            self.next_reply_override = b""
            return len(data)
        text = data[1:-3].decode("ascii")
        if text.startswith("0PC?"):
            self._rx_buf = _make_rx(self.short_status, str(self.steps))
        elif text.startswith("0GA"):
            self.steps = int(text[3:].rstrip(":"))
            self._rx_buf = _make_rx(self.short_status, "")
        elif text.startswith("0GR"):
            self.steps += int(text[3:].rstrip(":"))
            self._rx_buf = _make_rx(self.short_status, "")
        elif text.startswith("0GI"):
            self.steps = 0
            self._rx_buf = _make_rx(self.short_status, "")
        else:
            self._rx_buf = _make_rx(self.short_status, "")
        return len(data)

    def flush(self) -> None:
        pass

    def read_until(self, expected: bytes = b"\x03") -> bytes:
        del expected
        out = self._rx_buf
        self._rx_buf = b""
        return out

    def close(self) -> None:
        self.closed = True


class _FakeE1735ADLL:
    """In-memory fake matching the 32-bit Agilent E1735A.DLL C exports."""

    def __init__(self, device_count: int = 1) -> None:
        self.device_count = device_count
        self.selected_device = -1
        self.triggers = 0
        self.optics = -1
        self.params: Dict[int, float] = {}
        self.sample_mm = 0.0
        self.beam_strength = 82.5
        self.last_error = EC_NOERROR
        self.reset_calls = 0

    def E1735A_ReadDeviceCount(self) -> int:
        return self.device_count

    def E1735A_SelectDevice(self, idx: int) -> bool:
        self.selected_device = idx
        return idx < self.device_count

    def E1735A_ResetDevice(self) -> bool:
        self.reset_calls += 1
        self.sample_mm = 0.0
        return True

    def E1735A_ReadLastError(self) -> int:
        return self.last_error

    def E1735A_ReadSample(self) -> float:
        return self.sample_mm

    def E1735A_ReadBeamStrength(self) -> float:
        return self.beam_strength

    def E1735A_SetSampleTriggers(self, mask: int) -> bool:
        self.triggers = mask
        return True

    def E1735A_SetOptics(self, optics: int) -> bool:
        self.optics = optics
        return True

    def E1735A_SetParameter(self, idx: int, val: float) -> bool:
        self.params[idx] = val
        return True

    def E1735A_GetParameter(self, idx: int) -> float:
        return self.params.get(idx, 0.0)


def test_phytron_telegram_codec_matches_de_mag_motor_dll() -> None:
    # Verified XOR checksum: b"0H?:" -> 0x30 ^ 0x48 ^ 0x3F ^ 0x3A == 0x7D
    stop_frame = compose_phytron_telegram("0H", "?")
    assert stop_frame == b"\x020H?:7D\x03"

    rx = _make_rx(SHORT_STATUS_RUNNING, "-72745")
    parsed = parse_phytron_telegram(rx)
    assert parsed.device_address == "0"
    assert parsed.short_status == SHORT_STATUS_RUNNING
    assert parsed.optional_data == "-72745"

    # Tampered checksum must raise HardwareError
    corrupted = rx[:-2] + b"0\x03"
    with pytest.raises(HardwareError, match="checksum"):
        parse_phytron_telegram(corrupted)

    # Invalid framing must raise HardwareError
    with pytest.raises(HardwareError, match="framing"):
        parse_phytron_telegram(b"BAD")


def test_phytron_stage_backend_commands_scaling_and_status() -> None:
    fake = _FakeSerial()
    stage = PhytronStageBackend(
        port="COM1",
        baudrate=28800,
        serial_timeout_ms=50.0,
        mm_per_step=0.00549863,
        step_sign=-1,
        home_direction="-",
        serial_factory=lambda **kw: fake,
    )

    info = stage.connect()
    assert info["backend"] == "phytron"
    assert fake.written[-1] == compose_phytron_telegram("0PC", "?")

    # Verified against real LK5.Debug.log: 400 mm -> -72745 steps
    # 0PF counts full steps: 11 mm/s / (0.00549863 mm * 8) = 250
    stage.move_absolute(400.0, speed_mm_s=11.0)
    assert compose_phytron_telegram("0PF", "250") in fake.written
    assert compose_phytron_telegram("0GA", "-72745") in fake.written

    status = stage.read_status()
    assert status.position_mm == pytest.approx(400.0, abs=0.01)
    assert status.is_moving is False
    assert status.limit_min_hit is False
    assert status.limit_max_hit is False
    assert status.fault_code == 0

    # Jog relative +40 mm -> -7275 steps (matches real log 40mm = -7275steps)
    stage.jog(40.0, speed_mm_s=5.5)
    assert compose_phytron_telegram("0PF", "125") in fake.written
    assert compose_phytron_telegram("0GR", "-7275") in fake.written

    # Home lifecycle: Running -> stopped without fault sets is_homed=True
    fake.short_status = SHORT_STATUS_RUNNING
    stage.home()
    assert compose_phytron_telegram("0GI-", "?") in fake.written
    assert stage.read_status().is_moving is True
    assert stage.read_status().is_homed is False

    fake.short_status = 0x00
    homed_status = stage.read_status()
    assert homed_status.is_moving is False
    assert homed_status.is_homed is True

    # End-switches, electric failure, and coldstart mapping
    fake.short_status = (
        SHORT_STATUS_INITIATOR_MINUS
        | SHORT_STATUS_INITIATOR_PLUS
        | SHORT_STATUS_ELECTRIC_FAILURE
        | SHORT_STATUS_COLDSTART
    )
    fault_status = stage.read_status()
    assert fault_status.limit_min_hit is True
    assert fault_status.limit_max_hit is True
    assert fault_status.fault_code == SHORT_STATUS_ELECTRIC_FAILURE
    assert fault_status.is_homed is False

    # Priority emergency stop sends 0H?:7D directly
    stage.emergency_stop()
    assert fake.written[-1] == b"\x020H?:7D\x03"

    # ClearInitiator sends 0CI? telegram
    stage.clear_initiator()
    assert fake.written[-1] == compose_phytron_telegram("0CI", "?")

    # Manual freerun (0PF + 0GF+ / 0GF-) and manual stop (0H?)
    stage.freerun("+", 11.0)
    assert fake.written[-2] == compose_phytron_telegram("0PF", "250")
    assert fake.written[-1] == compose_phytron_telegram("0GF+", "?")
    stage.freerun("-", 1.0)  # below the slowest frequency: clamped to phytron_min_freq_hz
    assert fake.written[-2] == compose_phytron_telegram("0PF", "100")
    assert fake.written[-1] == compose_phytron_telegram("0GF-", "?")
    stage.stop_motion()
    assert fake.written[-1] == b"\x020H?:7D\x03"

    stage.disconnect()
    assert fake.closed is True


def test_phytron_status_bits_measured_on_lab_controller() -> None:
    """Short status bytes recorded on the real controller on 2026-12-09."""
    fake = _FakeSerial()
    stage = PhytronStageBackend(home_direction="+", serial_factory=lambda **kw: fake)
    stage.connect()

    fake.short_status = 0x01  # 0GR / 0GF in progress
    assert stage.read_status().is_moving is True

    fake.short_status = 0x43  # driving onto the plus initiator
    status = stage.read_status()
    assert status.limit_max_hit and not status.limit_min_hit
    assert status.fault_code == SHORT_STATUS_ANY_ERROR

    fake.short_status = 0x24  # resting on the minus initiator after a refused telegram
    status = stage.read_status()
    assert status.limit_min_hit and not status.limit_max_hit
    assert not status.is_moving

    fake.short_status = 0x20  # refused telegram only: no fault, no limit
    status = stage.read_status()
    assert status.fault_code == 0
    assert not (status.limit_min_hit or status.limit_max_hit or status.is_moving)


def test_phytron_homing_waits_for_the_axis_to_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeSerial()
    stage = PhytronStageBackend(home_direction="+", serial_factory=lambda **kw: fake)
    stage.connect()
    fake.short_status = 0x00
    stage.home()
    fake.steps = 115000  # the fake zeroes on 0GI, the real counter only at the initiator
    # The controller has not reported "running" yet: the start must not count as done.
    status = stage.read_status()
    assert status.is_homed is False

    fake.short_status = 0x01
    fake.steps = 40000
    assert stage.read_status().is_homed is False

    fake.short_status = 0x43  # initiator contact during homing is expected
    status = stage.read_status()
    assert status.fault_code == 0 and not status.limit_max_hit

    fake.short_status = 0x00
    fake.steps = 0  # the controller zeroes its counter at the initiator
    status = stage.read_status()
    assert status.is_homed is True
    assert status.position_mm == pytest.approx(0.0)

    # Already on the initiator: no motion at all, done after the grace time.
    stage.home()
    clock = [time.monotonic() + 5.0]
    monkeypatch.setattr("ifm_bridge.adapters.time.monotonic", lambda: clock[0])
    assert stage.read_status().is_homed is True


def test_phytron_speed_uses_eight_counter_steps_per_frequency_unit() -> None:
    stage = PhytronStageBackend(mm_per_step=0.00549863)
    # 0PF500 measured 4000 counter steps/s = 22.0 mm/s
    assert stage.estimate_duration_s(22.0, 22.0) == pytest.approx(1.0, rel=1e-3)
    assert stage._speed_to_freq_hz(22.0) == 500


def test_e1735a_backend_connect_zero_read_and_beam_loss() -> None:
    fake_dll = _FakeE1735ADLL(device_count=1)
    ifm = E1735AInterferometerBackend(
        dll_path="E1735A.DLL",
        wavelength_nm=632.991374,
        deadpath_mm=50.0,
        laser_sense=-1,
        min_beam_strength_pct=50.0,
        dll_loader=lambda _path: fake_dll,
    )

    info = ifm.connect()
    assert info["backend"] == "e1735a"
    assert fake_dll.selected_device == 0
    assert fake_dll.params[OP_WAVELENGTH] == pytest.approx(632.991374)
    assert fake_dll.params[OP_DEADPATH] == pytest.approx(50.0)
    assert fake_dll.params[OP_MATEXPN] == pytest.approx(0.0)
    assert fake_dll.params[OP_LASERSENSE] == pytest.approx(-1.0)

    # Environment push converts hPa -> kPa for E1735A.DLL
    ifm.update_environment(temp_c=21.25, pressure_hpa=1013.25, rh_pct=48.0)
    assert fake_dll.params[OP_AIRTEMP] == pytest.approx(21.25)
    assert fake_dll.params[OP_AIRPRES] == pytest.approx(101.325)
    assert fake_dll.params[OP_RELHUMI] == pytest.approx(48.0)

    fake_dll.sample_mm = 1234.5678
    sample = ifm.read_sample()
    assert sample.distance_mm == pytest.approx(1234.5678)
    assert sample.beam_strength_pct == pytest.approx(82.5)
    assert sample.is_beam_valid is True
    assert sample.is_air_compensated is True

    ifm.zero()
    assert fake_dll.reset_calls == 1
    assert ifm.read_sample().distance_mm == pytest.approx(0.0)

    # Beam loss via E1735A error code (EC_NORETURN / EC_MEASIGLOST)
    fake_dll.last_error = EC_NORETURN
    assert ifm.read_sample().is_beam_valid is False
    fake_dll.last_error = EC_MEASIGLOST
    assert ifm.read_sample().is_beam_valid is False

    # Zeroing refused when beam strength too low
    fake_dll.last_error = EC_NOERROR
    fake_dll.beam_strength = 12.0
    with pytest.raises(HardwareError, match="beam strength"):
        ifm.zero()


def test_wut_webthermograph_parser_and_static_env_backend() -> None:
    raw = "Web-Thermo;2026-12-01;20,10;20,20;20,30;20,40;20,50;21,00;21,10;21,20;"
    avg_c, all_temps = parse_wut_single_response(raw)
    assert avg_c == pytest.approx(20.30, abs=1e-6)
    assert len(all_temps) == 8

    with pytest.raises(HardwareError, match="Unexpected W&T"):
        parse_wut_single_response("too;short")

    static_env = StaticEnvironmentBackend(temp_c=20.0, pressure_hpa=1013.25, rh_pct=50.0)
    env_sample = static_env.read_environment()
    assert env_sample.source_mode == "static"
    assert env_sample.n_air is not None

    # Verify WuTEnvironmentBackend throttles TCP queries to poll_interval_s
    wut = WuTEnvironmentBackend(host="127.0.0.1", port=80, poll_interval_s=5.0)
    calls = {"count": 0}

    def _fake_query() -> float:
        calls["count"] += 1
        return 21.5

    wut._query_wut_tcp = _fake_query  # type: ignore[method-assign]
    s1 = wut.read_environment()
    s2 = wut.read_environment()
    assert calls["count"] == 1
    assert s1.temp_c == pytest.approx(21.5)
    assert s2.temp_c == pytest.approx(21.5)
    assert s2.source_mode == "wut_webthermograph"
    assert env_sample.n_air == pytest.approx(1.0002718, abs=1e-6)

    static_env.set_environment(temp_c=22.5, pressure_hpa=1005.0, rh_pct=45.0)
    updated = static_env.read_environment()
    assert updated.temp_c == pytest.approx(22.5)
    assert updated.pressure_hpa == pytest.approx(1005.0)
    assert updated.rh_pct == pytest.approx(45.0)


def test_hardware_config_builds_real_backends() -> None:
    cfg_path = Path(__file__).resolve().parent.parent / "config.json"
    cfg = load_config(cfg_path, mock_override=False)
    cfg["interferometer_mode"] = "e1735a"
    cfg["stage_mode"] = "phytron"
    cfg["env_mode"] = "wut"
    assert cfg["baudrate"] == 28800

    ctrl = build_controller_from_config(cfg)
    assert isinstance(ctrl._ifm, E1735AInterferometerBackend)
    assert isinstance(ctrl._stage, PhytronStageBackend)
    assert isinstance(ctrl._env, WuTEnvironmentBackend)

    # --mock override cleanly switches all three modes to mock
    mock_cfg = load_config(cfg_path, mock_override=True)
    assert mock_cfg["interferometer_mode"] == "mock"
    assert mock_cfg["stage_mode"] == "mock"
    assert mock_cfg["env_mode"] == "mock"


def test_manual_measurement_records_csv_and_resets(tmp_path: Path) -> None:
    cfg_path = Path(__file__).resolve().parent.parent / "config.json"
    cfg = load_config(cfg_path, mock_override=True)
    cfg["data_dir"] = str(tmp_path / "data")
    cfg["log_dir"] = str(tmp_path / "logs")
    ctrl = build_controller_from_config(cfg)
    ctrl.start()
    try:
        ctrl.move_stage(target_mm=125.0)
        st1 = ctrl.record_manual_measurement(label="Anschlag_1")
        assert len(st1["manual_measurements"]) == 1
        assert st1["manual_measurements"][0]["label"] == "Anschlag_1"
        assert st1["manual_measurements"][0]["stage_pos_mm"] == pytest.approx(125.0)
        csv_path = Path(st1["manual_csv_path"])
        assert csv_path.is_file()

        st2 = ctrl.record_manual_measurement(label="")
        assert len(st2["manual_measurements"]) == 2
        assert st2["manual_measurements"][1]["label"] == "M002"
        lines = csv_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 3  # header + 2 rows

        st_reset = ctrl.reset_manual_measurements()
        assert st_reset["manual_measurements"] == []
        assert st_reset["manual_csv_path"] is None

        # Project creation isolates manual measurements under data/projects/<project_id>/
        st_proj = ctrl.create_project("TLS Kampagne 2026")
        assert st_proj["active_project_id"] == "TLS_Kampagne_2026"
        st_m = ctrl.record_manual_measurement(label="P_TLS")
        assert "projects" in str(st_m["manual_csv_path"])
        assert "TLS_Kampagne_2026" in str(st_m["manual_csv_path"])
        assert len(st_m["project_artifacts"]["manual"]) == 1

        # Switch back to Standard project
        st_back = ctrl.select_project("Standard")
        assert st_back["active_project_id"] == "Standard"
    finally:
        ctrl.stop()


def test_e1735a_nan_sample_when_laser_off_sanitizes_in_json() -> None:
    """When the laser is off (EC_LASEROFF), E1735A may return NaN; JSON must stay RFC 8259 valid."""
    from ifm_bridge.server import _sanitize_json_value

    dll = _FakeE1735ADLL(device_count=1)
    dll.sample_mm = float("nan")
    dll.beam_strength = 0.0
    dll.last_error = EC_LASEROFF

    ifm = E1735AInterferometerBackend(
        dll_path="fake.dll",
        dll_loader=lambda _p: dll,
    )
    ifm.connect()
    sample = ifm.read_sample()
    assert sample.is_beam_valid is False
    assert sample.beam_strength_pct == 0.0

    sanitized = _sanitize_json_value(sample.to_dict())
    assert sanitized["distance_mm"] is None
    assert sanitized["raw_value"] is None
    assert sanitized["is_beam_valid"] is False

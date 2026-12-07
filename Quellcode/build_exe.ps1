<#
.SYNOPSIS
    Builds standalone 32-bit (x86) ifm_bridge.exe for Windows 11 (compatible with 32-bit E1735A.DLL).
.DESCRIPTION
    Creates an isolated 32-bit Python 3.12 virtual environment (.venv-win32) via uv,
    installs ifm_bridge + pyinstaller, builds a single-file executable embedding web/,
    and assembles a ready-to-run release folder under dist/ifm_bridge_win11/.
#>
$ErrorActionPreference = "Stop"

$BridgeDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $BridgeDir
$Venv32 = Join-Path $BridgeDir ".venv-win32"
$BuildDir = Join-Path $BridgeDir "build_win32"
$ReleaseDir = Join-Path $ProjectRoot "LK5_Control"
$Py32Spec = "cpython-3.12.13-windows-x86-none"

Push-Location $BridgeDir
try {
    Write-Host "[1/5] Ensuring 32-bit Python ($Py32Spec) is installed via uv..."
    uv python install $Py32Spec

    if (-not (Test-Path (Join-Path $Venv32 "Scripts\python.exe"))) {
        Write-Host "[2/5] Creating 32-bit build venv at $Venv32..."
        uv venv $Venv32 --python $Py32Spec
    }

    $PyExe = Join-Path $Venv32 "Scripts\python.exe"
    $Bitness = & $PyExe -c "import struct; print(struct.calcsize('P') * 8)"
    if ($Bitness.Trim() -ne "32") {
        throw "Expected 32-bit Python in $Venv32, got $Bitness-bit"
    }
    Write-Host "      Verified build Python architecture: $Bitness-bit"

    Write-Host "[3/5] Checking ifm_bridge, pywebview, and PyInstaller in .venv-win32..."
    & $PyExe -c "import sys
try:
    import ifm_bridge.desktop, webview, PyInstaller
except Exception:
    sys.exit(1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "      Installing missing packages into .venv-win32..."
        uv pip install --python $PyExe -e . pywebview pyinstaller
        if ($LASTEXITCODE -ne 0) {
            throw "uv pip install failed with exit code $LASTEXITCODE"
        }
    }
    & $PyExe -c "import ifm_bridge.desktop"
    if ($LASTEXITCODE -ne 0) {
        throw "ifm_bridge.desktop import check failed in .venv-win32"
    }

    Write-Host "[4/5] Building standalone windowed LK5Control.exe (x86) with PyInstaller..."
    if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
    New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

    $UiDir = Join-Path $BridgeDir "src\ifm_bridge\ui"
    $IconFile = Join-Path $UiDir "lk5_control.ico"
    & $PyExe -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name "LK5Control" `
        --icon "$IconFile" `
        --workpath $BuildDir `
        --distpath $ReleaseDir `
        --specpath $BuildDir `
        --add-data "$UiDir;ui" `
        --collect-all "webview" `
        --collect-all "clr_loader" `
        --collect-all "pythonnet" `
        --hidden-import "serial" `
        --hidden-import "serial.tools.list_ports" `
        launcher.py

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }

    Write-Host "[5/5] Assembling Win11 release bundle in $ReleaseDir..."
    # Create default Win11 hardware config next to the EXE
    $Win11Config = @{
        os_path = "path_a_win11"
        host = "127.0.0.1"
        port = 8765
        data_dir = "../Messdaten"
        log_dir = "./logs"
        interferometer_mode = "e1735a"
        stage_mode = "phytron"
        env_mode = "static"
        e1735a_dll_path = "E1735A.DLL"
        e1735a_device_index = 0
        e1735a_wavelength_nm = 632.991374
        e1735a_deadpath_mm = 50.0
        e1735a_laser_sense = -1
        e1735a_beam_strength_scale = 1.0
        dll_returns_compensated_air = $true
        serial_port = "COM1"
        baudrate = 28800
        serial_timeout_ms = 50
        phytron_mm_per_step = 0.00549863
        phytron_step_sign = -1
        phytron_home_direction = "-"
        phytron_min_freq_hz = 100
        phytron_max_freq_hz = 2500
        wut_host = "169.254.10.11"
        wut_port = 80
        wut_timeout_s = 1.0
        wut_poll_interval_s = 5.0
        env_temp_c = 20.0
        env_pressure_hpa = 1013.25
        env_rh_pct = 50.0
        min_beam_strength_pct = 50.0
        ifm_poll_hz = 20.0
        stage_poll_hz = 10.0
        soft_limits_mm = @(0.0, 7800.0)
        target_tolerance_mm = 0.25
        default_speed_mm_s = 10.0
        jog_step_mm = 10.0
        tls_origin_to_stage_zero_mm = 2000.0
        min_tls_distance_mm = 1500.0
        default_steps_mm = @(0.0, 500.0, 1000.0, 1500.0, 2000.0, 2500.0, 3000.0, 3500.0, 4000.0, 4500.0, 5000.0, 5500.0, 6000.0, 6500.0, 7000.0, 7500.0)
        settle_window_size = 10
        settle_sigma_mm = 0.005
        settle_timeout_s = 15.0
        move_timeout_s = 60.0
        max_drift_mm = 0.02
        sign_relative_to_tls = 1
        abbe_offset_mm = @{ hy = 0.0; hz = 0.0 }
    }
    $ConfigDest = Join-Path $ReleaseDir "config.json"
    if (-not (Test-Path $ConfigDest)) {
        $JsonText = $Win11Config | ConvertTo-Json -Depth 4
        [System.IO.File]::WriteAllText(
            $ConfigDest,
            $JsonText,
            (New-Object System.Text.UTF8Encoding($false))
        )
    } else {
        Write-Host "      Preserved existing config.json"
    }

    # Copy 32-bit Agilent E1735A DLLs alongside the EXE if present in win7-labor-pc/ or interferometer/
    $DllSourceDir = Join-Path $ProjectRoot "win7-labor-pc\Agilent Technologies\E1733A"
    if (-not (Test-Path $DllSourceDir)) {
        $DllSourceDir = Join-Path $ProjectRoot "interferometer\Agilent Technologies\E1733A"
    }
    foreach ($dllName in @("E1735A.dll", "E1735ACore.dll")) {
        $src = Join-Path $DllSourceDir $dllName
        if (Test-Path $src) {
            Copy-Item $src (Join-Path $ReleaseDir $dllName.ToUpper()) -Force
            Write-Host "      Copied $dllName"
        }
    }

    # Convenience launcher for offline Mock testing (no console window)
    "@echo off`r`nstart `"`" `"%~dp0LK5Control.exe`" --mock %*`r`n" | Set-Content -Path (Join-Path $ReleaseDir "Start_Mock.bat") -Encoding ASCII

    # Remove temporary PyInstaller build artifacts
    if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }

    Write-Host ""
    Write-Host "DONE! Release bundle ready at: $ReleaseDir"
    Get-ChildItem $ReleaseDir | Select-Object Name, Length | Format-Table -AutoSize
}
finally {
    Pop-Location
}

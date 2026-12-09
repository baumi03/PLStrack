(function () {
  "use strict";

  const POLL_INTERVAL_MS = 250;
  const MAX_MISSED_POLLS = 3;
  const WARMUP_SECONDS_LIVE = 15 * 60;
  const WARMUP_SECONDS_MOCK = 5;
  const TOKEN_STORAGE_KEY = "plstrack_session_token";
  const SOUND_VOLUME_KEY = "plstrack_sound_volume";
  const UI_SCALE_KEY = "plstrack_ui_scale_pct";
  const LAYOUT_KEY = "plstrack_layout";
  const THEME_STORAGE_KEY = "plstrack_theme";

  // Up to version 0.1.0 the keys started with "lk5_": take saved values over once, then drop them.
  (function migrateStorageKeys() {
    const renamed = {
      lk5_sound_volume: SOUND_VOLUME_KEY,
      lk5_ui_scale_pct: UI_SCALE_KEY,
      lk5_layout: LAYOUT_KEY,
      lk5_control_theme: THEME_STORAGE_KEY,
    };
    try {
      Object.keys(renamed).forEach(function (oldKey) {
        const value = localStorage.getItem(oldKey);
        if (value !== null && localStorage.getItem(renamed[oldKey]) === null) {
          localStorage.setItem(renamed[oldKey], value);
        }
        localStorage.removeItem(oldKey);
      });
      localStorage.removeItem("ifm_bridge_session_token");
    } catch (err) {
      // Storage unavailable: the defaults apply.
    }
  })();

  let missedPolls = 0;
  let lastStatus = null;
  let isMockMode = false;
  let hwInfo = { ifmMode: "mock", stageMode: "mock", serialPort: "COM1" };
  let ifmDetected = false;
  let tokenRejected = false;
  let warmupRemaining = WARMUP_SECONDS_LIVE;
  let warmupTimerId = null;

  const el = {
    ifmStatusBadge: document.getElementById("ifm-status-badge"),
    ifmStatusText: document.getElementById("ifm-status-text"),
    stageStatusBadge: document.getElementById("stage-status-badge"),
    hcInfo: document.getElementById("hc-info"),
    hcCyclesInput: document.getElementById("hc-cycles-input"),
    hcStartInput: document.getElementById("hc-start-input"),
    hcSpeedInput: document.getElementById("hc-speed-input"),
    hcStartBtn: document.getElementById("hc-start-btn"),
    hcStopBtn: document.getElementById("hc-stop-btn"),
    hcStatus: document.getElementById("hc-status"),
    hcRows: document.getElementById("hc-rows"),
    hcSummary: document.getElementById("hc-summary"),
    stageStatusText: document.getElementById("stage-status-text"),
    tokenInput: document.getElementById("token-input"),
    tokenSaveBtn: document.getElementById("token-save-btn"),
    estopBtn: document.getElementById("estop-btn"),
    connWarningBanner: document.getElementById("conn-warning-banner"),
    faultBanner: document.getElementById("fault-banner"),
    faultStateText: document.getElementById("fault-state-text"),
    faultDetailText: document.getElementById("fault-detail-text"),
    ackFaultBtn: document.getElementById("ack-fault-btn"),
    feedbackBar: document.getElementById("feedback-bar"),

    seqState: document.getElementById("seq-state"),
    stagePos: document.getElementById("stage-pos"),
    ifmDist: document.getElementById("ifm-dist"),
    stageFlags: document.getElementById("stage-flags"),
    activeRun: document.getElementById("active-run"),
    stepProgress: document.getElementById("step-progress"),
    beamPct: document.getElementById("beam-pct"),
    beamValid: document.getElementById("beam-valid"),
    beamBar: document.getElementById("beam-bar"),
    envSourceTag: document.getElementById("env-source-tag"),
    envFields: document.getElementById("env-fields"),
    envTempInput: document.getElementById("env-temp-input"),
    envPressInput: document.getElementById("env-press-input"),
    envRhInput: document.getElementById("env-rh-input"),

    zeroBtn: document.getElementById("zero-btn"),
    homeBtn: document.getElementById("home-btn"),
    clearInitBtn: document.getElementById("clear-init-btn"),
    driveLeftFastBtn: document.getElementById("drive-left-fast-btn"),
    driveLeftSlowBtn: document.getElementById("drive-left-slow-btn"),
    driveStopBtn: document.getElementById("drive-stop-btn"),
    driveRightSlowBtn: document.getElementById("drive-right-slow-btn"),
    driveRightFastBtn: document.getElementById("drive-right-fast-btn"),
    moveTargetInput: document.getElementById("move-target-input"),
    speedInput: document.getElementById("speed-input"),
    moveBtn: document.getElementById("move-btn"),
    jogStepInput: document.getElementById("jog-step-input"),
    jogMinusBtn: document.getElementById("jog-minus-btn"),
    jogPlusBtn: document.getElementById("jog-plus-btn"),

    warmupDisplay: document.getElementById("warmup-display"),
    warmupResetBtn: document.getElementById("warmup-reset-btn"),
    operatorInput: document.getElementById("operator-input"),
    targetColorSelect: document.getElementById("target-color-select"),
    targetIdInput: document.getElementById("target-id-input"),
    calibRefInput: document.getElementById("calib-ref-input"),
    stepsInput: document.getElementById("steps-input"),
    seqStartBtn: document.getElementById("seq-start-btn"),

    scanIdInput: document.getElementById("scan-id-input"),
    confirmScanBtn: document.getElementById("confirm-scan-btn"),
    retryNotice: document.getElementById("retry-notice"),
    driftValueText: document.getElementById("drift-value-text"),
    retryStepBtn: document.getElementById("retry-step-btn"),
    abortSeqBtn: document.getElementById("abort-seq-btn"),
    resetSeqBtn: document.getElementById("reset-seq-btn"),
    stepsTbody: document.getElementById("steps-tbody"),

    manualLabelInput: document.getElementById("manual-label-input"),
    manualMeasureBtn: document.getElementById("manual-measure-btn"),
    manualResetBtn: document.getElementById("manual-reset-btn"),
    manualCsvPath: document.getElementById("manual-csv-path"),
    manualTbody: document.getElementById("manual-tbody"),

    projectSelect: document.getElementById("project-select"),
    projectNameInput: document.getElementById("project-name-input"),
    projectCreateBtn: document.getElementById("project-create-btn"),
    projectNewToggleBtn: document.getElementById("project-new-toggle-btn"),
    projectNewPopover: document.getElementById("project-new-popover"),
    projectOpenFolderBtn: document.getElementById("project-open-folder-btn"),
    projectHistorySummary: document.getElementById("project-history-summary"),
    projectHistoryList: document.getElementById("project-history-list"),
    railVizSvg: document.getElementById("rail-viz-svg"),
    chartVizSvg: document.getElementById("chart-viz-svg"),
    chartTitle: document.getElementById("chart-title"),
    chartBox: document.getElementById("chart-box"),
    plsVizSvg: document.getElementById("pls-viz-svg"),

    uiScaleSlider: document.getElementById("ui-scale-slider"),
    uiScaleValue: document.getElementById("ui-scale-value"),
    soundVolumeSlider: document.getElementById("sound-volume-slider"),
    soundVolumeValue: document.getElementById("sound-volume-value"),
    settingsOpenBtn: document.getElementById("settings-open-btn"),
    settingsModal: document.getElementById("settings-modal"),
    settingsCloseBtn: document.getElementById("settings-close-btn"),
    connectionModal: document.getElementById("connection-modal"),
    connectionTitle: document.getElementById("connection-title"),
    connectionReconnectHint: document.getElementById("connection-reconnect-hint"),
    connectionError: document.getElementById("connection-error"),
    connectionCancelBtn: document.getElementById("connection-cancel-btn"),
    connectionSaveBtn: document.getElementById("connection-save-btn"),
    setScanPortsBtn: document.getElementById("set-scan-ports-btn"),
    setIfmMode: document.getElementById("set-ifm-mode"),
    setStageMode: document.getElementById("set-stage-mode"),
    setEnvMode: document.getElementById("set-env-mode"),
    setSerialPort: document.getElementById("set-serial-port"),
    setBaudrate: document.getElementById("set-baudrate"),
    setWutHost: document.getElementById("set-wut-host"),
    setLaserSense: document.getElementById("set-laser-sense"),
    setStepSign: document.getElementById("set-step-sign"),
    setBeamScale: document.getElementById("set-beam-scale"),
    setSoftMin: document.getElementById("set-soft-min"),
    setSoftMax: document.getElementById("set-soft-max"),

    scannerStatusBadge: document.getElementById("scanner-status-badge"),
    scannerStatusText: document.getElementById("scanner-status-text"),
    stepsRange: document.getElementById("steps-range"),
    pauseBanner: document.getElementById("pause-banner"),
    pauseReasonText: document.getElementById("pause-reason-text"),
    resumeCablesCheck: document.getElementById("resume-cables-check"),
    pauseConnectBtn: document.getElementById("pause-connect-btn"),
    resumeSeqBtn: document.getElementById("resume-seq-btn"),
    autoScanFields: document.querySelectorAll(".auto-scan-fields"),
    autoScanHint: document.getElementById("auto-scan-hint"),
    manualScanHint: document.getElementById("manual-scan-hint"),
    autoScanCheck: document.getElementById("auto-scan-check"),
    manualScanRadio: document.getElementById("manual-scan-radio"),
    autoScanLabel: document.getElementById("auto-scan-label"),
    scannerManualHint: document.getElementById("scanner-manual-hint"),
    scanResolutionText: document.getElementById("scan-resolution-text"),
    scanQualityText: document.getElementById("scan-quality-text"),
    cablesRow: document.getElementById("cables-row"),
    runProgress: document.getElementById("run-progress"),
    scannerSimTag: document.getElementById("scanner-sim-tag"),
    plsPillarSelect: document.getElementById("pls-pillar-select"),
    scanResolution: document.getElementById("scan-resolution"),
    scanQuality: document.getElementById("scan-quality"),
    scanHzFrom: document.getElementById("scan-hz-from"),
    scanHzTo: document.getElementById("scan-hz-to"),
    scanVFrom: document.getElementById("scan-v-from"),
    scanVTo: document.getElementById("scan-v-to"),
    scanRepetitions: document.getElementById("scan-repetitions"),
    cablesCheck: document.getElementById("cables-check"),
    autoScanProgress: document.getElementById("auto-scan-progress"),
    autoScanProgressText: document.getElementById("auto-scan-progress-text"),
    manualScanBox: document.getElementById("manual-scan-box"),
    setScannerMode: document.getElementById("set-scanner-mode"),

    headInfo: document.getElementById("head-info"),
    headLock: document.getElementById("head-lock"),
    headControls: document.getElementById("head-controls"),
    headSlider: document.getElementById("head-slider"),
    headTarget: document.getElementById("head-target"),
    headMoveBtn: document.getElementById("head-move-btn"),
    headInitBtn: document.getElementById("head-init-btn"),
    headHoldBtn: document.getElementById("head-hold-btn"),
    headStopBtn: document.getElementById("head-stop-btn"),
    headFromBtn: document.getElementById("head-from-btn"),
    headToBtn: document.getElementById("head-to-btn"),
    headStepBtns: document.querySelectorAll("[data-head-step]"),
    planBox: document.getElementById("plan-box"),
    planStart: document.getElementById("plan-start"),
    planInterval: document.getElementById("plan-interval"),
    planDuration: document.getElementById("plan-duration"),
    planSummary: document.getElementById("plan-summary"),
    planSetBtn: document.getElementById("plan-set-btn"),
    planBanner: document.getElementById("plan-banner"),
    planBannerText: document.getElementById("plan-banner-text"),
    planCancelBtn: document.getElementById("plan-cancel-btn"),

    logPane: document.getElementById("pane-log"),
    logConsole: document.getElementById("log-console"),
  };

  function getToken() {
    return el.tokenInput.value.trim();
  }

  function showFeedback(message, isError) {
    if (!message) {
      el.feedbackBar.classList.add("hidden");
      el.feedbackBar.textContent = "";
      return;
    }
    el.feedbackBar.textContent = message;
    el.feedbackBar.classList.toggle("is-error", Boolean(isError));
    el.feedbackBar.classList.remove("hidden");
  }

  async function apiRequest(method, path, body) {
    const token = getToken();
    const headers = {};
    if (token) {
      headers["Authorization"] = "Bearer " + token;
    }
    const opts = { method: method, headers: headers, cache: "no-store" };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const response = await fetch(path, opts);
    let data = null;
    try {
      data = await response.json();
    } catch (_err) {
      data = null;
    }
    if (!response.ok) {
      const msg = (data && data.message) ? data.message : ("HTTP " + response.status);
      const err = new Error(msg);
      err.status = response.status;
      throw err;
    }
    return data;
  }

  function setStatusPill(badgeEl, textEl, text, level, title) {
    if (!badgeEl || !textEl) { return; }
    textEl.textContent = text;
    badgeEl.className = "status-tile badge-" + level;
    if (title !== undefined) {
      badgeEl.title = title + "\nAnklicken: Verbindung einstellen";
    }
  }

  function updateDeviceStatusBadges(status) {
    if (!status) { return; }

    // 1. Interferometer badge
    const ifmModeLabel = hwInfo.ifmMode === "mock" ? "Mock" : "E1735A";
    const ifmOk = status.ifm_connected !== false && Boolean(status.ifm);
    if (!ifmOk) {
      setStatusPill(
        el.ifmStatusBadge,
        el.ifmStatusText,
        "Getrennt",
        "danger",
        "Interferometer (" + ifmModeLabel + "): Keine Kommunikation"
      );
    } else if (!status.ifm.is_beam_valid) {
      setStatusPill(
        el.ifmStatusBadge,
        el.ifmStatusText,
        "Kein Strahl",
        "warn",
        "Interferometer (" + ifmModeLabel + "): Strahlstärke " + fmt(status.ifm.beam_strength_pct, 1) + " %"
      );
    } else {
      const label = hwInfo.ifmMode === "mock" ? "Mock" : "Verbunden";
      setStatusPill(
        el.ifmStatusBadge,
        el.ifmStatusText,
        label,
        "ok",
        "Interferometer (" + ifmModeLabel + "): Strahl gültig (" + fmt(status.ifm.beam_strength_pct, 1) + " %)"
      );
    }

    // 2. Motorschiebetisch badge
    const stageModeLabel = hwInfo.stageMode === "mock" ? "Mock" : ("Phytron · " + hwInfo.serialPort);
    const stageOk = status.stage_connected !== false && Boolean(status.stage);
    if (!stageOk) {
      setStatusPill(
        el.stageStatusBadge,
        el.stageStatusText,
        "Getrennt",
        "danger",
        "Motorschiebetisch (" + stageModeLabel + "): Keine Kommunikation"
      );
    } else {
      // The tile shows only the connection. Limit switches, controller faults and motion
      // appear in the stage panel and the fault banner; the tooltip keeps the details.
      const label = hwInfo.stageMode === "mock" ? "Mock" : "Verbunden";
      const details = [status.stage.is_homed ? "referenziert" : "unreferenziert"];
      if (status.stage.limit_min_hit || status.stage.limit_max_hit) { details.push("Endschalter aktiv"); }
      if (status.stage.fault_code) { details.push("Controller-Fehlercode " + status.stage.fault_code); }
      setStatusPill(
        el.stageStatusBadge,
        el.stageStatusText,
        label,
        "ok",
        "Motorschiebetisch (" + stageModeLabel + "): " + details.join(", ")
      );
    }
  }

  const SCAN_PHASE_TEXT = {
    NONE: "Bereit",
    STARTING: "Scan startet",
    SCANNING: "Scan läuft",
    FINALIZING: "Scan wird abgeschlossen",
    COPYING: "Datei wird kopiert und geprüft",
    DONE: "Scan gespeichert",
    FAILED: "Scanfehler",
    ABORTED: "Scan abgebrochen",
  };

  const SCAN_PHASE_SHORT = { STARTING: "Startet", SCANNING: "Scannt", FINALIZING: "Schließt ab", COPYING: "Kopiert" };

  // Step sliders hold the options offered by the scanner; the value is the option index.
  function stepValue(slider) {
    return (slider.dataset.options || "").split("|")[Number(slider.value)] || "";
  }

  function fillSteps(slider, output, values, preferred) {
    const options = values.join("|");
    if (slider.dataset.options !== options) {
      const previous = stepValue(slider);
      slider.dataset.options = options;
      slider.max = String(values.length - 1);
      slider.value = String(Math.max(0, values.indexOf(values.includes(previous) ? previous : preferred)));
    }
    output.textContent = stepValue(slider) || "–";
  }

  function renderScanner(status, seqState, isIdle) {
    renderPillarSelect(status);
    const scanner = status.scanner || { mode: "manual" };
    const isManual = scanner.mode === "manual";
    const isPaused = seqState === "PAUSED";
    const job = scanner.job || { phase: "NONE", scan_name: "" };
    const phaseText = SCAN_PHASE_TEXT[job.phase] || job.phase;

    if (isManual) {
      setStatusPill(el.scannerStatusBadge, el.scannerStatusText, "Manuell", "neutral", "Scans werden von Hand ausgelöst und bestätigt");
      el.manualScanRadio.checked = true;
    } else {
      const readyText = scanner.mode === "mock" ? "Mock" : "Bereit";
      const busyText = scanner.head && scanner.head.action ? "Dreht" : (SCAN_PHASE_SHORT[job.phase] || phaseText);
      const text = scanner.busy ? busyText : (scanner.connected ? readyText : "Getrennt");
      const level = scanner.busy ? "warn" : (scanner.connected ? "ok" : "danger");
      const device = scanner.info ? scanner.info.model + " " + scanner.info.serial_number : "nicht verbunden";
      setStatusPill(el.scannerStatusBadge, el.scannerStatusText, text, level, "PLS: " + device);
    }

    el.scannerManualHint.classList.toggle("hidden", !isManual);
    el.autoScanLabel.title = isManual
      ? "Zuerst oben links auf „PLS“ klicken und den Modus wählen"
      : "PLStrack startet jeden Scan selbst";
    el.manualScanRadio.disabled = !isIdle;
    el.autoScanCheck.disabled = !isIdle || isManual;
    el.scannerSimTag.classList.toggle("hidden", scanner.mode !== "mock");
    el.autoScanFields.forEach(function (box) {
      box.classList.toggle("hidden", isManual);
      box.querySelectorAll("input").forEach(function (input) { input.disabled = !isIdle || !scanner.info; });
    });
    if (scanner.info) {
      fillSteps(el.scanResolution, el.scanResolutionText, scanner.info.resolutions, "high");
      fillSteps(el.scanQuality, el.scanQualityText, scanner.info.qualities, "normal");
    }
    if (scanner.automatic_run) { el.autoScanCheck.checked = true; }
    const autoSelected = el.autoScanCheck.checked;
    el.cablesRow.classList.toggle("hidden", !(isIdle && autoSelected));
    el.cablesCheck.disabled = !scanner.info;
    if (!isIdle || !autoSelected || !scanner.info) { el.cablesCheck.checked = false; }

    el.manualScanBox.classList.toggle("hidden", autoSelected);
    el.manualScanHint.classList.toggle("hidden", !autoSelected);
    el.autoScanHint.classList.toggle("hidden", autoSelected);
    el.autoScanHint.textContent = isManual
      ? "Der PLS-Modus steht auf „Manuell“. Zum Ändern oben links auf „PLS“ klicken."
      : "Zum Nutzen oben in der Leiste „Automatik“ wählen.";
    el.autoScanProgress.classList.toggle("hidden", !scanner.automatic_run);
    el.autoScanProgressText.textContent = scanner.busy || isPaused
      ? phaseText + " (" + job.scan_name + ")"
      : (seqState === "COMPLETED" ? "Messreihe abgeschlossen" : "Wartet auf die nächste Messung");

    renderHead(scanner, seqState, status);
    renderPlan(status, isIdle && autoSelected && Boolean(scanner.info));

    el.pauseBanner.classList.toggle("hidden", !isPaused);
    el.pauseReasonText.textContent = status.pause_reason || "–";
    el.pauseConnectBtn.classList.toggle("hidden", Boolean(scanner.connected));
    el.pauseConnectBtn.disabled = Boolean(scanner.busy);
    if (!isPaused || !scanner.connected) { el.resumeCablesCheck.checked = false; }
    el.resumeCablesCheck.disabled = !scanner.connected;
    el.resumeSeqBtn.disabled = !(isPaused && scanner.connected && !scanner.busy && el.resumeCablesCheck.checked);
  }

  // --- Manual alignment of the scan head ---
  function renderHead(scanner, seqState, status) {
    const head = scanner.head || { angle_deg: null };
    const noRun = ["IDLE", "COMPLETED"].includes(seqState) && (status.fault_state || "NONE") === "NONE";
    const ready = Boolean(scanner.connected) && noRun && !scanner.busy;
    let lock = head.error || "";
    if (scanner.mode === "manual") {
      lock = "PLS-Modus „Manuell“: Den PLS direkt am Gerät ausrichten.";
    } else if (!scanner.connected) {
      lock = (head.error ? head.error + ". " : "") + "Zuerst oben links auf „PLS“ klicken und verbinden.";
    } else if (!noRun) {
      lock = "Während einer Messreihe oder Fehlersperre gesperrt.";
    } else if (!head.referenced && !head.action) {
      lock = (head.error ? head.error + ". " : "") + "Winkel noch unbekannt: Zuerst den Motor initialisieren. Der Scankopf dreht sich dabei.";
    }
    el.headLock.textContent = lock;
    el.headLock.classList.toggle("hidden", !lock);
    el.headInfo.textContent = head.angle_deg === null
      ? (head.action ? "Motor wird initialisiert" : "")
      : "Horizontal " + fmt(head.angle_deg, 3) + "°" + (head.action === "move" ? " | dreht" : "") + (head.holding ? " | gehalten" : "");

    el.headStepBtns.forEach(function (btn) { btn.disabled = !(ready && head.referenced); });
    el.headMoveBtn.disabled = el.headInitBtn.disabled = !ready;
    el.headSlider.disabled = el.headTarget.disabled = !ready;
    el.headHoldBtn.disabled = !ready || !head.referenced;
    el.headHoldBtn.setAttribute("aria-pressed", String(Boolean(head.holding)));
    el.headStopBtn.disabled = !head.action;
    // The scan window of Z+F scanners ends at 181°.
    const usable = ready && seqState === "IDLE" && head.angle_deg !== null && head.angle_deg <= 181;
    el.headFromBtn.disabled = el.headToBtn.disabled = !usable;
  }

  function sendHead(action, angle) {
    runAction("POST", "/api/scanner/head", {
      action: action,
      angle_deg: angle,
    });
  }

  function setHeadTarget(angle) {
    el.headTarget.value = String(Number(angle.toFixed(3)));
    el.headSlider.value = String(angle);
  }

  // --- Time plan ---
  function planInput() {
    const start = el.planStart.value ? new Date(el.planStart.value).getTime() / 1000 : NaN;
    const interval = el.planInterval.value === "" ? 0 : el.planInterval.valueAsNumber;
    const duration = el.planDuration.value === "" ? 0 : el.planDuration.valueAsNumber * 60;
    return { start_ts: start, interval_min: interval, duration_min: duration };
  }

  function clockText(ts) {
    return new Date(ts * 1000).toLocaleString("de-DE", {
      weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
    });
  }

  function countdownText(seconds) {
    const s = Math.max(0, Math.round(seconds));
    const pad = function (n) { return String(n).padStart(2, "0"); };
    const days = Math.floor(s / 86400);
    return (days ? days + " d " : "") + pad(Math.floor(s / 3600) % 24) + ":" + pad(Math.floor(s / 60) % 60) + ":" + pad(s % 60);
  }

  let planWarnedFor = 0;
  let planWasActive = false;
  function renderPlan(status, available) {
    const plan = status.plan;
    if (planWasActive && !plan) {
      // Tell the operator why no further run will start.
      showFeedback(status.plan_message, !status.plan_message.includes("letzter Termin"));
      el.planStart.value = "";
    }
    planWasActive = Boolean(plan);
    el.planBox.classList.toggle("hidden", !available || Boolean(plan));
    el.planBanner.classList.toggle("hidden", !plan);
    if (plan) {
      const left = plan.next_ts - Date.now() / 1000;
      el.planBannerText.textContent =
        "Messreihe " + (plan.started + plan.skipped + 1) + " von " + plan.total + " startet " +
        clockText(plan.next_ts) + " Uhr (in " + countdownText(left) + ")" +
        (plan.skipped ? ", " + plan.skipped + " ausgelassen" : "") + ".";
      if (left <= 30 && planWarnedFor !== plan.next_ts) {
        planWarnedFor = plan.next_ts;
        playTone(660, 200, 0);
        playTone(660, 200, 350);
        playTone(660, 200, 700);
      }
      return;
    }
    const input = planInput();
    let text = status.plan_message || "Ohne Zeitplan startet „Start“ oben die Messreihe sofort.";
    if (Number.isFinite(input.start_ts)) {
      const count = input.interval_min > 0 ? Math.ceil(input.duration_min / input.interval_min - 1e-9) : 1;
      text = count > 1
        ? count + " Messreihen, die letzte startet " + clockText(input.start_ts + (count - 1) * input.interval_min * 60) + " Uhr."
        : "Eine Messreihe, Start " + clockText(input.start_ts) + " Uhr.";
    }
    el.planSummary.textContent = text;
  }

  function updateConnectionBanner() {
    const disconnected = missedPolls >= MAX_MISSED_POLLS;
    el.connWarningBanner.classList.toggle("hidden", !disconnected);
    if (disconnected) {
      setStatusPill(el.ifmStatusBadge, el.ifmStatusText, "Getrennt", "danger", "Keine Verbindung zur Bridge");
      setStatusPill(el.stageStatusBadge, el.stageStatusText, "Getrennt", "danger", "Keine Verbindung zur Bridge");
    }
  }

  function updateSeqStartAvailability() {
    const isIdle = Boolean(
      lastStatus &&
      lastStatus.sequence_state === "IDLE" &&
      (lastStatus.fault_state || "NONE") === "NONE"
    );
    const warmupDone = ifmDetected && warmupRemaining <= 0;
    el.seqStartBtn.disabled = !(isIdle && warmupDone) || Boolean(lastStatus.plan);
  }

  function renderWarmup() {
    if (!ifmDetected) {
      el.warmupDisplay.textContent = "Warte auf Gerät…";
      el.warmupDisplay.className = "mono";
      updateSeqStartAvailability();
      return;
    }
    const mins = Math.floor(warmupRemaining / 60);
    const secs = warmupRemaining % 60;
    const mm = String(mins).padStart(2, "0");
    const ss = String(secs).padStart(2, "0");
    if (warmupRemaining > 0) {
      el.warmupDisplay.textContent = mm + ":" + ss + " (Aufwärmen…)";
      el.warmupDisplay.className = "mono status-invalid";
    } else {
      el.warmupDisplay.textContent = "Aufgewärmt – bereit";
      el.warmupDisplay.className = "mono status-ok";
    }
    updateSeqStartAvailability();
  }

  function startWarmupTimer() {
    if (warmupTimerId !== null) {
      return;
    }
    renderWarmup();
    warmupTimerId = window.setInterval(function () {
      if (warmupRemaining > 0) {
        warmupRemaining -= 1;
        renderWarmup();
      } else {
        window.clearInterval(warmupTimerId);
        warmupTimerId = null;
        renderWarmup();
      }
    }, 1000);
  }

  function resetWarmupTimer() {
    if (warmupTimerId !== null) {
      window.clearInterval(warmupTimerId);
      warmupTimerId = null;
    }
    warmupRemaining = isMockMode ? WARMUP_SECONDS_MOCK : WARMUP_SECONDS_LIVE;
    if (ifmDetected) {
      startWarmupTimer();
    } else {
      renderWarmup();
    }
  }

  function fmt(val, digits) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) {
      return "–";
    }
    return Number(val).toFixed(digits);
  }

  function renderStepsTable(steps) {
    if (!Array.isArray(steps) || steps.length === 0) {
      el.stepsTbody.innerHTML = '<tr><td colspan="7" class="muted">Noch keine Schritte in diesem Lauf.</td></tr>';
      return;
    }
    el.stepsTbody.innerHTML = "";
    steps.forEach(function (step) {
      const tr = document.createElement("tr");
      const status = String(step.step_status || "");
      const statusClass = status === "OK"
        ? "status-ok"
        : (status === "INVALID" ? "status-invalid" : "status-aborted");

      const cells = [
        step.step_idx,
        fmt(step.nominal_pos_mm, 2),
        fmt(step.ifm_pre_mm, 4),
        fmt(step.ifm_post_mm, 4),
        fmt(step.ifm_delta_drift_mm, 4),
        step.scan_id || "–",
      ];
      cells.forEach(function (val) {
        const td = document.createElement("td");
        td.textContent = String(val);
        tr.appendChild(td);
      });
      const statusTd = document.createElement("td");
      statusTd.textContent = status;
      statusTd.className = statusClass;
      tr.appendChild(statusTd);
      el.stepsTbody.appendChild(tr);
    });
  }

  function renderManualTable(rows, csvPath) {
    if (el.manualCsvPath) {
      if (csvPath) {
        const parts = String(csvPath).split(/[\\/]/);
        el.manualCsvPath.textContent = parts[parts.length - 1];
        el.manualCsvPath.title = csvPath;
      } else {
        el.manualCsvPath.textContent = "–";
        el.manualCsvPath.title = "";
      }
    }
    if (!el.manualTbody) {
      return;
    }
    if (!Array.isArray(rows) || rows.length === 0) {
      el.manualTbody.innerHTML = '<tr><td colspan="9" class="muted">Noch keine manuellen Messungen aufgenommen.</td></tr>';
      return;
    }
    el.manualTbody.innerHTML = "";
    rows.slice().reverse().forEach(function (m) {
      const tr = document.createElement("tr");
      const cells = [
        m.point_idx,
        m.label || "–",
        fmt(m.stage_pos_mm, 3),
        fmt(m.ifm_distance_mm, 4),
        fmt(m.beam_strength_pct, 1),
        fmt(m.temp_c, 2),
        fmt(m.pressure_hpa, 2),
        fmt(m.rh_pct, 1),
        String(m.timestamp_utc || "").replace("T", " ").replace("Z", ""),
      ];
      cells.forEach(function (val) {
        const td = document.createElement("td");
        td.textContent = String(val);
        tr.appendChild(td);
      });
      el.manualTbody.appendChild(tr);
    });
  }

  const STATE_TEXT = {
    IDLE: "Bereit",
    HOMING: "Referenzfahrt",
    MOVING_TO_STEP: "Fährt zur Position",
    SETTLING: "Beruhigung",
    READY_FOR_TLS: "Bereit für Scan",
    POST_SCAN_VERIFY: "Kontrollmessung",
    PAUSED: "Pausiert",
    HOMING_CHECK: "Nullstellungsprüfung",
    COMPLETED: "Abgeschlossen",
    FAULT_LATCHED: "Fehlersperre",
  };

  function renderStatus(status) {
    lastStatus = status;
    const seqState = status.sequence_state || "UNKNOWN";
    const faultState = status.fault_state || "NONE";
    const isFault = seqState === "FAULT_LATCHED";
    const isIdle = seqState === "IDLE" && faultState === "NONE";
    const isActiveSeq = ["HOMING", "MOVING_TO_STEP", "SETTLING", "READY_FOR_TLS", "POST_SCAN_VERIFY", "PAUSED"].includes(seqState);

    const isAutoRun = Boolean(status.scanner && status.scanner.automatic_run);
    el.seqState.textContent = seqState === "READY_FOR_TLS" && isAutoRun ? "Scan" : (STATE_TEXT[seqState] || seqState);
    el.seqState.title = seqState;
    el.seqStartBtn.classList.toggle("is-active", isActiveSeq);
    el.runProgress.max = Math.max(1, status.total_steps || 0);
    el.runProgress.value = status.current_step_idx || 0;
    el.activeRun.textContent = status.active_run_id || "–";
    el.stepProgress.textContent = String(status.current_step_idx || 0) + " / " + String(status.total_steps || 0);

    el.faultBanner.classList.toggle("hidden", !isFault);
    el.faultStateText.textContent = faultState;
    el.faultDetailText.textContent = status.fault_detail || "";

    if (status.stage) {
      el.stagePos.textContent = fmt(status.stage.position_mm, 3) + " mm";
      el.stageFlags.textContent = [
        status.stage.is_homed ? "Homed" : "Unreferenziert",
        status.stage.is_moving ? "Fährt" : "Stillstand",
        (status.stage.limit_min_hit || status.stage.limit_max_hit) ? "ENDSCHALTER!" : "Endschalter OK",
      ].join(" | ");
    }

    if (status.ifm) {
      if (!ifmDetected) {
        ifmDetected = true;
        warmupRemaining = isMockMode ? WARMUP_SECONDS_MOCK : WARMUP_SECONDS_LIVE;
        startWarmupTimer();
      }
      el.ifmDist.textContent = fmt(status.ifm.distance_mm, 4) + " mm";
      const pct = Math.max(0, Math.min(100, Number(status.ifm.beam_strength_pct || 0)));
      el.beamPct.textContent = fmt(pct, 1) + " %";
      el.beamValid.textContent = status.ifm.is_beam_valid ? "Strahl gültig" : "STRAHL UNGÜLTIG";
      el.beamBar.style.width = pct + "%";
      el.beamBar.classList.toggle("low", !status.ifm.is_beam_valid || pct < 50);
    }

    if (status.env) {
      // Show the values in use, but never overwrite a field that is being edited.
      [
        [el.envTempInput, fmt(status.env.temp_c, 2)],
        [el.envPressInput, fmt(status.env.pressure_hpa, 2)],
        [el.envRhInput, fmt(status.env.rh_pct, 1)],
      ].forEach(function (pair) {
        if (document.activeElement !== pair[0]) { pair[0].value = pair[1]; }
      });
      el.envFields.title = "Werte für die Luftkompensation, Übernahme mit Enter. Brechungsindex n = " + fmt(status.env.n_air, 8);
      const isWut = status.env.source_mode === "wut_webthermograph";
      if (el.envSourceTag) {
        if (isWut) {
          el.envSourceTag.textContent = "W&T Auto (5 s)";
          el.envSourceTag.className = "badge badge-ok";
        } else if (status.env.source_mode === "mock") {
          el.envSourceTag.textContent = "Mock";
          el.envSourceTag.className = "badge badge-neutral";
        } else {
          el.envSourceTag.textContent = "Manuell";
          el.envSourceTag.className = "badge badge-neutral";
        }
      }
      if (el.envTempInput) {
        el.envTempInput.disabled = isWut;
        el.envTempInput.title = isWut
          ? "Temperatur wird automatisch alle 5 s vom W&T Webthermograph abgerufen"
          : "";
      }
    }

    document.querySelectorAll("[data-idle-only='1']").forEach(function (btn) {
      btn.disabled = !isIdle;
    });
    updateSeqStartAvailability();
    el.confirmScanBtn.disabled = seqState !== "READY_FOR_TLS" || Boolean(status.scanner && status.scanner.automatic_run);
    renderScanner(status, seqState, isIdle);
    el.retryStepBtn.disabled = !(seqState === "POST_SCAN_VERIFY" && status.awaiting_retry);
    el.abortSeqBtn.disabled = !(isActiveSeq || seqState === "HOMING_CHECK");
    el.resetSeqBtn.disabled = seqState !== "COMPLETED";

    const showRetryBanner = seqState === "POST_SCAN_VERIFY" && Boolean(status.awaiting_retry);
    el.retryNotice.classList.toggle("hidden", !showRetryBanner);
    el.driftValueText.textContent = fmt(status.last_drift_mm, 4);

    if (Array.isArray(status.soft_limits_mm) && status.soft_limits_mm.length >= 2 && el.moveTargetInput) {
      el.moveTargetInput.min = String(Number(status.soft_limits_mm[0]));
      el.moveTargetInput.max = String(Number(status.soft_limits_mm[1]));
      el.stepsRange.textContent = Number(status.soft_limits_mm[0]) + "–" + Number(status.soft_limits_mm[1]);
    }

    renderStepsTable(status.recent_steps || []);
    renderManualTable(status.manual_measurements || [], status.manual_csv_path || null);
    renderHomingCheck(status.homing_check, seqState);
    renderProjects(status.projects || [], status.active_project_id || "Standard", isIdle);
    renderProjectHistory(status.project_artifacts || null);
    renderRailViz(status);
    renderMeasurementChart(status);
    renderPlsViz(status);
    updateDeviceStatusBadges(status);
    handleAudioTransitions(seqState, faultState, status);
    if (status.stage && !status.stage.is_moving) {
      clearActiveDriveButtons();
    }
  }

  // --- Sound cues (Web Audio API, no external audio assets) ---
  let soundVolumePct = Number(localStorage.getItem(SOUND_VOLUME_KEY) ?? "60");
  if (!Number.isFinite(soundVolumePct) || soundVolumePct < 0 || soundVolumePct > 100) {
    soundVolumePct = 60;
  }
  let prevSeqStateForAudio = null;
  function playTone(freqHz, durationMs, delayMs) {
    if (soundVolumePct <= 0) { return; }
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) { return; }
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freqHz;
      gain.gain.value = (soundVolumePct / 100) * 0.16;
      osc.connect(gain);
      gain.connect(ctx.destination);
      const start = ctx.currentTime + (delayMs || 0) / 1000;
      osc.start(start);
      osc.stop(start + durationMs / 1000);
      osc.onended = function () { ctx.close(); };
    } catch (_err) {
      // Audio playback blocked or unavailable
    }
  }

  let prevAwaitingRetry = false;
  function handleAudioTransitions(seqState, faultState, status) {
    const automatic = Boolean(status.scanner && status.scanner.automatic_run);
    const awaitingRetry = automatic && Boolean(status.awaiting_retry);
    if (awaitingRetry && !prevAwaitingRetry) {
      playTone(320, 260, 0);
      playTone(240, 320, 280);
    }
    prevAwaitingRetry = awaitingRetry;
    if (prevSeqStateForAudio !== null && seqState !== prevSeqStateForAudio) {
      if (seqState === "READY_FOR_TLS" && !automatic) {
        revealSection("pls", "pls-manual");
        playTone(880, 120, 0);
        playTone(1174, 150, 150);
      } else if (seqState === "FAULT_LATCHED" || seqState === "PAUSED" || faultState === "BEAM_LOST") {
        playTone(320, 260, 0);
        playTone(240, 320, 280);
      }
    }
    prevSeqStateForAudio = seqState;
  }

  function clearActiveDriveButtons() {
    [
      el.driveLeftFastBtn,
      el.driveLeftSlowBtn,
      el.driveRightSlowBtn,
      el.driveRightFastBtn,
    ].forEach(function (btn) {
      if (btn) { btn.classList.remove("is-active"); }
    });
  }

  function setActiveDriveButton(activeBtn) {
    clearActiveDriveButtons();
    if (activeBtn) {
      activeBtn.classList.add("is-active");
    }
  }

  let lastHistoryKey = "";
  function renderProjectHistory(artifacts) {
    if (!artifacts || !el.projectHistorySummary || !el.projectHistoryList) {
      return;
    }
    const runs = artifacts.runs || [];
    const manual = artifacts.manual || [];
    const homing = artifacts.homing || [];
    el.projectHistorySummary.textContent =
      runs.length + " Messreihen · " + manual.length + " manuelle CSVs · " + homing.length + " Nullstellungsprüfungen";

    const key = JSON.stringify(artifacts);
    if (key === lastHistoryKey) {
      return;
    }
    lastHistoryKey = key;

    if (runs.length === 0 && manual.length === 0 && homing.length === 0) {
      el.projectHistoryList.textContent = "Noch keine gespeicherten Dateien in diesem Projekt.";
      return;
    }
    el.projectHistoryList.innerHTML = "";
    runs.forEach(function (r) {
      const div = document.createElement("div");
      div.className = "history-item";
      div.innerHTML = "<span>Messreihe: <strong>" + r.name + "</strong></span><span class='mono'>" + r.rows + " Schritte</span>";
      el.projectHistoryList.appendChild(div);
    });
    manual.forEach(function (m) {
      const div = document.createElement("div");
      div.className = "history-item";
      div.innerHTML = "<span>Manuell: <strong>" + m.name + "</strong></span><span class='mono'>" + m.rows + " Punkte</span>";
      el.projectHistoryList.appendChild(div);
    });
    homing.forEach(function (h) {
      const div = document.createElement("div");
      div.className = "history-item";
      div.innerHTML = "<span>Nullstellung: <strong>" + h.name + "</strong></span><span class='mono'>" + h.rows + " Fahrten</span>";
      el.projectHistoryList.appendChild(div);
    });
  }

  // --- Zero point check (repeated reference runs) ---
  let lastHomingRowsKey = "";
  function renderHomingCheck(hc, seqState) {
    const running = seqState === "HOMING_CHECK";
    el.hcStopBtn.disabled = !running;
    [el.hcCyclesInput, el.hcStartInput, el.hcSpeedInput].forEach(function (input) { input.disabled = running; });
    if (!hc) {
      el.hcInfo.textContent = "";
      el.hcStatus.textContent = "Strahl muss an Nullpunkt und Startposition gültig sein.";
      return;
    }
    const rows = hc.rows || [];
    const s = hc.summary;
    el.hcInfo.textContent = running
      ? "Fahrt " + hc.cycle + "/" + hc.cycles
      : (s ? "σ " + fmt(s.sd_um, 1) + " µm" : "");
    el.hcStatus.textContent = running
      ? "Läuft: Fahrt " + hc.cycle + " von " + hc.cycles + " · " + hc.phase
      : (hc.message || "") + " · " + rows.length + "/" + hc.cycles + " Fahrten · " +
        String(hc.csv_path || "").split(/[\\/]/).pop();
    el.hcStatus.title = hc.csv_path || "";
    el.hcSummary.textContent = s
      ? "Nullpunkt: Mittel " + fmt(s.mean_um, 1) + " µm · σ " + fmt(s.sd_um, 1) + " µm · Spannweite " + fmt(s.range_um, 1) +
        " µm (" + fmt(s.min_um, 1) + " … " + fmt(s.max_um, 1) + ")  |  Start: σ " + fmt(s.start_ifm_sd_um, 1) + " µm"
      : "–";
    const key = JSON.stringify(rows);
    if (key === lastHomingRowsKey) { return; }
    lastHomingRowsKey = key;
    el.hcRows.innerHTML = "";
    if (rows.length === 0) {
      el.hcRows.innerHTML = "<tr><td colspan='5' class='muted'>Noch keine Fahrt abgeschlossen.</td></tr>";
      return;
    }
    rows.forEach(function (r) {
      const tr = document.createElement("tr");
      [r.run, fmt(r.ifm_at_start_mm, 4), fmt(r.home_deviation_um, 1), fmt(r.ifm_sd_at_home_um, 1), fmt(r.home_duration_s, 1)]
        .forEach(function (v) {
          const td = document.createElement("td");
          td.textContent = v;
          tr.appendChild(td);
        });
      el.hcRows.appendChild(tr);
    });
  }

  function incrementScanId(currentId) {
    const m = String(currentId || "").match(/^(.*?)(\d+)$/);
    if (!m) {
      return currentId;
    }
    const prefix = m[1];
    const numStr = m[2];
    const nextNum = String(Number(numStr) + 1).padStart(numStr.length, "0");
    return prefix + nextNum;
  }

  async function refreshLogs() {
    if (!el.logConsole || !getToken()) {
      return;
    }
    try {
      const data = await apiRequest("GET", "/api/logs");
      const lines = data.lines || [];
      el.logConsole.textContent = lines.length > 0 ? lines.join("\n") : "Keine Log-Einträge vorhanden.";
      el.logPane.scrollTop = el.logPane.scrollHeight;
    } catch (err) {
      el.logConsole.textContent = "Log-Abruf fehlgeschlagen: " + err.message;
    }
  }

  function fillPorts(ports, selected) {
    const listed = ports.map(function (p) { return [p.device, p.device + " — " + p.description]; });
    if (!ports.some(function (p) { return p.device === selected; })) {
      listed.push([selected, selected + " (konfiguriert, nicht erkannt)"]);
    }
    el.setSerialPort.replaceChildren(...listed.map(function (item) { return new Option(item[1], item[0]); }));
    el.setSerialPort.value = selected;
  }

  async function loadConnectionSettings() {
    const data = await apiRequest("GET", "/api/settings");
    const s = data.settings || {};
    [
      [el.setIfmMode, s.interferometer_mode],
      [el.setStageMode, s.stage_mode],
      [el.setEnvMode, s.env_mode],
      [el.setScannerMode, s.scanner_mode || "manual"],
      [el.setBaudrate, s.baudrate],
      [el.setWutHost, s.wut_host],
      [el.setLaserSense, s.e1735a_laser_sense],
      [el.setStepSign, s.phytron_step_sign],
      [el.setBeamScale, s.e1735a_beam_strength_scale],
      [el.setSoftMin, (s.soft_limits_mm || [])[0]],
      [el.setSoftMax, (s.soft_limits_mm || [])[1]],
    ].forEach(function (pair) {
      if (pair[1] !== undefined && pair[1] !== null) { pair[0].value = String(pair[1]); }
    });
    fillPorts(data.ports || [], String(s.serial_port || "COM1"));
  }

  let lastProjectsKey = "";
  function renderProjects(projects, activeId, isIdle) {
    if (!el.projectSelect) {
      return;
    }
    const key = projects.map(function (p) { return p.project_id; }).join("|") + "::" + activeId;
    if (key !== lastProjectsKey) {
      lastProjectsKey = key;
      el.projectSelect.innerHTML = "";
      projects.forEach(function (p) {
        const opt = document.createElement("option");
        opt.value = p.project_id;
        opt.textContent = p.name || p.project_id;
        if (p.project_id === activeId) {
          opt.selected = true;
        }
        el.projectSelect.appendChild(opt);
      });
    }
    el.projectSelect.disabled = !isIdle;
  }

  // --- PLS position: pillar P1 to P9, chosen in the list or by dragging in the graphic ---
  let plsDragX = null; // x in the graphic while the PLS is dragged

  function pillarPositions(status) {
    const pillars = status.pillars_mm;
    return pillars.map(function (mm) { return 36 + (mm / pillars[pillars.length - 1]) * 290; });
  }

  function nearestPillar(status, x) {
    const gaps = pillarPositions(status).map(function (px) { return Math.abs(px - x); });
    return gaps.indexOf(Math.min(...gaps)) + 1;
  }

  function canMovePls(status) {
    return Boolean(status) && status.sequence_state === "IDLE" && !status.plan;
  }

  function renderPillarSelect(status) {
    const select = el.plsPillarSelect;
    const pillars = status.pillars_mm;
    if (select.options.length !== pillars.length) {
      select.replaceChildren(...pillars.map(function (mm, i) {
        const toP9 = ((pillars[pillars.length - 1] - mm) / 1000).toFixed(2).replace(".", ",");
        return new Option("Pfeiler P" + (i + 1) + (i + 1 < pillars.length ? " (" + toP9 + " m bis P9)" : " (am Schlitten)"), i + 1);
      }));
    }
    select.disabled = !canMovePls(status);
    if (document.activeElement !== select) { select.value = String(status.pls_pillar); }
  }

  async function setPlsPillar(pillar) {
    if (pillar !== lastStatus.pls_pillar) {
      // The cables have to be checked again at the new place.
      el.cablesCheck.checked = false;
      await runAction("POST", "/api/settings", { pls_pillar: pillar }, "Standort des PLS: Pfeiler P" + pillar + ".");
    }
    plsDragX = null;
    el.plsPillarSelect.value = String(lastStatus.pls_pillar);
    renderRailViz(lastStatus);
  }

  function dragPoint(event) {
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(el.railVizSvg.getScreenCTM().inverse());
    const xs = pillarPositions(lastStatus);
    return Math.max(xs[0], Math.min(xs[xs.length - 1], point.x));
  }

  // The graphic is redrawn with every status, so the listeners sit on the svg itself.
  el.railVizSvg.addEventListener("pointerdown", function (event) {
    if (event.button !== 0 || !event.target.closest(".pls-movable") || !canMovePls(lastStatus)) { return; }
    event.preventDefault();
    el.railVizSvg.setPointerCapture(event.pointerId);
    el.railVizSvg.classList.add("pls-dragging");
    plsDragX = dragPoint(event);
    renderRailViz(lastStatus);
  });
  el.railVizSvg.addEventListener("pointermove", function (event) {
    if (!el.railVizSvg.classList.contains("pls-dragging")) { return; }
    plsDragX = dragPoint(event);
    renderRailViz(lastStatus);
  });
  el.railVizSvg.addEventListener("pointerup", function (event) {
    if (!el.railVizSvg.classList.contains("pls-dragging")) { return; }
    el.railVizSvg.classList.remove("pls-dragging");
    const pillar = nearestPillar(lastStatus, dragPoint(event));
    plsDragX = pillarPositions(lastStatus)[pillar - 1]; // stays there until the server answers
    setPlsPillar(pillar);
  });
  el.railVizSvg.addEventListener("pointercancel", function () {
    el.railVizSvg.classList.remove("pls-dragging");
    plsDragX = null;
    renderRailViz(lastStatus);
  });
  el.plsPillarSelect.addEventListener("change", function () { setPlsPillar(Number(el.plsPillarSelect.value)); });

  function renderRailViz(status) {
    if (!el.railVizSvg) {
      return;
    }
    const softLimits = Array.isArray(status.soft_limits_mm) && status.soft_limits_mm.length >= 2
      ? status.soft_limits_mm
      : [0, 4500];
    const minMm = Number(softLimits[0] || 0);
    const maxMm = Math.max(minMm + 100, Number(softLimits[1] || 4500));
    if (el.railVizSvg.parentElement) {
      el.railVizSvg.parentElement.title =
        "Live-Übersicht der Prüfstrecke (" + minMm.toFixed(0) + "–" + maxMm.toFixed(0) + " mm). " +
        "Links die Messpfeiler in kleinerem Maßstab, der Abstand von P9 zum Schlitten ist noch nicht eingemessen.";
    }
    // As seen in the lab: PLS on a pillar on the left, interferometer and zero point on the right.
    const x0 = 400;
    const x1 = 942;
    const span = x1 - x0;
    function mapX(mm) {
      const clamped = Math.max(minMm, Math.min(maxMm, Number(mm || 0)));
      return x1 - ((clamped - minMm) / (maxMm - minMm)) * span;
    }

    const posMm = status.stage ? Number(status.stage.position_mm || 0) : 0;
    const beamOk = Boolean(status.ifm && status.ifm.is_beam_valid);
    const carX = mapX(posMm);

    let svg = "";
    // Scale ticks every 500 mm (coarser on longer tracks) plus end limit
    const spanMm = maxMm - minMm;
    const stepMm = spanMm > 12000 ? 2000 : (spanMm > 8000 ? 1000 : 500);
    const ticks = [minMm];
    const firstTick = Math.ceil((minMm + 1) / stepMm) * stepMm;
    for (let t = firstTick; t < maxMm; t += stepMm) {
      if ((t - minMm) >= stepMm * 0.35 && (maxMm - t) >= stepMm * 0.35) {
        ticks.push(t);
      }
    }
    ticks.push(maxMm);
    ticks.forEach(function (m) {
      const tx = mapX(m);
      const isWholeMeter = Math.abs((m / 1000) - Math.round(m / 1000)) < 0.01;
      svg += '<line x1="' + tx.toFixed(1) + '" y1="62" x2="' + tx.toFixed(1) + '" y2="72" stroke="var(--viz-axis)" stroke-width="1.5"/>';
      svg += '<text x="' + tx.toFixed(1) + '" y="86" text-anchor="middle" font-size="11" fill="var(--muted)">' + (m / 1000).toFixed(isWholeMeter ? 0 : 1) + ' m</text>';
    });

    // Pillars at their own scale, separated from the rail by a break mark
    const pillarX = pillarPositions(status);
    const plsX = plsDragX === null ? pillarX[status.pls_pillar - 1] : plsDragX;
    const dropPillar = plsDragX === null ? 0 : nearestPillar(status, plsDragX);
    svg += '<line x1="18" y1="72" x2="344" y2="72" stroke="var(--viz-rail)" stroke-width="2"/>';
    pillarX.forEach(function (px, i) {
      svg += '<rect x="' + (px - 5).toFixed(1) + '" y="44" width="10" height="28" rx="1.5" fill="' + (i + 1 === dropPillar ? "var(--accent)" : "var(--viz-device)") + '" stroke="var(--viz-axis)" stroke-width="1"/>';
      svg += '<text x="' + px.toFixed(1) + '" y="86" text-anchor="middle" font-size="11" fill="var(--muted)">P' + (i + 1) + '</text>';
    });
    svg += '<path d="M354 78l8-12M361 78l8-12" stroke="var(--viz-axis)" stroke-width="1.5"/>';

    // PLS and its laser plane towards the target plate on the carriage
    const plateX = carX - 13;
    const scanner = status.scanner || {};
    if (scanner.job && scanner.job.phase === "SCANNING") {
      svg += '<polygon points="' + plsX + ',32 ' + plateX.toFixed(1) + ',20 ' + plateX.toFixed(1) + ',42" fill="var(--accent)" opacity="0.35"/>';
    } else {
      svg += '<line x1="' + (plsX + 12) + '" y1="32" x2="' + plateX.toFixed(1) + '" y2="32" stroke="var(--viz-axis)" stroke-width="1" stroke-dasharray="3 6"/>';
    }
    const plsColor = scanner.connected ? "var(--accent)" : "var(--viz-axis)";
    svg += '<g' + (canMovePls(status) ? ' class="pls-movable"><title>Ziehen, um den PLS auf einen anderen Messpfeiler zu setzen</title>' : '>');
    svg += '<rect x="' + (plsX - 18) + '" y="2" width="36" height="46" fill="transparent"/>';
    svg += '<path d="M' + (plsX - 11) + ' 44V22h7v14h8V22h7v22z" fill="var(--viz-device)" stroke="' + plsColor + '" stroke-width="1.5" stroke-linejoin="round"/>';
    svg += '<circle cx="' + plsX + '" cy="29" r="3" fill="' + plsColor + '"/>';
    svg += '<text x="' + plsX + '" y="15" text-anchor="middle" font-size="11" font-weight="700" fill="var(--text)">PLS</text></g>';

    // Rail bar
    svg += '<rect x="' + x0 + '" y="54" width="' + span + '" height="8" rx="4" fill="var(--viz-rail)"/>';

    // Laser emitter head at right
    svg += '<rect x="948" y="20" width="38" height="24" rx="5" fill="var(--viz-device)" stroke="var(--viz-axis)" stroke-width="1.5"/>';
    svg += '<circle cx="948" cy="32" r="4" fill="' + (beamOk ? '#ef4444' : 'var(--viz-axis)') + '"/>';

    // HeNe Laser beam to carriage
    if (beamOk) {
      svg += '<line x1="946" y1="32" x2="' + carX.toFixed(1) + '" y2="32" stroke="#ef4444" stroke-width="5" opacity="0.28"/>';
      svg += '<line x1="946" y1="32" x2="' + carX.toFixed(1) + '" y2="32" stroke="#f87171" stroke-width="2"/>';
    } else {
      svg += '<line x1="946" y1="32" x2="' + carX.toFixed(1) + '" y2="32" stroke="var(--viz-axis)" stroke-width="1.5" stroke-dasharray="5 5"/>';
    }

    // Manual measurement markers (line color)
    (status.manual_measurements || []).forEach(function (m) {
      const mx = mapX(m.stage_pos_mm);
      svg += '<circle cx="' + mx.toFixed(1) + '" cy="58" r="4.5" fill="var(--viz-line)" stroke="var(--surface)" stroke-width="1"/>';
    });

    // Sequence step markers (green OK, amber INVALID, red ABORTED)
    (status.recent_steps || []).forEach(function (s) {
      const sx = mapX(s.nominal_pos_mm);
      const col = s.step_status === "OK" ? "var(--success)" : (s.step_status === "INVALID" ? "var(--warning)" : "var(--danger)");
      svg += '<circle cx="' + sx.toFixed(1) + '" cy="58" r="5" fill="' + col + '" stroke="var(--surface)" stroke-width="1.2"/>';
    });

    // Live carriage with target plate (PLS side) and retroreflector (interferometer side)
    svg += '<rect x="' + (plateX - 2).toFixed(1) + '" y="19" width="4" height="24" rx="1" fill="var(--text)"/>';
    svg += '<rect x="' + (carX - 16).toFixed(1) + '" y="42" width="32" height="14" rx="3" fill="var(--primary)" stroke="var(--accent)" stroke-width="1.5"/>';
    svg += '<polygon points="' + (carX - 7).toFixed(1) + ',32 ' + carX.toFixed(1) + ',22 ' + (carX + 7).toFixed(1) + ',32 ' + carX.toFixed(1) + ',42" fill="var(--viz-prism)" stroke="var(--primary)" stroke-width="1"/>';
    svg += '<text x="' + carX.toFixed(1) + '" y="15" text-anchor="middle" font-size="11" font-weight="700" fill="var(--text)">' + posMm.toFixed(1) + ' mm</text>';

    el.railVizSvg.innerHTML = svg;
  }

  function renderMeasurementChart(status) {
    if (!el.chartVizSvg) {
      return;
    }
    const seqSteps = (status.recent_steps || []).filter(function (s) {
      return s.ifm_delta_drift_mm !== null && s.ifm_delta_drift_mm !== undefined;
    });
    const manualRows = status.manual_measurements || [];

    const padL = 62, padR = 24, padT = 8, padB = 22;
    const W = 1000, H = 100;
    el.chartBox.classList.toggle("hidden", seqSteps.length === 0 && manualRows.length === 0);
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    if (seqSteps.length > 0) {
      if (el.chartTitle) {
        el.chartTitle.textContent = "Messreihe – Pre/Post-Drift [µm] (Grenze ±20 µm)";
      }
      const ys = seqSteps.map(function (s) { return Number(s.ifm_delta_drift_mm) * 1000.0; });
      const maxAbs = Math.max(25, ...ys.map(Math.abs));
      const xs = seqSteps.map(function (s) { return Number(s.nominal_pos_mm || 0); });
      const minX = Math.min(...xs);
      const maxX = Math.max(minX + 1, ...xs);

      const mapX = function (v) { return padL + ((v - minX) / (maxX - minX)) * plotW; };
      const mapY = function (v) { return padT + plotH / 2 - (v / maxAbs) * (plotH / 2); };

      let svg = '<line x1="' + padL + '" y1="' + mapY(0).toFixed(1) + '" x2="' + (W - padR) + '" y2="' + mapY(0).toFixed(1) + '" stroke="var(--viz-axis)" stroke-width="1"/>';
      // +/- 20 um limit lines
      [20, -20].forEach(function (lim) {
        const ly = mapY(lim).toFixed(1);
        svg += '<line x1="' + padL + '" y1="' + ly + '" x2="' + (W - padR) + '" y2="' + ly + '" stroke="var(--warning)" stroke-width="1" stroke-dasharray="4 4"/>';
        svg += '<text x="' + (padL - 6) + '" y="' + (Number(ly) + 4) + '" text-anchor="end" font-size="10" fill="var(--warning)">' + (lim > 0 ? '+20' : '-20') + ' µm</text>';
      });
      svg += '<text x="' + (padL - 6) + '" y="' + (mapY(0) + 4).toFixed(1) + '" text-anchor="end" font-size="10" fill="var(--muted)">0 µm</text>';

      let poly = "";
      seqSteps.forEach(function (s, idx) {
        const px = mapX(xs[idx]);
        const py = mapY(ys[idx]);
        poly += px.toFixed(1) + "," + py.toFixed(1) + " ";
      });
      svg += '<polyline fill="none" stroke="var(--viz-line)" stroke-width="2" points="' + poly.trim() + '"/>';
      seqSteps.forEach(function (s, idx) {
        const px = mapX(xs[idx]);
        const py = mapY(ys[idx]);
        const col = s.step_status === "OK" ? "var(--success)" : "var(--warning)";
        svg += '<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" r="4.5" fill="' + col + '"/>';
      });
      svg += '<text x="' + padL + '" y="' + (H - 8) + '" font-size="10" fill="var(--muted)">' + minX.toFixed(0) + ' mm</text>';
      svg += '<text x="' + (W - padR) + '" y="' + (H - 8) + '" text-anchor="end" font-size="10" fill="var(--muted)">' + maxX.toFixed(0) + ' mm</text>';
      el.chartVizSvg.innerHTML = svg;
      return;
    }

    if (manualRows.length > 0) {
      if (el.chartTitle) {
        el.chartTitle.textContent = "Manuelle Messungen – Δd_IFM [mm] über Messpunkt";
      }
      const ys = manualRows.map(function (m) { return Number(m.ifm_distance_mm || 0); });
      const minY = Math.min(...ys);
      const maxY = Math.max(minY + 0.001, ...ys);
      const mapX = function (i) {
        if (manualRows.length === 1) { return padL + plotW / 2; }
        return padL + (i / (manualRows.length - 1)) * plotW;
      };
      const mapY = function (v) { return padT + plotH - ((v - minY) / (maxY - minY)) * plotH; };

      let svg = '<line x1="' + padL + '" y1="' + (padT + plotH) + '" x2="' + (W - padR) + '" y2="' + (padT + plotH) + '" stroke="var(--viz-axis)" stroke-width="1"/>';
      svg += '<text x="' + (padL - 6) + '" y="' + (padT + 4) + '" text-anchor="end" font-size="10" fill="var(--muted)">' + maxY.toFixed(2) + '</text>';
      svg += '<text x="' + (padL - 6) + '" y="' + (padT + plotH + 3) + '" text-anchor="end" font-size="10" fill="var(--muted)">' + minY.toFixed(2) + '</text>';

      let poly = "";
      manualRows.forEach(function (m, i) {
        poly += mapX(i).toFixed(1) + "," + mapY(ys[i]).toFixed(1) + " ";
      });
      if (manualRows.length > 1) {
        svg += '<polyline fill="none" stroke="var(--viz-line)" stroke-width="2" points="' + poly.trim() + '"/>';
      }
      manualRows.forEach(function (m, i) {
        const px = mapX(i);
        const py = mapY(ys[i]);
        svg += '<circle cx="' + px.toFixed(1) + '" cy="' + py.toFixed(1) + '" r="4.5" fill="var(--viz-line)"/>';
        svg += '<text x="' + px.toFixed(1) + '" y="' + (H - 8) + '" text-anchor="middle" font-size="10" fill="var(--muted)">' + (m.label || m.point_idx) + '</text>';
      });
      el.chartVizSvg.innerHTML = svg;
      return;
    }

  }

  // Sketch of the configured scan window. The scanner does not deliver profile data yet.
  function renderPlsViz(status) {
    const scanner = status.scanner || { mode: "manual" };
    const label = function (x, y, size, color, text) {
      return '<text x="' + x + '" y="' + y + '" font-size="' + size + '" fill="var(--' + color + ')">' + text + "</text>";
    };
    if (scanner.mode === "manual" || !scanner.info) {
      const text = scanner.mode === "manual"
        ? "PLS-Modus „Manuell“: PLStrack erhält keine Daten vom Profillaserscanner."
        : "PLS nicht verbunden.";
      el.plsVizSvg.innerHTML = '<g text-anchor="middle">' + label(500, 69, 13, "muted", text) + "</g>";
      return;
    }
    // zeroDeg: direction of 0° on screen, clockwise from the top.
    const sector = function (cx, from, to, zeroDeg) {
      const cy = 65, r = 52;
      const ring = '<circle cx="' + cx + '" cy="' + cy + '" r="' + r + '" fill="none" stroke="var(--viz-rail)" stroke-width="1.5"/>';
      if (!(to > from)) { return ring; }
      const point = function (deg) {
        const rad = (deg + zeroDeg) * Math.PI / 180;
        return (cx + r * Math.sin(rad)).toFixed(1) + "," + (cy - r * Math.cos(rad)).toFixed(1);
      };
      const area = to - from >= 360
        ? '<circle cx="' + cx + '" cy="' + cy + '" r="' + r + '"'
        : '<path d="M' + cx + "," + cy + " L" + point(from) + " A" + r + "," + r + " 0 " + (to - from > 180 ? 1 : 0) + " 1 " + point(to) + ' Z"';
      return ring + area + ' fill="var(--primary-soft)" stroke="var(--viz-line)" stroke-width="1.5"/>' +
        '<circle cx="' + cx + '" cy="' + cy + '" r="5" fill="var(--viz-device)"/>';
    };
    // Pointer: current angle of the scan head.
    let pointer = "";
    if (scanner.head && scanner.head.angle_deg !== null) {
      const rad = scanner.head.angle_deg * Math.PI / 180;
      pointer = '<line x1="390" y1="65" x2="' + (390 + 52 * Math.sin(rad)).toFixed(1) + '" y2="' + (65 - 52 * Math.cos(rad)).toFixed(1) +
        '" stroke="var(--warning)" stroke-width="2.5"/>' +
        label(460, 98, 12, "warning", "Scankopf " + fmt(scanner.head.angle_deg, 1) + "°");
    }
    const range = function (from, to) { return fmt(from, 0) + "° bis " + fmt(to, 0) + "°"; };
    const v = [el.scanVFrom.valueAsNumber, el.scanVTo.valueAsNumber];
    const hz = [el.scanHzFrom.valueAsNumber, el.scanHzTo.valueAsNumber];
    el.plsVizSvg.innerHTML =
      sector(80, v[0], v[1], 180) +
      label(150, 60, 12, "muted", "Vertikal (Profil)") + label(150, 80, 14, "text", range(v[0], v[1])) +
      sector(390, hz[0], hz[1], 0) + pointer +
      label(460, 60, 12, "muted", "Horizontal (Draufsicht)") + label(460, 80, 14, "text", range(hz[0], hz[1])) +
      label(690, 50, 12, "muted", "Eingestellter Scanbereich") +
      label(690, 70, 14, "text", "Auflösung " + stepValue(el.scanResolution) + ", Qualität " + stepValue(el.scanQuality)) +
      label(690, 90, 12, "muted", "Noch keine Profildaten vom PLS");
  }

  async function pollHealth() {
    try {
      const health = await apiRequest("GET", "/api/health");
      isMockMode = Boolean(health.mock_mode);
      hwInfo.ifmMode = health.interferometer_mode || (isMockMode ? "mock" : "e1735a");
      hwInfo.stageMode = health.stage_mode || (isMockMode ? "mock" : "phytron");
      hwInfo.serialPort = health.serial_port || "COM1";
      if (!ifmDetected) {
        warmupRemaining = isMockMode ? WARMUP_SECONDS_MOCK : WARMUP_SECONDS_LIVE;
      } else if (isMockMode && warmupRemaining > WARMUP_SECONDS_MOCK) {
        warmupRemaining = WARMUP_SECONDS_MOCK;
        renderWarmup();
      }
      if (lastStatus) {
        updateDeviceStatusBadges(lastStatus);
      }
    } catch (_err) {
      // Poll loop surfaces connection errors clearly.
    }
  }

  async function pollStatus() {
    const token = getToken();
    if (!token) {
      setStatusPill(el.ifmStatusBadge, el.ifmStatusText, "Token fehlt", "warn", "Session-Token erforderlich");
      setStatusPill(el.stageStatusBadge, el.stageStatusText, "Token fehlt", "warn", "Session-Token erforderlich");
      return;
    }
    try {
      const status = await apiRequest("GET", "/api/status");
      if (tokenRejected) {
        tokenRejected = false;
        showFeedback("", false);
      }
      missedPolls = 0;
      updateConnectionBanner();
      renderStatus(status);
    } catch (err) {
      if (err.status === 401) {
        missedPolls = 0;
        updateConnectionBanner();
        setStatusPill(el.ifmStatusBadge, el.ifmStatusText, "Token ungültig", "danger", "HTTP 401");
        setStatusPill(el.stageStatusBadge, el.stageStatusText, "Token ungültig", "danger", "HTTP 401");
        tokenRejected = true;
        showFeedback("Session-Token ungültig: Bitte den Token prüfen und „Übernehmen“ klicken.", true);
        return;
      }
      missedPolls += 1;
      updateConnectionBanner();
    }
  }

  async function runAction(method, path, body, successMsg) {
    try {
      const res = await apiRequest(method, path, body);
      renderStatus(res);
      if (successMsg) {
        showFeedback(successMsg, false);
      } else {
        showFeedback("", false);
      }
    } catch (err) {
      showFeedback(err.message, true);
    }
  }

  function parseStepsList() {
    const raw = el.stepsInput.value.trim();
    if (!raw) {
      return [];
    }
    return raw.split(",").map(function (part) {
      return Number(part.trim());
    });
  }

  function isTextInputFocused() {
    const active = document.activeElement;
    if (!active) {
      return false;
    }
    const tag = active.tagName ? active.tagName.toUpperCase() : "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
      return true;
    }
    return Boolean(active.isContentEditable);
  }

  // Event bindings
  el.tokenSaveBtn.addEventListener("click", function () {
    localStorage.setItem(TOKEN_STORAGE_KEY, getToken());
    pollStatus();
  });

  el.estopBtn.addEventListener("click", function () {
    runAction("POST", "/api/estop", { detail: "Web-UI NOT-HALT betätigt" }, "NOT-HALT ausgeführt.");
  });

  el.ackFaultBtn.addEventListener("click", function () {
    runAction("POST", "/api/fault/acknowledge", {}, "Fehlersperre quittiert.");
  });

  el.zeroBtn.addEventListener("click", function () {
    runAction("POST", "/api/interferometer/zero", {}, "Interferometer genullt.");
  });

  el.homeBtn.addEventListener("click", function () {
    runAction("POST", "/api/stage/home", {}, "Referenzfahrt gestartet.");
  });

  if (el.clearInitBtn) {
    el.clearInitBtn.addEventListener("click", function () {
      runAction("POST", "/api/stage/clear-initiator", {}, "Endschalter-Meldung zurückgesetzt.");
    });
  }

  if (el.driveLeftFastBtn) {
    el.driveLeftFastBtn.addEventListener("click", function () {
      setActiveDriveButton(el.driveLeftFastBtn);
      runAction("POST", "/api/stage/freerun", { direction: "-", fast: true }, "Fahrt schnell nach Links gestartet.");
    });
  }
  if (el.driveLeftSlowBtn) {
    el.driveLeftSlowBtn.addEventListener("click", function () {
      setActiveDriveButton(el.driveLeftSlowBtn);
      runAction("POST", "/api/stage/freerun", { direction: "-", fast: false }, "Fahrt langsam nach Links gestartet.");
    });
  }
  if (el.driveStopBtn) {
    el.driveStopBtn.addEventListener("click", function () {
      clearActiveDriveButtons();
      runAction("POST", "/api/stage/stop", {}, "Motor gestoppt.");
    });
  }
  if (el.driveRightSlowBtn) {
    el.driveRightSlowBtn.addEventListener("click", function () {
      setActiveDriveButton(el.driveRightSlowBtn);
      runAction("POST", "/api/stage/freerun", { direction: "+", fast: false }, "Fahrt langsam nach Rechts gestartet.");
    });
  }
  if (el.driveRightFastBtn) {
    el.driveRightFastBtn.addEventListener("click", function () {
      setActiveDriveButton(el.driveRightFastBtn);
      runAction("POST", "/api/stage/freerun", { direction: "+", fast: true }, "Fahrt schnell nach Rechts gestartet.");
    });
  }

  const envInputs = [el.envTempInput, el.envPressInput, el.envRhInput];
  envInputs.forEach(function (input) {
    input.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { input.blur(); }
    });
    input.addEventListener("change", function () {
      // An empty field would otherwise be sent as 0.
      if (envInputs.some(function (field) { return !Number.isFinite(field.valueAsNumber); })) {
        showFeedback("Umgebungsdaten nicht übernommen: Bitte eine Zahl eingeben.", true);
        return;
      }
      runAction(
        "POST",
        "/api/environment",
        {
          temp_c: el.envTempInput.valueAsNumber,
          pressure_hpa: el.envPressInput.valueAsNumber,
          rh_pct: el.envRhInput.valueAsNumber,
        },
        "Umgebungsdaten übernommen und an Interferometer gesendet."
      );
    });
  });

  el.moveBtn.addEventListener("click", function () {
    runAction(
      "POST",
      "/api/stage/move",
      {
        target_mm: Number(el.moveTargetInput.value),
        speed_mm_s: Number(el.speedInput.value),
      },
      "Fahrt zur Zielposition gestartet."
    );
  });

  el.jogMinusBtn.addEventListener("click", function () {
    runAction(
      "POST",
      "/api/stage/jog",
      {
        delta_mm: -Math.abs(Number(el.jogStepInput.value)),
        speed_mm_s: Number(el.speedInput.value),
      },
      "Jog − gestartet."
    );
  });

  el.jogPlusBtn.addEventListener("click", function () {
    runAction(
      "POST",
      "/api/stage/jog",
      {
        delta_mm: Math.abs(Number(el.jogStepInput.value)),
        speed_mm_s: Number(el.speedInput.value),
      },
      "Jog + gestartet."
    );
  });

  el.warmupResetBtn.addEventListener("click", resetWarmupTimer);

  el.hcStartBtn.addEventListener("click", function () {
    const cycles = el.hcCyclesInput.valueAsNumber;
    const start = el.hcStartInput.valueAsNumber;
    const speed = el.hcSpeedInput.valueAsNumber;
    if (![cycles, start, speed].every(Number.isFinite)) {
      showFeedback("Nullstellungsprüfung: Bitte Fahrten, Startposition und Geschwindigkeit angeben.", true);
      return;
    }
    runAction("POST", "/api/homing-check/start", { cycles: cycles, start_mm: start, speed_mm_s: speed }, "Nullstellungsprüfung gestartet.");
  });
  el.hcStopBtn.addEventListener("click", function () {
    runAction("POST", "/api/homing-check/stop", {}, "Nullstellungsprüfung abgebrochen.");
  });

  // Collect and check the run settings; returns null after telling the operator what is missing.
  function runRequest() {
    if (!el.operatorInput.value.trim()) {
      showFeedback("Bitte zuerst die Bedienperson eintragen.", true);
      revealSection("stage", "stage-auto");
      el.operatorInput.focus();
      return null;
    }
    const steps = parseStepsList();
    const autoScan = el.autoScanCheck.checked;
    const cablesConfirmed = el.cablesCheck.checked;
    if (autoScan && !cablesConfirmed) {
      const connected = Boolean(lastStatus && lastStatus.scanner && lastStatus.scanner.connected);
      showFeedback(
        connected ? "Vor dem Start bestätigen, dass die Kabel am Scankopf frei sind." : "Zuerst oben links auf „PLS“ klicken und verbinden.",
        true
      );
      if (connected) { revealSection("pls", "pls-auto"); }
      (connected ? el.cablesCheck : el.scannerStatusBadge).focus();
      return null;
    }
    // Each automatic run needs its own confirmation.
    el.cablesCheck.checked = false;
    return {
      auto_scan: autoScan,
      cables_confirmed: cablesConfirmed,
      scan_repetitions: el.scanRepetitions.valueAsNumber,
      scan_settings: {
        resolution: stepValue(el.scanResolution),
        quality: stepValue(el.scanQuality),
        hz_from_deg: el.scanHzFrom.valueAsNumber,
        hz_to_deg: el.scanHzTo.valueAsNumber,
        v_from_deg: el.scanVFrom.valueAsNumber,
        v_to_deg: el.scanVTo.valueAsNumber,
      },
      target_color: el.targetColorSelect.value,
      target_id: el.targetIdInput.value.trim() || undefined,
      operator: el.operatorInput.value.trim(),
      calibration_ref_id: el.calibRefInput.value.trim() || undefined,
      steps_mm: steps,
      checklist_confirmed: true,
    };
  }

  el.seqStartBtn.addEventListener("click", function () {
    if (!ifmDetected || warmupRemaining > 0) {
      showFeedback("Bitte warten, bis der 5519A Aufwärm-Timer abgelaufen ist.", true);
      return;
    }
    const request = runRequest();
    if (request) { runAction("POST", "/api/sequence/start", request, "Messreihe gestartet."); }
  });

  el.planSetBtn.addEventListener("click", function () {
    const times = planInput();
    if (!Number.isFinite(times.start_ts)) {
      showFeedback("Bitte Datum und Uhrzeit für den Start angeben.", true);
      el.planStart.focus();
      return;
    }
    if (!ifmDetected || times.start_ts < Date.now() / 1000 + warmupRemaining) {
      showFeedback("Der Start liegt in der Vergangenheit oder vor dem Ende der Aufwärmzeit.", true);
      return;
    }
    const request = runRequest();
    if (request) { runAction("POST", "/api/sequence/plan", Object.assign(request, times), "Zeitplan gesetzt."); }
  });
  el.planCancelBtn.addEventListener("click", function () {
    runAction("POST", "/api/sequence/plan/cancel", {}, "Zeitplan beendet.");
  });
  [el.planStart, el.planInterval, el.planDuration].forEach(function (input) {
    input.addEventListener("input", function () { if (lastStatus) { renderStatus(lastStatus); } });
  });

  el.headSlider.addEventListener("input", function () { setHeadTarget(el.headSlider.valueAsNumber); });
  el.headTarget.addEventListener("input", function () {
    if (Number.isFinite(el.headTarget.valueAsNumber)) { el.headSlider.value = el.headTarget.value; }
  });
  el.headMoveBtn.addEventListener("click", function () {
    if (!Number.isFinite(el.headTarget.valueAsNumber)) {
      showFeedback("Bitte einen Zielwinkel eingeben.", true);
      return;
    }
    sendHead("move", el.headTarget.valueAsNumber);
  });
  el.headStepBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      const angle = lastStatus.scanner.head.angle_deg + Number(btn.dataset.headStep);
      if (angle < 0 || angle > 360) {
        showFeedback("Der Scankopf dreht nur zwischen 0° und 360°, damit sich die Kabel nicht aufwickeln.", true);
        return;
      }
      setHeadTarget(angle);
      sendHead("move", angle);
    });
  });
  el.headInitBtn.addEventListener("click", function () { sendHead("initialize"); });
  el.headHoldBtn.addEventListener("click", function () {
    sendHead(lastStatus.scanner.head.holding ? "release" : "hold");
  });
  el.headStopBtn.addEventListener("click", function () {
    runAction("POST", "/api/scanner/head/stop", {}, "Scankopf angehalten.");
  });
  [[el.headFromBtn, el.scanHzFrom, "Beginn"], [el.headToBtn, el.scanHzTo, "Ende"]].forEach(function (item) {
    item[0].addEventListener("click", function () {
      item[1].value = String(lastStatus.scanner.head.angle_deg);
      el.cablesCheck.checked = false;
      renderStatus(lastStatus);
      showFeedback(item[2] + " des horizontalen Scanbereichs: " + item[1].value + "°", false);
    });
  });

  [el.manualScanRadio, el.autoScanCheck].forEach(function (radio) {
    radio.addEventListener("change", function () {
      el.cablesCheck.checked = false;
      if (lastStatus) { renderStatus(lastStatus); }
    });
  });
  // A changed scan window or step list invalidates the cable confirmation.
  [
    el.stepsInput, el.scanResolution, el.scanQuality, el.scanHzFrom, el.scanHzTo,
    el.scanVFrom, el.scanVTo, el.scanRepetitions,
  ].forEach(function (input) {
    input.addEventListener("input", function () { el.cablesCheck.checked = false; });
  });
  [[el.scanResolution, el.scanResolutionText], [el.scanQuality, el.scanQualityText]].forEach(function (pair) {
    pair[0].addEventListener("input", function () { pair[1].textContent = stepValue(pair[0]); });
  });

  el.cablesCheck.addEventListener("change", function () { showFeedback("", false); });

  el.pauseConnectBtn.addEventListener("click", function () {
    runAction("POST", "/api/scanner/connect", {}, "PLS verbunden.");
  });
  el.resumeCablesCheck.addEventListener("change", function () {
    if (lastStatus) { renderStatus(lastStatus); }
  });
  el.resumeSeqBtn.addEventListener("click", function () {
    const cablesConfirmed = el.resumeCablesCheck.checked;
    el.resumeCablesCheck.checked = false;
    runAction("POST", "/api/sequence/resume", { cables_confirmed: cablesConfirmed }, "Messreihe fortgesetzt.");
  });

  async function confirmCurrentScan() {
    const scanId = el.scanIdInput.value.trim();
    try {
      const res = await apiRequest("POST", "/api/sequence/confirm-scan", { scan_id: scanId });
      renderStatus(res);
      showFeedback("Scan-ID '" + scanId + "' übermittelt, Post-Scan-Prüfung läuft.", false);
      el.scanIdInput.value = incrementScanId(scanId);
    } catch (err) {
      showFeedback(err.message, true);
    }
  }

  el.confirmScanBtn.addEventListener("click", confirmCurrentScan);
  el.scanIdInput.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !el.confirmScanBtn.disabled) {
      event.preventDefault();
      confirmCurrentScan();
    }
  });

  el.retryStepBtn.addEventListener("click", function () {
    runAction("POST", "/api/sequence/retry-step", {}, "Schrittwiederholung gestartet.");
  });

  el.abortSeqBtn.addEventListener("click", function () {
    runAction("POST", "/api/sequence/abort", {}, "Messreihe abgebrochen.");
  });

  el.resetSeqBtn.addEventListener("click", function () {
    runAction("POST", "/api/sequence/reset", {}, "Lauf abgeschlossen, System wieder in IDLE.");
  });

  if (el.manualMeasureBtn) {
    el.manualMeasureBtn.addEventListener("click", function () {
      const label = el.manualLabelInput ? el.manualLabelInput.value.trim() : "";
      runAction("POST", "/api/manual/measure", { label: label }, "Manuelle Messung gespeichert.");
      if (el.manualLabelInput) {
        el.manualLabelInput.value = "";
      }
    });
  }

  if (el.manualResetBtn) {
    el.manualResetBtn.addEventListener("click", function () {
      runAction("POST", "/api/manual/reset", {}, "Manuelle Messliste zurückgesetzt (nächste Messung legt neue CSV an).");
    });
  }

  if (el.manualLabelInput) {
    el.manualLabelInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && el.manualMeasureBtn && !el.manualMeasureBtn.disabled) {
        event.preventDefault();
        el.manualMeasureBtn.click();
      }
    });
  }

  if (el.projectOpenFolderBtn) {
    el.projectOpenFolderBtn.addEventListener("click", function () {
      apiRequest("POST", "/api/projects/open-folder", {}).then(function (res) {
        showFeedback("Ordner geöffnet: " + (res.path || ""), false);
      }).catch(function (err) {
        showFeedback(err.message, true);
      });
    });
  }

  if (el.uiScaleSlider) {
    function applyUiScale(pct) {
      const clamped = Math.max(80, Math.min(150, Number(pct) || 100));
      document.documentElement.style.fontSize = ((clamped / 100) * 16).toFixed(2) + "px";
      localStorage.setItem(UI_SCALE_KEY, String(clamped));
      window.dispatchEvent(new Event("resize"));
      el.uiScaleSlider.value = String(clamped);
      if (el.uiScaleValue) {
        el.uiScaleValue.textContent = clamped + " %";
      }
    }
    applyUiScale(localStorage.getItem(UI_SCALE_KEY) || "100");
    el.uiScaleSlider.addEventListener("input", function () {
      applyUiScale(el.uiScaleSlider.value);
    });
  }

  if (el.soundVolumeSlider) {
    function applySoundVolume(pct) {
      const clamped = Math.max(0, Math.min(100, Number(pct)));
      soundVolumePct = Number.isFinite(clamped) ? clamped : 60;
      localStorage.setItem(SOUND_VOLUME_KEY, String(soundVolumePct));
      el.soundVolumeSlider.value = String(soundVolumePct);
      if (el.soundVolumeValue) {
        el.soundVolumeValue.textContent = soundVolumePct <= 0 ? "Aus" : (soundVolumePct + " %");
      }
    }
    applySoundVolume(soundVolumePct);
    el.soundVolumeSlider.addEventListener("input", function () {
      applySoundVolume(el.soundVolumeSlider.value);
    });
    el.soundVolumeSlider.addEventListener("change", function () {
      if (soundVolumePct > 0) {
        playTone(880, 75, 0);
      }
    });
  }

  el.settingsOpenBtn.addEventListener("click", function () { el.settingsModal.classList.remove("hidden"); });
  el.settingsCloseBtn.addEventListener("click", function () { el.settingsModal.classList.add("hidden"); });

  // --- Connection settings: each device tile opens its own part and saves only its own values ---
  const CONNECTIONS = {
    ifm: {
      title: "Interferometer: Verbindung",
      values: function () {
        return {
          interferometer_mode: el.setIfmMode.value,
          e1735a_laser_sense: Number(el.setLaserSense.value),
          e1735a_beam_strength_scale: Number(el.setBeamScale.value),
        };
      },
    },
    stage: {
      title: "Motorschlitten: Verbindung",
      values: function () {
        return {
          stage_mode: el.setStageMode.value,
          serial_port: el.setSerialPort.value,
          baudrate: Number(el.setBaudrate.value),
          phytron_step_sign: Number(el.setStepSign.value),
          soft_limits_mm: [Number(el.setSoftMin.value), Number(el.setSoftMax.value)],
        };
      },
    },
    pls: {
      title: "PLS: Verbindung",
      values: function () { return { scanner_mode: el.setScannerMode.value }; },
    },
    env: {
      title: "Umgebung: Klima-Quelle",
      values: function () { return { env_mode: el.setEnvMode.value, wut_host: el.setWutHost.value.trim() }; },
    },
  };
  let openConnection = null;

  // The PLS dialog also connects and disconnects; the button says what it will do.
  function plsAction() {
    const scanner = lastStatus.scanner;
    if (el.setScannerMode.value === "manual") { return "save"; }
    return scanner.connected && scanner.mode === el.setScannerMode.value ? "disconnect" : "connect";
  }

  function updateConnectionButton() {
    const labels = { save: "Speichern", connect: "Verbinden", disconnect: "Trennen" };
    el.connectionSaveBtn.textContent = labels[openConnection === "pls" ? plsAction() : "save"];
  }
  el.setScannerMode.addEventListener("change", updateConnectionButton);

  function showConnectionError(text) {
    el.connectionError.textContent = text;
    el.connectionError.classList.toggle("hidden", !text);
  }

  document.querySelectorAll("[data-connection]").forEach(function (button) {
    button.addEventListener("click", async function () {
      const device = button.dataset.connection;
      // Nothing can be saved during a run, and the dialog would cover STOP.
      if (lastStatus && lastStatus.sequence_state !== "IDLE") {
        showFeedback("Verbindungen lassen sich nur im Zustand „Bereit“ ändern.", true);
        return;
      }
      try {
        await loadConnectionSettings();
      } catch (err) {
        showFeedback("Einstellungen konnten nicht geladen werden: " + err.message, true);
        return;
      }
      openConnection = device;
      showConnectionError("");
      el.connectionTitle.textContent = CONNECTIONS[device].title;
      updateConnectionButton();
      // The server swaps the PLS alone; every other change reconnects all devices.
      el.connectionReconnectHint.classList.toggle("hidden", device === "pls");
      el.connectionModal.querySelectorAll("[data-device]").forEach(function (part) {
        part.classList.toggle("hidden", part.dataset.device !== device);
      });
      el.connectionModal.classList.remove("hidden");
      el.connectionModal.querySelector("[data-device='" + device + "'] select").focus();
    });
  });
  el.connectionCancelBtn.addEventListener("click", function () { el.connectionModal.classList.add("hidden"); });
  el.setScanPortsBtn.addEventListener("click", async function () {
    try {
      const data = await apiRequest("GET", "/api/settings");
      fillPorts(data.ports || [], el.setSerialPort.value);
    } catch (err) {
      showConnectionError(err.message);
    }
  });
  el.connectionSaveBtn.addEventListener("click", async function () {
    showConnectionError("");
    const action = openConnection === "pls" ? plsAction() : "reconnect";
    const done = {
      save: "PLS-Modus gespeichert.",
      connect: "PLS verbunden.",
      disconnect: "PLS getrennt.",
      reconnect: "Gespeichert, Geräte neu verbunden.",
    };
    try {
      let res = await apiRequest("POST", "/api/settings", CONNECTIONS[openConnection].values());
      if (action === "connect" || action === "disconnect") {
        res = await apiRequest("POST", "/api/scanner/" + action, {});
      }
      el.connectionModal.classList.add("hidden");
      renderStatus(res);
      pollHealth();
      showFeedback(done[action], false);
    } catch (err) {
      showConnectionError(err.message);
    }
  });

  // --- Workspace layout: panels, splitters, sections and tabs (stored per computer) ---
  const LEFT_SHARE = 0.316;
  const DEFAULT_LAYOUT = {
    left: null, // null: LEFT_SHARE of the window
    bottom: 165,
    panels: { stage: true, pls: true, data: true },
    sections: { "stage-manual": false, "stage-auto": false, "stage-zero": false, "pls-manual": false, "pls-auto": false, "pls-params": false },
  };
  const workspace = document.getElementById("workspace");
  const sections = Array.from(document.querySelectorAll("details[data-section]"));

  function loadLayout() {
    let saved = {};
    try {
      saved = JSON.parse(localStorage.getItem(LAYOUT_KEY)) || {};
    } catch (_err) {
      saved = {};
    }
    return Object.assign({}, DEFAULT_LAYOUT, saved, {
      panels: Object.assign({}, DEFAULT_LAYOUT.panels, saved.panels),
      sections: Object.assign({}, DEFAULT_LAYOUT.sections, saved.sections),
    });
  }
  let layout = loadLayout();

  function clamp(value, min, max) {
    return Math.round(Math.max(min, Math.min(Math.max(min, max), Number(value) || min)));
  }

  // Minimum sizes follow the UI scale, so the controls always fit.
  function panelSize(key) {
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
    return key === "left"
      ? clamp(layout.left ?? workspace.clientWidth * LEFT_SHARE, 17.5 * rem, workspace.clientWidth * 0.5)
      : clamp(layout.bottom, 7 * rem, workspace.clientHeight * 0.7);
  }

  function applyLayout() {
    workspace.style.setProperty("--left-w", panelSize("left") + "px");
    workspace.style.setProperty("--bottom-h", panelSize("bottom") + "px");
    ["stage", "pls", "data"].forEach(function (name) {
      document.getElementById("panel-" + name).classList.toggle("hidden", !layout.panels[name]);
      document.querySelector("[data-panel='" + name + "']").setAttribute("aria-pressed", String(layout.panels[name]));
    });
    const leftVisible = layout.panels.stage || layout.panels.pls;
    document.getElementById("col-left").classList.toggle("hidden", !leftVisible);
    document.getElementById("split-left").classList.toggle("hidden", !leftVisible);
    document.getElementById("split-bottom").classList.toggle("hidden", !layout.panels.data);
    sections.forEach(function (section) { section.open = layout.sections[section.dataset.section]; });
  }

  function saveLayout() {
    localStorage.setItem(LAYOUT_KEY, JSON.stringify(layout));
    applyLayout();
  }

  // Bring a control the operator needs now into view, even if its section was closed.
  function revealSection(panel, section) {
    layout.panels[panel] = true;
    layout.sections[section] = true;
    saveLayout();
    const target = section === "pls-manual" ? el.manualScanBox : document.querySelector("[data-section='" + section + "']");
    target.scrollIntoView({ block: "nearest" });
  }

  function bindSplitter(id, key, sizeAt, arrows) {
    const splitter = document.getElementById(id);
    splitter.addEventListener("pointerdown", function (event) {
      event.preventDefault();
      splitter.setPointerCapture(event.pointerId);
    });
    splitter.addEventListener("pointermove", function (event) {
      if (splitter.hasPointerCapture(event.pointerId)) {
        layout[key] = sizeAt(event, workspace.getBoundingClientRect());
        layout[key] = panelSize(key);
        applyLayout();
      }
    });
    splitter.addEventListener("pointerup", saveLayout);
    splitter.addEventListener("keydown", function (event) {
      if (arrows[event.key]) {
        event.preventDefault();
        layout[key] = panelSize(key) + arrows[event.key];
        layout[key] = panelSize(key);
        saveLayout();
      }
    });
  }
  bindSplitter("split-left", "left", function (event, box) { return event.clientX - box.left; }, { ArrowLeft: -20, ArrowRight: 20 });
  bindSplitter("split-bottom", "bottom", function (event, box) { return box.bottom - event.clientY; }, { ArrowUp: 20, ArrowDown: -20 });

  document.querySelectorAll("[data-panel]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      layout.panels[btn.dataset.panel] = !layout.panels[btn.dataset.panel];
      saveLayout();
    });
  });
  sections.forEach(function (section) {
    section.querySelector("summary").addEventListener("click", function (event) {
      event.preventDefault();
      layout.sections[section.dataset.section] = !section.open;
      saveLayout();
    });
  });
  document.getElementById("layout-reset-btn").addEventListener("click", function () {
    localStorage.removeItem(LAYOUT_KEY);
    layout = loadLayout();
    applyLayout();
  });
  window.addEventListener("resize", applyLayout);
  applyLayout();

  const tabs = Array.from(document.querySelectorAll(".dock-tabs [role='tab']"));
  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      tabs.forEach(function (other) {
        other.setAttribute("aria-selected", String(other === tab));
        document.getElementById(other.getAttribute("aria-controls")).classList.toggle("hidden", other !== tab);
      });
      if (tab.id === "tab-log") { refreshLogs(); }
    });
  });
  window.setInterval(function () {
    if (layout.panels.data && !el.logPane.classList.contains("hidden")) { refreshLogs(); }
  }, 2000);

  // The name field takes the place of the project list while a project is created.
  function showProjectForm(open) {
    el.projectNewPopover.classList.toggle("hidden", !open);
    el.projectSelect.classList.toggle("hidden", open);
    el.projectNewToggleBtn.textContent = open ? "Zurück" : "Neu";
    el.projectNewToggleBtn.setAttribute("aria-expanded", String(open));
    if (open) { el.projectNameInput.focus(); }
  }

  if (el.projectNewToggleBtn && el.projectNewPopover) {
    el.projectNewToggleBtn.addEventListener("click", function () {
      showProjectForm(el.projectNewPopover.classList.contains("hidden"));
    });
  }

  if (el.projectCreateBtn) {
    el.projectCreateBtn.addEventListener("click", function () {
      const name = el.projectNameInput ? el.projectNameInput.value.trim() : "";
      if (!name) {
        showFeedback("Bitte einen Projektnamen eingeben.", true);
        return;
      }
      runAction("POST", "/api/projects", { name: name }, "Projekt '" + name + "' angelegt und aktiviert.");
      if (el.projectNameInput) {
        el.projectNameInput.value = "";
      }
      showProjectForm(false);
    });
  }

  if (el.projectNameInput) {
    el.projectNameInput.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && el.projectCreateBtn && !el.projectCreateBtn.disabled) {
        event.preventDefault();
        el.projectCreateBtn.click();
      }
    });
  }

  if (el.projectSelect) {
    el.projectSelect.addEventListener("change", function () {
      const pid = el.projectSelect.value;
      if (pid) {
        runAction("POST", "/api/projects/select", { project_id: pid }, "Aktives Projekt gewechselt: " + pid);
      }
    });
  }

  // Keyboard shortcuts intentionally do NOT trigger ESTOP (Escape can be hit accidentally).

  // Theme initialization (default: dark mode, controlled via Sun/Moon buttons in Settings)
  const themeLightBtn = document.getElementById("theme-light-btn");
  const themeDarkBtn = document.getElementById("theme-dark-btn");
  function applyTheme(theme) {
    const resolved = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", resolved);
    localStorage.setItem(THEME_STORAGE_KEY, resolved);
    if (themeLightBtn) {
      themeLightBtn.classList.toggle("is-selected", resolved === "light");
    }
    if (themeDarkBtn) {
      themeDarkBtn.classList.toggle("is-selected", resolved === "dark");
    }
  }
  applyTheme(localStorage.getItem(THEME_STORAGE_KEY) || "dark");
  if (themeLightBtn) {
    themeLightBtn.addEventListener("click", function () { applyTheme("light"); });
  }
  if (themeDarkBtn) {
    themeDarkBtn.addEventListener("click", function () { applyTheme("dark"); });
  }

  // Desktop app mode (?desktop=1): hide manual token input bar since token is injected internally
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("desktop") === "1") {
    const tokenBar = document.querySelector(".topbar-center");
    if (tokenBar) {
      tokenBar.classList.add("hidden");
    }
  }

  // Initialization: accept local auto-open #token=... fragment, then clear URL hash
  const hashMatch = window.location.hash.match(/^#token=([^&]+)$/);
  if (hashMatch && hashMatch[1]) {
    const hashToken = decodeURIComponent(hashMatch[1]).trim();
    if (hashToken) {
      el.tokenInput.value = hashToken;
      localStorage.setItem(TOKEN_STORAGE_KEY, hashToken);
    }
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
  } else {
    const savedToken = localStorage.getItem(TOKEN_STORAGE_KEY);
    if (savedToken) {
      el.tokenInput.value = savedToken;
    }
  }
  renderWarmup();
  pollHealth();
  pollStatus();
  window.setInterval(pollStatus, POLL_INTERVAL_MS);
  void lastStatus;
})();

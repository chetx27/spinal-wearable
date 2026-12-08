(() => {
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const ui = {
    nav: $$(".nav-item"),
    pages: $$(".page"),
    appShell: $("#appShell"),
    previewOptions: $$(".preview-option"),
    relaxControls: $("#relaxControls"),
    restButton: $("#restButton"),
    restBanner: $("#restBanner"),
    restTitle: $("#restTitle"),
    restMessage: $("#restMessage"),
    restCountdown: $("#restCountdown"),
    endRestButton: $("#endRestButton"),
    restDuration: $("#restDuration"),
    restDurationValue: $("#restDurationValue"),
    demoButton: $("#demoButton"),
    recordButton: $("#recordButton"),
    streamDot: $("#streamDot"),
    streamStatus: $("#streamStatus"),
    subjectId: $("#subjectId"),
    baselineValue: $("#baselineValue"),
    sidebarBaseline: $("#sidebarBaseline"),
    thetaT: $("#thetaT"),
    thetaL: $("#thetaL"),
    delta: $("#deltaValue"),
    deltaNote: $("#deltaNote"),
    gate: $("#gateValue"),
    gateProgress: $("#gateProgress"),
    gateNote: $("#gateNote"),
    excess: $("#excessValue"),
    verdictIcon: $("#verdictIcon"),
    verdictLabel: $("#verdictLabel"),
    verdictCopy: $("#verdictCopy"),
    sessionClock: $("#sessionClock"),
    chart: $("#angleChart"),
    chartEmpty: $("#chartEmpty"),
    uprightButton: $("#uprightButton"),
    sampleRate: $("#sampleRate"),
    chartSource: $("#chartSource"),
    transport: $("#transportValue"),
    deviceRate: $("#deviceRate"),
    activityButtons: $$(".activity-buttons button"),
    labelStatus: $("#labelStatus"),
    timeline: $("#timelineTrack"),
    toast: $("#toast"),
    dialog: $("#infoDialog"),
  };

  const state = {
    running: false,
    resting: false,
    restReminderDue: false,
    recording: false,
    subject: "S-014",
    label: "unlabelled",
    baseline: null,
    current: { thetaT: null, thetaL: null, delta: null },
    samples: [],
    markers: [],
    sessions: [],
    gateSeconds: 0,
    alertActive: false,
    alertCount: 0,
    tick: 0,
    startAt: 0,
    recordingAt: 0,
    recordingRestDuration: 0,
    restStartedAt: 0,
    restEndsAt: 0,
    restDurationMinutes: 0,
    calibrationTimer: null,
    toastTimer: null,
    restTimer: null,
  };

  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
  const round = (value, digits = 1) => Number(value.toFixed(digits));
  const formatAngle = (value) => value === null ? "—" : round(value).toFixed(1);
  const nowStamp = () => new Date().toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);

  function showToast(message) {
    ui.toast.textContent = message;
    ui.toast.classList.add("visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => ui.toast.classList.remove("visible"), 2600);
  }

  function switchPage(name) {
    const titles = { live: "Live monitor", calibration: "Calibration", sessions: "Sessions & results" };
    ui.pages.forEach((page) => page.classList.toggle("active", page.id === `page-${name}`));
    ui.nav.forEach((button) => button.classList.toggle("active", button.dataset.page === name));
    $("#breadcrumbPage").textContent = titles[name];
    if (name === "sessions") renderSessions();
    if (name === "live") requestAnimationFrame(drawChart);
  }

  function setPreviewSize(size) {
    const phonePreview = size === "phone";
    ui.appShell.classList.toggle("preview-phone", phonePreview);
    document.body.classList.toggle("phone-preview", phonePreview);
    ui.previewOptions.forEach((button) => {
      const selected = button.dataset.preview === size;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    requestAnimationFrame(drawChart);
  }

  function setBaseline(value) {
    state.baseline = round(value, 2);
    ui.baselineValue.textContent = state.baseline.toFixed(1);
    ui.sidebarBaseline.textContent = `${state.baseline.toFixed(1)}° set`;
    $("#captureBaseline").textContent = `${state.baseline.toFixed(1)}°`;
    $("#calibrationStatus").textContent = "BASELINE SET";
    $("#calibrationStatus").classList.add("set");
    $("#beginCalibration").disabled = false;
    $("#testSignalButton").disabled = false;
    $("#retryCalibration").disabled = false;
    renderSessions();
  }

  function demoReading() {
    const t = state.tick / 62.5;
    const slouchWave = Math.pow(Math.max(0, Math.sin(t * 0.13 - 1.1)), 4);
    const hingeWave = Math.pow(Math.max(0, Math.sin(t * 0.085 + 1.4)), 8);
    const commonTilt = 16 + Math.sin(t * 0.54) * 5 + Math.sin(t * 0.12) * 3 + hingeWave * 18;
    const excess = 3 + Math.sin(t * 0.34) * 2.3 + slouchWave * 25;
    const noise = () => (Math.random() - .5) * .9;
    const thetaL = clamp(commonTilt + noise(), -5, 65);
    const thetaT = clamp(commonTilt + excess + noise(), -5, 65);
    return { thetaT, thetaL, delta: Math.abs(thetaT - thetaL) };
  }

  function startStream() {
    if (state.running) return;
    state.running = true;
    state.tick = 0;
    state.startAt = Date.now();
    state.samples = [];
    state.markers = [];
    state.gateSeconds = 0;
    state.alertActive = false;
    state.alertCount = 0;
    state.baseline = null;
    state.label = "unlabelled";
    ui.baselineValue.textContent = "—";
    ui.sidebarBaseline.textContent = "Not set";
    $("#calibrationStatus").textContent = "BASELINE NOT SET";
    $("#calibrationStatus").classList.remove("set");
    $("#captureBaseline").textContent = "—";
    $("#beginCalibration").disabled = false;
    $("#retryCalibration").disabled = true;
    $("#testSignalButton").disabled = true;
    ui.recordButton.disabled = true;
    ui.restButton.disabled = false;
    ui.demoButton.innerHTML = '<span class="button-play">Ⅱ</span> Stop demo';
    ui.streamStatus.textContent = "Demo stream · simulated";
    ui.streamDot.classList.add("running");
    ui.streamDot.parentElement.classList.add("running");
    $(".live-pulse").classList.add("active");
    ui.chartEmpty.hidden = true;
    ui.chartSource.textContent = "SIMULATED · 25 HZ";
    ui.transport.textContent = "Demo simulator";
    ui.deviceRate.textContent = "25 Hz · simulated";
    $("#deviceBadge").textContent = "SIMULATED";
    $("#deviceBadge").style.color = "#6b9579";
    ui.activityButtons.forEach((button) => button.classList.remove("selected"));
    ui.labelStatus.textContent = "NOT MARKED";
    ui.labelStatus.classList.remove("marked");
    $("#demoBanner").hidden = false;
    state.samples.length = 0;
    updateVerdict("Awaiting calibration", "Capture a personal upright baseline before the alert gate can activate.", "neutral");
    addMarker("Demo stream started");
    streamTick();
    state.streamTimer = setInterval(streamTick, 40);
    showToast("Simulated stream started. Calibrate before recording.");
  }

  function stopStream() {
    if (!state.running) return;
    if (state.recording) stopRecording();
    if (state.resting) endRestBreak(false);
    state.running = false;
    clearInterval(state.streamTimer);
    clearInterval(state.clockTimer);
    ui.demoButton.innerHTML = '<span class="button-play">▶</span> Start demo';
    ui.streamStatus.textContent = "Demo paused";
    ui.streamDot.classList.remove("running");
    ui.streamDot.parentElement.classList.remove("running");
    $(".live-pulse").classList.remove("active");
    ui.recordButton.disabled = true;
    ui.restButton.disabled = true;
    ui.recordButton.textContent = "Start recording";
    ui.recordButton.innerHTML = '<span class="record-dot"></span> Start recording';
    ui.chartSource.textContent = "DEMO STREAM OFF";
    ui.sampleRate.textContent = state.samples.length ? "Stream stopped · previous samples retained" : "No samples yet";
    ui.transport.textContent = "Not connected";
    ui.deviceRate.textContent = "—";
    $("#deviceBadge").textContent = "SIMULATOR";
    state.gateSeconds = 0;
    state.alertActive = false;
    ui.gate.textContent = "00";
    ui.gateProgress.style.width = "0%";
    ui.gateNote.textContent = state.baseline === null ? "Needs calibration" : "Monitoring stopped";
    updateVerdict("Monitoring paused", "Start a new demo stream to resume sample collection and posture alerts.", "neutral");
    showToast("Demo stream paused.");
  }

  function startRestBreak() {
    if (!state.running || state.resting) return;
    state.restDurationMinutes = Number(ui.restDuration.value);
    state.resting = true;
    state.restReminderDue = false;
    state.restStartedAt = Date.now();
    state.restEndsAt = state.restDurationMinutes > 0
      ? state.restStartedAt + state.restDurationMinutes * 60 * 1000
      : 0;
    clearInterval(state.streamTimer);
    state.streamTimer = null;
    state.gateSeconds = 0;
    state.alertActive = false;
    ui.gate.textContent = "00";
    ui.gateProgress.style.width = "0%";
    ui.gateNote.textContent = "Paused during rest";
    if (state.calibrationTimer) {
      clearInterval(state.calibrationTimer);
      state.calibrationTimer = null;
      $("#calibrationRing").classList.remove("running");
      $("#calibrationState").textContent = "Paused for rest break";
      $("#calibrationHint").textContent = "Resume monitoring before starting a new 10-second capture.";
      $("#beginCalibration").disabled = false;
    }
    ui.relaxControls.hidden = true;
    ui.restBanner.hidden = false;
    ui.restTitle.textContent = state.restDurationMinutes === 0 ? "Break started · no timer" : "Enjoy your break";
    ui.restMessage.textContent = state.restDurationMinutes === 0
      ? "No reminder is set. Tracking stays paused until you resume."
      : "Tracking and alerts are paused. Reminder in";
    ui.restCountdown.hidden = state.restDurationMinutes === 0;
    ui.restButton.disabled = true;
    ui.endRestButton.disabled = false;
    ui.endRestButton.textContent = "Resume monitoring";
    ui.streamStatus.textContent = "Rest · paused";
    ui.streamDot.classList.remove("running");
    ui.streamDot.parentElement.classList.remove("running");
    ui.chartSource.textContent = "REST BREAK · PAUSED";
    ui.sampleRate.textContent = "No samples collected during rest";
    ui.recordButton.disabled = !state.recording;
    if (state.recording) {
      ui.recordButton.innerHTML = `<span class="record-dot"></span> Stop recording · paused ${formatElapsed(getRecordingElapsed())}`;
    }
    updateVerdict("Break in progress", "Relax in any position you like. Tracking and alerts stay paused until you resume.", "neutral");
    if (state.restDurationMinutes > 0) {
      updateRestCountdown();
      state.restTimer = setInterval(updateRestCountdown, 1000);
    } else {
      ui.restCountdown.textContent = "";
    }
    addMarker(state.restDurationMinutes > 0
      ? `Break started · ${state.restDurationMinutes} minutes`
      : "Break started · no timer", "rest");
  }

  function updateRestCountdown() {
    const remaining = Math.max(0, state.restEndsAt - Date.now());
    ui.restCountdown.textContent = formatCountdown(remaining);
    if (remaining === 0) showRestReminder();
  }

  function showRestReminder() {
    if (!state.resting || state.restReminderDue) return;
    clearInterval(state.restTimer);
    state.restTimer = null;
    state.restReminderDue = true;
    state.restEndsAt = 0;
    ui.restTitle.textContent = "Your break is over";
    ui.restMessage.textContent = "Turn your sensors back on when you're ready. Tracking stays paused until you resume.";
    ui.restCountdown.hidden = true;
    ui.endRestButton.textContent = "Sensors are on — resume";
    ui.streamStatus.textContent = "Break over · paused";
    updateVerdict("Break is over", "Turn your sensors back on when you're ready. Alerts stay off until you resume monitoring.", "neutral");
    showToast("Break time is over. Turn your sensors back on when you're ready.");
  }

  function endRestBreak(resumeMonitoring = true) {
    if (!state.resting) return;
    clearInterval(state.restTimer);
    state.restTimer = null;
    const restDuration = Date.now() - state.restStartedAt;
    if (state.recording) state.recordingRestDuration += restDuration;
    state.resting = false;
    state.restReminderDue = false;
    state.restStartedAt = 0;
    state.restEndsAt = 0;
    ui.restBanner.hidden = true;
    ui.relaxControls.hidden = false;
    ui.restButton.disabled = !state.running;
    ui.endRestButton.disabled = false;
    ui.endRestButton.textContent = "Resume monitoring";
    ui.restCountdown.hidden = false;
    ui.streamDot.classList.toggle("running", resumeMonitoring && state.running);
    ui.streamDot.parentElement.classList.toggle("running", resumeMonitoring && state.running);
    if (!resumeMonitoring || !state.running) return;
    ui.streamStatus.textContent = "Demo stream · simulated";
    ui.chartSource.textContent = "SIMULATED · 25 HZ";
    ui.recordButton.disabled = !state.recording && state.baseline === null;
    if (state.recording) ui.recordButton.innerHTML = `<span class="record-dot"></span> Stop recording · ${formatElapsed(getRecordingElapsed())}`;
    state.streamTimer = setInterval(streamTick, 40);
    addMarker("Monitoring resumed after rest", "");
    showToast("Monitoring resumed. Check that your sensors are on.");
  }

  function updateRestDuration() {
    const minutes = Number(ui.restDuration.value);
    ui.restDurationValue.textContent = minutes === 0
      ? "No timer"
      : minutes === 60 ? "1 hour" : `${minutes} minutes`;
  }

  function streamTick() {
    if (state.resting) return;
    state.tick += 1;
    const reading = demoReading();
    state.current = reading;
    const timestamp = new Date();
    const sample = {
      timestamp: timestamp.toISOString(),
      elapsed_s: Number(((Date.now() - state.startAt) / 1000).toFixed(1)),
      subject: state.subject,
      pitchT: round(reading.thetaT, 2),
      pitchL: round(reading.thetaL, 2),
      dtheta: round(reading.delta, 2),
      baseline: state.baseline === null ? "" : state.baseline,
      excess: state.baseline === null ? "" : round(reading.delta - state.baseline, 2),
      alert: state.alertActive ? 1 : 0,
      label: state.label,
      source: "simulated",
    };
    state.samples.push(sample);
    if (state.samples.length > 1500) state.samples.shift();
    updateReadouts(reading);
    updateGate(reading.delta);
    updateSpine(reading);
    updateClock();
    if (state.tick % 10 === 1) drawChart();
    ui.sampleRate.textContent = "25 Hz · preview updated every 400 ms";
    ui.recordButton.disabled = state.baseline === null;
    if (state.recording) {
      state.sessionSamples.push({ ...sample });
      ui.recordButton.innerHTML = `<span class="record-dot"></span> Stop recording · ${formatElapsed(Date.now() - state.recordingAt)}`;
    }
  }

  function updateReadouts(reading) {
    ui.thetaT.textContent = formatAngle(reading.thetaT);
    ui.thetaL.textContent = formatAngle(reading.thetaL);
    ui.delta.textContent = formatAngle(reading.delta);
    const excess = state.baseline === null ? null : reading.delta - state.baseline;
    ui.excess.textContent = excess === null ? "—" : `${excess >= 0 ? "+" : ""}${formatAngle(excess)}°`;
    if (excess === null) {
      ui.deltaNote.textContent = "Calibrate to compare";
      ui.deltaNote.style.color = "#7c9f8a";
    } else {
      ui.deltaNote.textContent = excess > 0 ? `${formatAngle(excess)}° above baseline` : `${formatAngle(Math.abs(excess))}° below baseline`;
      ui.deltaNote.style.color = excess > 15 ? "#b77755" : "#7c9f8a";
    }
  }

  function updateGate(delta) {
    if (state.baseline === null) {
      state.gateSeconds = 0;
      ui.gateNote.textContent = "Needs calibration";
      ui.gateProgress.style.width = "0%";
      ui.gate.textContent = "00";
      updateVerdict("Awaiting calibration", "Capture a personal upright baseline before the alert gate can activate.", "neutral");
      return;
    }
    const excess = delta - state.baseline;
    if (excess > 15) {
      state.gateSeconds = Math.min(15, state.gateSeconds + .04);
      ui.gateNote.textContent = "Above threshold · continuous";
    } else {
      state.gateSeconds = 0;
      ui.gateNote.textContent = excess > 0 ? "Below 15° excess" : "Within personal baseline";
    }
    ui.gate.textContent = String(Math.floor(state.gateSeconds)).padStart(2, "0");
    ui.gateProgress.style.width = `${(state.gateSeconds / 15) * 100}%`;
    if (state.gateSeconds >= 15) {
      if (!state.alertActive) {
        state.alertCount += 1;
        if (state.recording) state.sessionAlertCount += 1;
        addMarker("15s slouch gate reached", "slouch");
      }
      state.alertActive = true;
      updateVerdict("Slouch detected", "Excess angle stayed above 15° for 15 continuous seconds.", "alert");
    } else if (excess > 15) {
      state.alertActive = false;
      updateVerdict("Threshold crossed", "The 15-second confirmation gate is still running.", "warning");
    } else if (excess > 6) {
      state.alertActive = false;
      updateVerdict("Posture shifting", "A brief change is not an alert. The continuous gate resets below threshold.", "warning");
    } else {
      state.alertActive = false;
      updateVerdict("Within baseline", "No sustained differential deviation. Movement shared by both sensors stays in context.", "good");
    }
  }

  function updateVerdict(label, copy, tone) {
    ui.verdictLabel.textContent = label;
    ui.verdictCopy.textContent = copy;
    ui.verdictIcon.className = `verdict-icon${tone === "warning" ? " warning" : tone === "alert" ? " alert" : ""}`;
    ui.verdictLabel.className = `verdict-label${tone === "warning" ? " warning" : tone === "alert" ? " alert" : ""}`;
    ui.verdictIcon.innerHTML = tone === "alert" ? "<span>!</span>" : tone === "warning" ? "<span>↗</span>" : tone === "good" ? "<span>✓</span>" : "<span>·</span>";
  }

  function updateSpine(reading) {
    const path = $("#spinePath");
    const glow = $("#spineGlowPath");
    const t4 = $("#sensorT4");
    const l3 = $("#sensorL3");
    const delta = state.baseline === null ? 0 : reading.delta - state.baseline;
    const bend = clamp((reading.thetaL - 15) * .55, -14, 20);
    const offset = clamp(delta * .75, -8, 24);
    const p0 = { x: 240, y: 48 };
    const p1 = { x: 240 + bend * .32, y: 105 };
    const p2 = { x: 240 + bend + offset * .28, y: 170 };
    const p3 = { x: 240 + bend * .6 + offset, y: 235 };
    const p4 = { x: 240 + bend * .3 + offset * 1.1, y: 300 };
    const d = `M${p0.x} ${p0.y} C${p0.x} 83 ${p1.x} 82 ${p1.x} ${p1.y} C${p1.x} 132 ${p2.x} 138 ${p2.x} ${p2.y} C${p2.x} 199 ${p3.x} 203 ${p3.x} ${p3.y} C${p3.x} 267 ${p4.x} 274 ${p4.x} ${p4.y}`;
    path.setAttribute("d", d);
    glow.setAttribute("d", d);
    t4.setAttribute("transform", `translate(${p1.x}, ${p1.y})`);
    l3.setAttribute("transform", `translate(${p3.x}, ${p3.y})`);
    const vertebrae = $("#vertebrae");
    if (!vertebrae.childElementCount) {
      for (let i = 0; i < 17; i += 1) {
        const y = 61 + i * 14;
        const size = i < 5 ? 7 - i * .35 : i > 12 ? 6 + (i - 12) * .45 : 5.2;
        const x = 240 + bend * ((y - 48) / 252) + offset * clamp((y - 135) / 165, 0, 1);
        const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
        rect.setAttribute("class", `vertebra${i % 2 ? " disc" : ""}`);
        rect.setAttribute("x", String(x - size));
        rect.setAttribute("y", String(y - 3.2));
        rect.setAttribute("width", String(size * 2));
        rect.setAttribute("height", String(i % 2 ? 2 : 6.4));
        rect.setAttribute("rx", "2.5");
        if (i % 2 === 0) vertebrae.appendChild(rect);
        if (i < 16 && i % 2 === 0) {
          const disc = document.createElementNS("http://www.w3.org/2000/svg", "rect");
          disc.setAttribute("class", "vertebra disc");
          disc.setAttribute("x", String(x - size * .72));
          disc.setAttribute("y", String(y + 4.3));
          disc.setAttribute("width", String(size * 1.44));
          disc.setAttribute("height", "2");
          disc.setAttribute("rx", "1");
          vertebrae.appendChild(disc);
        }
      }
    }
    const heat = clamp(delta, 0, 36);
    const color = heat > 25 ? "#cb796a" : heat > 14 ? "#d1a069" : "#80ae95";
    $$(".vertebra:not(.disc)").forEach((item, index) => {
      item.style.fill = index > 5 && heat > 0 ? color : "#80ae95";
    });
  }

  function drawChart() {
    const canvas = ui.chart;
    if (!canvas || !canvas.clientWidth) return;
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    ctx.clearRect(0, 0, width, height);
    const pad = { top: 7, right: 3, bottom: 3, left: 0 };
    const plotWidth = width - pad.left - pad.right;
    const plotHeight = height - pad.top - pad.bottom;
    ctx.lineWidth = 1;
    for (let line = 0; line <= 4; line += 1) {
      const y = pad.top + (plotHeight * line) / 4;
      ctx.strokeStyle = "#edf0eb";
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(width, y);
      ctx.stroke();
    }
    const data = state.samples.slice(-1500);
    if (!data.length) return;
    const xAt = (index) => pad.left + (index / Math.max(data.length - 1, 1)) * plotWidth;
    const yAt = (value) => pad.top + (1 - clamp(value, 0, 60) / 60) * plotHeight;
    if (state.baseline !== null) {
      const y = yAt(state.baseline + 15);
      ctx.save();
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = "#c5b28d";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
      ctx.restore();
      const alertStart = data.findIndex((sample) => sample.alert === 1);
      if (alertStart !== -1) {
        ctx.fillStyle = "#c8796810";
        ctx.fillRect(xAt(alertStart), pad.top, width - xAt(alertStart), plotHeight);
      }
    }
    const lines = [
      { key: "pitchT", color: "#6b94c5", width: 1.7 },
      { key: "pitchL", color: "#76aa90", width: 1.7 },
      { key: "dtheta", color: "#c19356", width: 1.9 },
    ];
    for (const line of lines) {
      ctx.beginPath();
      ctx.strokeStyle = line.color;
      ctx.lineWidth = line.width;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      data.forEach((sample, index) => {
        const x = xAt(index);
        const y = yAt(sample[line.key]);
        if (!index) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();
    }
  }

  function updateClock() {
    const elapsed = Date.now() - state.startAt;
    ui.sessionClock.textContent = formatElapsed(elapsed);
    $("#timelineNow").textContent = formatElapsed(elapsed).toUpperCase();
    if (state.recording) {
      const restingLabel = state.resting ? " · paused" : "";
      ui.recordButton.innerHTML = `<span class="record-dot"></span> Stop recording${restingLabel} · ${formatElapsed(getRecordingElapsed())}`;
    }
  }

  function getRecordingElapsed(now = Date.now()) {
    const currentBreak = state.resting && state.recording ? now - state.restStartedAt : 0;
    return Math.max(0, now - state.recordingAt - state.recordingRestDuration - currentBreak);
  }

  function formatElapsed(ms) {
    const total = Math.floor(ms / 1000);
    return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  }

  function formatCountdown(ms) {
    const total = Math.ceil(Math.max(ms, 0) / 1000);
    return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  }

  function addMarker(message, kind = "") {
    if (!state.running) return;
    const elapsed = Date.now() - state.startAt;
    state.markers.push({ message, kind, elapsed, at: nowStamp() });
    const empty = ui.timeline.querySelector(".timeline-empty");
    if (empty) empty.remove();
    const marker = document.createElement("span");
    marker.className = `timeline-marker${kind ? ` event-${kind}` : ""}`;
    marker.title = `${formatElapsed(elapsed)} · ${message}`;
    marker.setAttribute("aria-label", marker.title);
    ui.timeline.appendChild(marker);
  }

  function setActivity(label) {
    if (state.resting) {
      showToast("Activity labels resume after the rest break.");
      return;
    }
    state.label = label;
    ui.activityButtons.forEach((button) => button.classList.toggle("selected", button.dataset.label === label));
    ui.labelStatus.textContent = label.toUpperCase();
    ui.labelStatus.classList.add("marked");
    addMarker(`Activity: ${label}`, label === "slouch" || label === "hinge" ? label : "");
    if (state.recording) state.sessionLabels.add(label);
    showToast(`Activity marked: ${label}`);
  }

  function startRecording() {
    if (!state.running || state.resting || state.baseline === null) return;
    state.recording = true;
    state.recordingAt = Date.now();
    state.recordingRestDuration = 0;
    state.sessionSamples = [];
    state.sessionLabels = new Set(state.label === "unlabelled" ? [] : [state.label]);
    state.sessionAlertCount = 0;
    ui.recordButton.classList.add("recording");
    ui.recordButton.innerHTML = '<span class="record-dot"></span> Stop recording · 00:00';
    addMarker("Recording started", "recording");
    state.clockTimer = setInterval(updateClock, 1000);
    showToast("Recording started. Samples include the current activity label.");
  }

  function stopRecording() {
    if (!state.recording) return;
    const duration = getRecordingElapsed();
    state.recording = false;
    const session = {
      id: `SS-${new Date().toISOString().slice(0, 10).replaceAll("-", "")}-${String(state.sessions.length + 1).padStart(2, "0")}`,
      subject: state.subject,
      startedAt: new Date(state.recordingAt).toISOString(),
      duration,
      samples: state.sessionSamples.map((sample) => ({ ...sample })),
      labels: [...state.sessionLabels],
      alerts: state.sessionAlertCount,
      baseline: state.baseline,
      source: "simulated",
    };
    if (session.samples.length) state.sessions.unshift(session);
    addMarker("Recording stopped", "recording");
    clearInterval(state.clockTimer);
    ui.recordButton.classList.remove("recording");
    ui.recordButton.disabled = state.resting || state.baseline === null;
    ui.recordButton.innerHTML = '<span class="record-dot"></span> Start recording';
    renderSessions();
    showToast(session.samples.length ? `Saved ${session.samples.length} simulated samples for ${session.subject}.` : "Recording stopped before samples were captured.");
  }

  function renderSessions() {
    const allSamples = state.sessions.reduce((sum, session) => sum + session.samples.length, 0);
    const alerts = state.sessions.reduce((sum, session) => sum + session.alerts, 0);
    $("#sessionCount").textContent = String(state.sessions.length);
    $("#sampleCount").textContent = String(allSamples);
    $("#alertCount").textContent = String(alerts);
    $("#resultsBaseline").textContent = state.baseline === null ? "—" : state.baseline.toFixed(1);
    $("#archiveCount").textContent = `${state.sessions.length} ${state.sessions.length === 1 ? "SESSION" : "SESSIONS"}`;
    $("#exportAllButton").disabled = state.sessions.length === 0;
    const rows = $("#sessionRows");
    if (!state.sessions.length) {
      rows.innerHTML = '<tr class="empty-row"><td colspan="8"><span>◷</span><strong>No sessions yet</strong><small>Start the demo, then record a session from Live monitor.</small></td></tr>';
      return;
    }
    rows.innerHTML = state.sessions.map((session, index) => `<tr>
      <td><span class="session-id">${escapeHtml(session.id)}</span></td>
      <td>${escapeHtml(session.subject)}</td>
      <td>${escapeHtml(new Date(session.startedAt).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }))}</td>
      <td class="session-duration">${formatElapsed(session.duration)}</td>
      <td class="session-samples">${session.samples.length}</td>
      <td class="session-labels">${escapeHtml(session.labels.join(", ") || "unlabelled")}</td>
      <td class="session-alerts">${session.alerts}</td>
      <td><button class="table-export" data-export="${index}">↓ CSV</button></td>
    </tr>`).join("");
  }

  function downloadCsv(sessions) {
    const columns = ["timestamp", "elapsed_s", "subject", "pitchT", "pitchL", "dtheta", "baseline", "excess", "alert", "label", "source"];
    const rows = sessions.flatMap((session) => session.samples);
    if (!rows.length) {
      showToast("No samples are available to export yet.");
      return;
    }
    const csv = [columns.join(","), ...rows.map((row) => columns.map((column) => {
      const value = row[column] ?? "";
      return `"${String(value).replaceAll('"', '""')}"`;
    }).join(","))].join("\r\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${sessions.length === 1 ? sessions[0].id : "spinesense-sessions"}.csv`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function startCalibration() {
    if (state.resting) {
      showToast("Resume monitoring before calibrating.");
      return;
    }
    if (!state.running) {
      showToast("Start the demo before calibrating.");
      return;
    }
    if (state.calibrationTimer) clearInterval(state.calibrationTimer);
    const start = Date.now();
    const duration = 10_000;
    const ring = $("#calibrationRing");
    const count = $("#calibrationCountdown");
    $("#calibrationState").textContent = "Hold upright";
    $("#calibrationHint").textContent = "Capturing the mean differential. Keep both sensors still and breathe normally.";
    ring.classList.remove("complete");
    ring.classList.add("running");
    $("#beginCalibration").disabled = true;
    $("#retryCalibration").disabled = true;
    const step = () => {
      const remaining = Math.max(0, duration - (Date.now() - start));
      count.textContent = String(Math.ceil(remaining / 1000));
      const values = state.samples.filter((sample) => Date.parse(sample.timestamp) >= start).map((sample) => sample.dtheta);
      if (remaining === 0) {
        clearInterval(state.calibrationTimer);
        state.calibrationTimer = null;
        ring.classList.remove("running");
        ring.classList.add("complete");
        count.textContent = "✓";
        if (values.length < 5) {
          $("#calibrationState").textContent = "Capture incomplete";
          $("#calibrationHint").textContent = "Not enough samples were captured. Keep the stream running and try again.";
          $("#beginCalibration").disabled = false;
          $("#retryCalibration").disabled = false;
          showToast("Calibration needs more samples. Please try again.");
          return;
        }
        const mean = values.reduce((sum, value) => sum + value, 0) / values.length;
        setBaseline(mean);
        $("#calibrationState").textContent = "Baseline captured";
        $("#calibrationHint").textContent = `Mean of ${values.length} simulated samples. Recalibrate if the fit or posture changes.`;
        $("#beginCalibration").disabled = false;
        $("#retryCalibration").disabled = false;
        addMarker(`Baseline captured · ${state.baseline.toFixed(1)}°`, "");
        showToast(`Personal baseline set to ${state.baseline.toFixed(1)}° (simulated).`);
      }
    };
    step();
    state.calibrationTimer = setInterval(step, 100);
  }

  ui.nav.forEach((button) => button.addEventListener("click", () => switchPage(button.dataset.page)));
  ui.previewOptions.forEach((button) => button.addEventListener("click", () => setPreviewSize(button.dataset.preview)));
  ui.demoButton.addEventListener("click", () => state.running ? stopStream() : startStream());
  ui.restButton.addEventListener("click", startRestBreak);
  ui.endRestButton.addEventListener("click", () => endRestBreak());
  ui.restDuration.addEventListener("input", updateRestDuration);
  ui.recordButton.addEventListener("click", () => state.recording ? stopRecording() : startRecording());
  ui.subjectId.addEventListener("change", () => {
    state.subject = ui.subjectId.value.trim().slice(0, 24) || "S-014";
    ui.subjectId.value = state.subject;
  });
  $("#beginCalibration").addEventListener("click", startCalibration);
  $("#retryCalibration").addEventListener("click", startCalibration);
  $("#backToLive").addEventListener("click", () => switchPage("live"));
  $("#testSignalButton").addEventListener("click", () => { switchPage("live"); showToast("Movement check ready. Mark each activity as you test it."); });
  $("#uprightButton").addEventListener("click", () => {
    const guide = $(".upright-guide");
    const visible = ui.uprightButton.getAttribute("aria-pressed") === "true";
    ui.uprightButton.setAttribute("aria-pressed", String(!visible));
    ui.uprightButton.textContent = visible ? "Show neutral reference" : "Hide neutral reference";
    guide.style.opacity = visible ? "0" : "1";
  });
  ui.activityButtons.forEach((button) => button.addEventListener("click", () => {
    if (!state.running) {
      showToast("Start the demo before marking activity.");
      return;
    }
    setActivity(button.dataset.label);
  }));
  $("#clearEvents").addEventListener("click", () => {
    state.markers = [];
    ui.timeline.innerHTML = '<div class="timeline-empty">Markers and posture events will appear here as the session runs.</div>';
  });
  $("#dismissBanner").addEventListener("click", () => { $("#demoBanner").hidden = true; });
  $("#helpButton").addEventListener("click", () => ui.dialog.showModal());
  $("#deviceInfoButton").addEventListener("click", () => ui.dialog.showModal());
  $("#hardwareInfoLink").addEventListener("click", () => ui.dialog.showModal());
  $$(".dialog-close, .dialog-done").forEach((button) => button.addEventListener("click", () => ui.dialog.close()));
  ui.dialog.addEventListener("click", (event) => {
    if (event.target === ui.dialog) ui.dialog.close();
  });
  $("#exportAllButton").addEventListener("click", () => downloadCsv(state.sessions));
  $("#sessionRows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-export]");
    if (button) downloadCsv([state.sessions[Number(button.dataset.export)]]);
  });
  window.addEventListener("resize", drawChart);
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && ui.dialog.open) ui.dialog.close();
  });
  renderSessions();
  drawChart();
})();

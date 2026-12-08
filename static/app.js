let selectedMode = 'demo';

const el = (id) => document.getElementById(id);

function setPill(node, text, tone = 'neutral') {
  node.textContent = text;
  node.className = `pill pill-${tone}`;
}

function renderMetrics(cv) {
  if (!cv) return;
  el('kpiHealth').textContent = cv.plant_detected ? `${cv.health_score}` : 'No Plant';
  el('kpiCanopy').textContent = `${cv.canopy_coverage_pct}%`;
  el('kpiExg').textContent = `${cv.mean_exg}`;
  el('kpiGli').textContent = `${cv.mean_gli}`;

  const lightTone = cv.light_status === 'Good' ? 'good' : (cv.light_status === 'Low Light' ? 'warn' : 'bad');
  setPill(el('lightPill'), `Light: ${cv.light_status} (${cv.brightness})`, lightTone);

  el('lblGreen').textContent = `Healthy Green: ${cv.green_ratio_pct}%`;
  el('lblYellow').textContent = `Yellowing: ${cv.yellow_ratio_pct}%`;
  el('lblBrown').textContent = `Dry/Brown: ${cv.brown_ratio_pct}%`;

  el('barGreen').style.width = `${cv.green_ratio_pct}%`;
  el('barYellow').style.width = `${cv.yellow_ratio_pct}%`;
  el('barBrown').style.width = `${cv.brown_ratio_pct}%`;
}

function renderAI(ai) {
  const box = el('aiContent');
  if (!ai) return;
  if (!ai.available) {
    setPill(el('aiStatusPill'), 'Setup Needed', 'warn');
    box.innerHTML = `<p class="muted">${ai.error || 'AI analysis unavailable.'}</p>`;
    return;
  }

  const status = ai.status || 'Analyzed';
  const tone = status === 'Healthy' ? 'good' : (status === 'Needs Attention' ? 'warn' : 'bad');
  setPill(el('aiStatusPill'), status, tone);

  const symptoms = (ai.symptoms || []).map((s) => `<li>${s}</li>`).join('');
  const actions = (ai.action_items || []).map((a) => `<li>${a}</li>`).join('');

  box.innerHTML = `
    <div><strong>Species Guess:</strong> ${ai.species_guess || 'Unknown'} &nbsp;|&nbsp; <strong>AI Score:</strong> ${ai.health_score_ai ?? '--'}/100</div>
    <p>${ai.summary || ''}</p>
    ${symptoms ? `<div><strong>Symptoms:</strong><ul>${symptoms}</ul></div>` : ''}
    ${ai.watering_advice ? `<div><strong>Watering:</strong> ${ai.watering_advice}</div>` : ''}
    ${ai.light_advice ? `<div><strong>Light:</strong> ${ai.light_advice}</div>` : ''}
    ${actions ? `<div style="margin-top:6px;"><strong>Recommended Actions:</strong><ul>${actions}</ul></div>` : ''}
  `;
}

let latestChecks = [];
let latestLiveCv = null;

function renderHistory(checks, growth) {
  latestChecks = checks || [];
  el('historyCount').textContent = `${checks.length} checks`;
  if (growth) {
    const sign = growth.delta_pct >= 0 ? '+' : '';
    const relSign = growth.relative_pct >= 0 ? '+' : '';
    const tone = growth.delta_pct > 0 ? 'good' : (growth.delta_pct < 0 ? 'warn' : 'neutral');
    setPill(el('growthPill'), `Growth: ${sign}${growth.delta_pct}% (${relSign}${growth.relative_pct}%)`, tone);
  } else {
    setPill(el('growthPill'), 'Growth: --', 'neutral');
  }
  const list = el('historyList');
  list.innerHTML = checks.slice(0, 12).map((c) => {
    const t = new Date(c.timestamp).toLocaleTimeString();
    const img = c.snapshot_file ? `<img src="/api/snapshots/${c.snapshot_file}" alt="snap" />` : '';
    return `<div class="history-item" data-snap-id="${c.id}">
      ${img}
      <div style="flex:1">
        <div><strong>Score ${c.cv.health_score}</strong> · Canopy ${c.cv.canopy_coverage_pct}% · ${c.source}</div>
        <div class="muted">${t}${c.ai?.status ? ` · AI: ${c.ai.status}` : ''}</div>
      </div>
    </div>`;
  }).join('');

  list.querySelectorAll('.history-item').forEach((node) => {
    node.addEventListener('click', () => openSnapshotModal(Number(node.dataset.snapId)));
  });

  const svg = el('trendChart');
  if (checks.length < 2) {
    svg.innerHTML = `<text x="260" y="60" text-anchor="middle" fill="#8ca193" font-size="12">Run at least 2 checks to view trend chart</text>`;
    return;
  }
  const ordered = [...checks].reverse();
  const w = 520, h = 110, pad = 14;
  const maxCov = Math.max(10, ...ordered.map((c) => c.cv.canopy_coverage_pct || 0));
  const ptsHealth = ordered.map((c, i) => {
    const x = pad + (i / (ordered.length - 1)) * (w - pad * 2);
    const y = h - pad - (Math.min(100, Math.max(0, c.cv.health_score)) / 100) * (h - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  const ptsCanopy = ordered.map((c, i) => {
    const x = pad + (i / (ordered.length - 1)) * (w - pad * 2);
    const y = h - pad - (Math.min(maxCov, Math.max(0, c.cv.canopy_coverage_pct)) / maxCov) * (h - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');

  svg.innerHTML = `
    <polyline fill="none" stroke="#38c172" stroke-width="2.5" points="${ptsHealth}" />
    <polyline fill="none" stroke="#38bdf8" stroke-width="2" stroke-dasharray="4 3" points="${ptsCanopy}" />
    <text x="12" y="16" fill="#6ee7a0" font-size="11">Health (0–100)</text>
    <text x="115" y="16" fill="#38bdf8" font-size="11">Canopy % (max ${maxCov.toFixed(1)}%)</text>
  `;
}

let wasDisconnected = false;

function getStreamUrl(withBust = false) {
  const view = el('viewModeSelect') ? el('viewModeSelect').value : 'normal';
  const base = `/api/stream?view=${encodeURIComponent(view)}`;
  return withBust ? `${base}&t=${Date.now()}` : base;
}

el('streamImg').addEventListener('error', () => {
  setTimeout(() => {
    el('streamImg').src = getStreamUrl(true);
  }, 1500);
});

async function refreshStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await res.json();
    if (wasDisconnected) {
      wasDisconnected = false;
      el('streamImg').src = getStreamUrl(true);
    }
    el('plantSubtitle').textContent = `Monitoring: ${data.plant_name}`;
    if (el('setPlantName') && !el('setPlantName').value) el('setPlantName').value = data.plant_name || '';
    if (el('setGrowNotes') && !el('setGrowNotes').value && data.grow_notes) el('setGrowNotes').value = data.grow_notes;
    setPill(el('connBadge'), `${data.camera.source}`, data.camera.connected ? 'good' : 'bad');
    syncCamSettings(data.camera.settings, data.camera.capabilities);
    setPill(el('aiBadge'), data.gemini_configured ? 'AI: Ready' : 'AI: Key Needed', data.gemini_configured ? 'good' : 'warn');
    if (el('quickAutoSnap')) el('quickAutoSnap').value = String(data.auto_interval_min || 0);
    if (data.live_cv) {
      latestLiveCv = data.live_cv;
      renderMetrics(data.live_cv);
    }
  } catch (err) {
    wasDisconnected = true;
    setPill(el('connBadge'), 'Disconnected', 'bad');
  }
}

async function refreshHistory() {
  const res = await fetch('/api/history?limit=25');
  const data = await res.json();
  if (data.ok) {
    renderHistory(data.checks, data.growth);
    const withAi = data.checks.find((c) => c.ai && c.ai.available);
    if (withAi) renderAI(withAi.ai);
  }
}

async function runAnalyze(useAi) {
  const btn = useAi ? el('analyzeAiBtn') : el('analyzeCvBtn');
  btn.disabled = true;
  if (useAi) setPill(el('aiStatusPill'), 'Analyzing...', 'warn');
  try {
    const res = await fetch('/api/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ use_ai: useAi }),
    });
    const data = await res.json();
    if (data.ok) {
      renderMetrics(data.check.cv);
      if (data.check.ai) renderAI(data.check.ai);
      await refreshHistory();
    }
  } finally {
    btn.disabled = false;
  }
}

// --- Camera Settings ---
let currentZoom = 1.0;
let currentPanX = 0.0;
let currentPanY = 0.0;

function syncCamSettings(s, caps) {
  if (!s) return;
  if (caps) {
    if (el('camResolution') && Array.isArray(caps.resolutions) && caps.resolutions.length) {
      el('camResolution').innerHTML = caps.resolutions
        .map((r) => `<option value="${r}">${r}</option>`)
        .join('');
    }
    if (el('camFps') && Array.isArray(caps.fps) && caps.fps.length) {
      el('camFps').innerHTML = caps.fps
        .map((f) => `<option value="${f}">${f} FPS</option>`)
        .join('');
    }
  }
  el('flipToggle').checked = !!s.flip_180;
  el('mirrorToggle').checked = !!s.mirror;
  el('camBrightness').value = s.brightness ?? 0;
  el('valBrightness').textContent = s.brightness ?? 0;
  el('camContrast').value = s.contrast ?? 1.0;
  el('valContrast').textContent = Number(s.contrast ?? 1.0).toFixed(2);
  el('camSaturation').value = s.saturation ?? 1.0;
  el('valSaturation').textContent = Number(s.saturation ?? 1.0).toFixed(2);
  currentZoom = Number(s.zoom ?? 1.0);
  currentPanX = Number(s.pan_x ?? 0.0);
  currentPanY = Number(s.pan_y ?? 0.0);
  el('camZoom').value = currentZoom;
  el('valZoom').textContent = `${currentZoom.toFixed(1)}x`;
  const vw = document.querySelector('.video-wrap');
  if (vw) vw.classList.toggle('pannable', currentZoom > 1.01);
  if (el('camResolution') && s.resolution) el('camResolution').value = s.resolution;
  if (el('camFps') && s.fps) el('camFps').value = String(s.fps);
}

async function pushCamSettings(patch) {
  const res = await fetch('/api/camera/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
  const data = await res.json();
  if (data.settings) syncCamSettings(data.settings);
}

el('flipToggle').addEventListener('change', (e) => pushCamSettings({ flip_180: e.target.checked }));
el('mirrorToggle').addEventListener('change', (e) => pushCamSettings({ mirror: e.target.checked }));
el('camResolution').addEventListener('change', (e) => pushCamSettings({ resolution: e.target.value }));
el('camFps').addEventListener('change', (e) => pushCamSettings({ fps: Number(e.target.value) }));

el('camBrightness').addEventListener('input', (e) => {
  el('valBrightness').textContent = e.target.value;
  pushCamSettings({ brightness: Number(e.target.value) });
});
el('camContrast').addEventListener('input', (e) => {
  el('valContrast').textContent = Number(e.target.value).toFixed(2);
  pushCamSettings({ contrast: Number(e.target.value) });
});
el('camSaturation').addEventListener('input', (e) => {
  el('valSaturation').textContent = Number(e.target.value).toFixed(2);
  pushCamSettings({ saturation: Number(e.target.value) });
});
el('camZoom').addEventListener('input', (e) => {
  el('valZoom').textContent = `${Number(e.target.value).toFixed(1)}x`;
  pushCamSettings({ zoom: Number(e.target.value) });
});

el('saveCamConfigBtn').addEventListener('click', async () => {
  const btn = el('saveCamConfigBtn');
  btn.disabled = true;
  try {
    const res = await fetch('/api/camera/save', { method: 'POST' });
    const data = await res.json();
    if (data.ok) {
      btn.textContent = 'Saved ✓';
      setTimeout(() => { btn.textContent = 'Save Camera Settings'; }, 1800);
    }
  } finally {
    btn.disabled = false;
  }
});

// --- Grab & Drag to Pan when Zoomed In ---
const videoWrap = document.querySelector('.video-wrap');
let isPanning = false;
let panStartClientX = 0;
let panStartClientY = 0;
let panStartX = 0;
let panStartY = 0;
let lastPanPush = 0;

function clampPan(v) { return Math.max(-1, Math.min(1, v)); }

videoWrap.addEventListener('mousedown', (e) => {
  if (currentZoom <= 1.01 || e.button !== 0) return;
  e.preventDefault();
  isPanning = true;
  panStartClientX = e.clientX;
  panStartClientY = e.clientY;
  panStartX = currentPanX;
  panStartY = currentPanY;
  videoWrap.classList.add('panning');
});

window.addEventListener('mousemove', (e) => {
  if (!isPanning) return;
  const rect = videoWrap.getBoundingClientRect();
  const dx = (e.clientX - panStartClientX) / Math.max(1, rect.width);
  const dy = (e.clientY - panStartClientY) / Math.max(1, rect.height);
  const sensitivity = 2.2;
  currentPanX = clampPan(panStartX - dx * sensitivity);
  currentPanY = clampPan(panStartY - dy * sensitivity);
  const now = Date.now();
  if (now - lastPanPush > 60) {
    lastPanPush = now;
    pushCamSettings({ pan_x: currentPanX, pan_y: currentPanY });
  }
});

window.addEventListener('mouseup', () => {
  if (!isPanning) return;
  isPanning = false;
  videoWrap.classList.remove('panning');
  pushCamSettings({ pan_x: currentPanX, pan_y: currentPanY });
});

videoWrap.addEventListener('dblclick', () => {
  if (currentZoom > 1.01) {
    currentPanX = 0;
    currentPanY = 0;
    pushCamSettings({ pan_x: 0, pan_y: 0 });
  }
});

// Touch pan & pinch-to-zoom for Live Camera Feed
let vwPinchDist = 0;
let vwPinchBaseZoom = 1.0;
videoWrap.addEventListener('touchstart', (e) => {
  if (e.touches.length === 2) {
    e.preventDefault();
    vwPinchDist = Math.hypot(
      e.touches[0].clientX - e.touches[1].clientX,
      e.touches[0].clientY - e.touches[1].clientY,
    );
    vwPinchBaseZoom = currentZoom;
    isPanning = false;
  } else if (e.touches.length === 1 && currentZoom > 1.01) {
    e.preventDefault();
    isPanning = true;
    panStartClientX = e.touches[0].clientX;
    panStartClientY = e.touches[0].clientY;
    panStartX = currentPanX;
    panStartY = currentPanY;
  }
}, { passive: false });

videoWrap.addEventListener('touchmove', (e) => {
  if (e.touches.length === 2 && vwPinchDist > 0) {
    e.preventDefault();
    const d = Math.hypot(
      e.touches[0].clientX - e.touches[1].clientX,
      e.touches[0].clientY - e.touches[1].clientY,
    );
    const nextZoom = Math.round(Math.max(1.0, Math.min(3.0, vwPinchBaseZoom * (d / vwPinchDist))) * 10) / 10;
    if (nextZoom !== currentZoom) {
      currentZoom = nextZoom;
      el('camZoom').value = currentZoom;
      el('valZoom').textContent = `${currentZoom.toFixed(1)}x`;
      videoWrap.classList.toggle('pannable', currentZoom > 1.01);
      const now = Date.now();
      if (now - lastWheelPush > 60) {
        lastWheelPush = now;
        pushCamSettings({ zoom: currentZoom });
      }
    }
  } else if (e.touches.length === 1 && isPanning) {
    e.preventDefault();
    const rect = videoWrap.getBoundingClientRect();
    const dx = (e.touches[0].clientX - panStartClientX) / Math.max(1, rect.width);
    const dy = (e.touches[0].clientY - panStartClientY) / Math.max(1, rect.height);
    currentPanX = clampPan(panStartX - dx * 2.2);
    currentPanY = clampPan(panStartY - dy * 2.2);
    const now = Date.now();
    if (now - lastPanPush > 60) {
      lastPanPush = now;
      pushCamSettings({ pan_x: currentPanX, pan_y: currentPanY });
    }
  }
}, { passive: false });

videoWrap.addEventListener('touchend', () => {
  if (isPanning) {
    isPanning = false;
    pushCamSettings({ pan_x: currentPanX, pan_y: currentPanY });
  }
  vwPinchDist = 0;
});

let lastWheelPush = 0;
videoWrap.addEventListener('wheel', (e) => {
  e.preventDefault();
  const step = e.deltaY < 0 ? 0.1 : -0.1;
  const nextZoom = Math.round(Math.max(1.0, Math.min(3.0, currentZoom + step)) * 10) / 10;
  if (nextZoom === currentZoom) return;
  currentZoom = nextZoom;
  el('camZoom').value = currentZoom;
  el('valZoom').textContent = `${currentZoom.toFixed(1)}x`;
  videoWrap.classList.toggle('pannable', currentZoom > 1.01);
  const now = Date.now();
  if (now - lastWheelPush > 45) {
    lastWheelPush = now;
    pushCamSettings({ zoom: currentZoom });
  }
}, { passive: false });

el('resetCamSettingsBtn').addEventListener('click', () => {
  pushCamSettings({
    flip_180: false,
    mirror: false,
    brightness: 0,
    contrast: 1.0,
    saturation: 1.0,
    zoom: 1.0,
    pan_x: 0.0,
    pan_y: 0.0,
    resolution: '1280x720',
    fps: 30,
  });
});

el('viewModeSelect').addEventListener('change', () => {
  el('streamImg').src = getStreamUrl(true);
});

el('analyzeAiBtn').addEventListener('click', () => runAnalyze(true));
el('analyzeCvBtn').addEventListener('click', () => runAnalyze(false));

el('openSettingsBtn').addEventListener('click', () => { el('settingsModal').hidden = false; });

// --- Snapshot Viewer Modal ---
let snapViewerList = [];
let snapViewerIdx = 0;

function renderSnapshotModal() {
  const c = snapViewerList[snapViewerIdx];
  if (!c) return;
  const url = `/api/snapshots/${c.snapshot_file}`;
  el('snapModalTitle').textContent = `Snapshot #${c.id} · ${new Date(c.timestamp).toLocaleString()}`;
  el('snapModalImg').src = url;
  el('snapDownloadLink').href = url;
  el('snapDownloadLink').download = c.snapshot_file;
  el('snapPrevBtn').disabled = snapViewerIdx >= snapViewerList.length - 1;
  el('snapNextBtn').disabled = snapViewerIdx <= 0;
  const aiLine = c.ai?.summary ? `<br/><strong>AI (${c.ai.status}):</strong> ${c.ai.summary}` : '';
  el('snapModalMeta').innerHTML =
    `<strong>Score:</strong> ${c.cv.health_score} &nbsp;|&nbsp; <strong>Canopy:</strong> ${c.cv.canopy_coverage_pct}% &nbsp;|&nbsp; ` +
    `<strong>Green:</strong> ${c.cv.green_ratio_pct}% · <strong>Yellow:</strong> ${c.cv.yellow_ratio_pct}% · <strong>Brown:</strong> ${c.cv.brown_ratio_pct}% &nbsp;|&nbsp; ` +
    `<strong>Light:</strong> ${c.cv.light_status} (${c.cv.brightness})${aiLine}`;
}

function openSnapshotModal(checkId) {
  snapViewerList = latestChecks.filter((c) => c.snapshot_file);
  const idx = snapViewerList.findIndex((c) => c.id === checkId);
  if (idx < 0) return;
  snapViewerIdx = idx;
  renderSnapshotModal();
  el('snapshotModal').hidden = false;
}

el('closeSnapModalBtn').addEventListener('click', () => { el('snapshotModal').hidden = true; });
el('snapPrevBtn').addEventListener('click', () => {
  if (snapViewerIdx < snapViewerList.length - 1) { snapViewerIdx++; renderSnapshotModal(); }
});
el('snapNextBtn').addEventListener('click', () => {
  if (snapViewerIdx > 0) { snapViewerIdx--; renderSnapshotModal(); }
});
el('snapDeleteBtn').addEventListener('click', async () => {
  const c = snapViewerList[snapViewerIdx];
  if (!c || !confirm(`Delete Snapshot #${c.id}? This also removes it from the time-lapse.`)) return;
  const res = await fetch(`/api/checks/${c.id}`, { method: 'DELETE' });
  const data = await res.json();
  if (data.ok) {
    await refreshHistory();
    snapViewerList = latestChecks.filter((item) => item.snapshot_file);
    if (!snapViewerList.length) {
      el('snapshotModal').hidden = true;
    } else {
      snapViewerIdx = Math.min(snapViewerIdx, snapViewerList.length - 1);
      renderSnapshotModal();
    }
  }
});

// --- Time-Lapse, Auto-Snap & Yesterday vs Today Comparison ---
el('quickAutoSnap').addEventListener('change', async (e) => {
  await fetch('/api/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ auto_interval_min: Number(e.target.value) }),
  });
  await refreshStatus();
});

function downloadTimelapse(fmt) {
  const align = el('timelapseAlignToggle') && el('timelapseAlignToggle').checked ? 'true' : 'false';
  window.location.href = `/api/timelapse?format=${fmt}&fps=8&align=${align}`;
}
el('timelapseGifBtn').addEventListener('click', () => downloadTimelapse('gif'));
el('timelapseMp4Btn').addEventListener('click', () => downloadTimelapse('mp4'));
el('archiveZipBtn').addEventListener('click', () => { window.location.href = '/api/archive'; });

let compareChecks = [];
let compareDays = {};
let compareDayKeys = [];

function getDayKey(ts) {
  const d = new Date(ts);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function formatDayLabel(dayKey) {
  const today = getDayKey(Date.now());
  const yest = getDayKey(Date.now() - 86400000);
  const [y, m, d] = dayKey.split('-');
  const shortDate = `${Number(m)}/${Number(d)}/${y}`;
  if (dayKey === today) return `Today (${Number(m)}/${Number(d)})`;
  if (dayKey === yest) return `Yesterday (${Number(m)}/${Number(d)})`;
  return shortDate;
}

function populateDaySnapshots(dayKey, selectEl) {
  const list = compareDays[dayKey] || [];
  selectEl.innerHTML = list.map((c) => {
    const t = new Date(c.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    return `<option value="${c.id}">${t} — Canopy ${c.cv.canopy_coverage_pct}% (Score ${c.cv.health_score})</option>`;
  }).join('');
}

function updateCompareImages() {
  const beforeIdx = el('compareBeforeSelect').value;
  const afterDay = el('compareAfterDay') ? el('compareAfterDay').value : 'live';
  const afterVal = afterDay === 'live' ? 'live' : el('compareAfterSelect').value;
  const alignOn = el('compareAlignToggle') ? el('compareAlignToggle').checked : true;
  const pool = compareChecks.length ? compareChecks : latestChecks;
  const beforeCheck = pool.find((c) => String(c.id) === beforeIdx);
  const afterCheck = afterVal === 'live' ? null : pool.find((c) => String(c.id) === afterVal);

  if (beforeCheck?.snapshot_file) {
    el('compareBeforeImg').src = `/api/compare-before.jpg?before_id=${encodeURIComponent(beforeIdx)}&after_id=${encodeURIComponent(afterVal)}&align=${alignOn}&t=${Date.now()}`;
  }
  el('compareAfterImg').src = afterVal === 'live'
    ? `/api/frame.jpg?unzoomed=1&t=${Date.now()}`
    : `/api/snapshots/${afterCheck.snapshot_file}`;

  const bCv = beforeCheck?.cv;
  const aCv = afterVal === 'live' ? latestLiveCv : afterCheck?.cv;
  if (bCv && aCv) {
    const dHealth = (aCv.health_score - bCv.health_score).toFixed(1);
    const dCov = (aCv.canopy_coverage_pct - bCv.canopy_coverage_pct).toFixed(2);
    el('compareDelta').textContent = `Before: Canopy ${bCv.canopy_coverage_pct}% (Score ${bCv.health_score})  →  After: Canopy ${aCv.canopy_coverage_pct}% (Score ${aCv.health_score})  |  Delta: ${dCov >= 0 ? '+' : ''}${dCov}% canopy, ${dHealth >= 0 ? '+' : ''}${dHealth} health`;
  } else {
    el('compareDelta').textContent = 'Select two snapshots to compare.';
  }
}

el('openCompareBtn').addEventListener('click', async () => {
  const res = await fetch('/api/history?limit=500');
  const data = await res.json();
  const allChecks = data.ok ? data.checks : latestChecks;
  const withSnaps = allChecks.filter((c) => c.snapshot_file);
  if (!withSnaps.length) {
    alert('Run at least one check first to save a snapshot for comparison.');
    return;
  }
  compareChecks = withSnaps;
  compareDays = {};
  compareDayKeys = [];
  for (const c of withSnaps) {
    const key = getDayKey(c.timestamp);
    if (!compareDays[key]) {
      compareDays[key] = [];
      compareDayKeys.push(key);
    }
    compareDays[key].push(c);
  }

  const dayOpts = compareDayKeys.map((k) => `<option value="${k}">${formatDayLabel(k)} (${compareDays[k].length})</option>`).join('');
  el('compareBeforeDay').innerHTML = dayOpts;
  el('compareBeforeDay').value = compareDayKeys[0];
  populateDaySnapshots(compareDayKeys[0], el('compareBeforeSelect'));
  el('compareBeforeSelect').value = String(compareDays[compareDayKeys[0]][0].id);

  el('compareAfterDay').innerHTML = `<option value="live">Live Camera</option>` + dayOpts;
  el('compareAfterDay').value = 'live';
  el('compareAfterSelect').innerHTML = '<option value="live">Current Feed</option>';
  el('compareAfterSelect').disabled = true;

  resetCompareTransform();
  updateCompareImages();
  el('compareModal').hidden = false;
});

// Synchronized scroll-wheel zoom & drag-to-pan in Compare stage
let compareZoom = 1.0;
let comparePanX = 0;
let comparePanY = 0;
let isComparePanning = false;
let cmpStartX = 0, cmpStartY = 0, cmpBaseX = 0, cmpBaseY = 0;

function applyCompareTransform() {
  const stage = el('compareStage');
  const afterImg = el('compareAfterImg');
  const beforeImg = el('compareBeforeImg');
  if (!stage || !afterImg || !beforeImg) return;
  const maxX = ((compareZoom - 1) * stage.clientWidth) / 2;
  const maxY = ((compareZoom - 1) * stage.clientHeight) / 2;
  comparePanX = Math.max(-maxX, Math.min(maxX, comparePanX));
  comparePanY = Math.max(-maxY, Math.min(maxY, comparePanY));
  const tf = `translate(${comparePanX}px, ${comparePanY}px) scale(${compareZoom})`;
  afterImg.style.transform = tf;
  beforeImg.style.transform = tf;
  stage.classList.toggle('pannable', compareZoom > 1.01);
}

function resetCompareTransform() {
  compareZoom = 1.0;
  comparePanX = 0;
  comparePanY = 0;
  applyCompareTransform();
}

el('compareStage').addEventListener('wheel', (e) => {
  e.preventDefault();
  const step = e.deltaY < 0 ? 0.15 : -0.15;
  compareZoom = Math.round(Math.max(1.0, Math.min(4.0, compareZoom + step)) * 100) / 100;
  if (compareZoom <= 1.01) {
    comparePanX = 0;
    comparePanY = 0;
  }
  applyCompareTransform();
}, { passive: false });

el('compareStage').addEventListener('mousedown', (e) => {
  if (compareZoom <= 1.01 || e.button !== 0) return;
  e.preventDefault();
  isComparePanning = true;
  cmpStartX = e.clientX;
  cmpStartY = e.clientY;
  cmpBaseX = comparePanX;
  cmpBaseY = comparePanY;
  el('compareStage').classList.add('panning');
});

window.addEventListener('mousemove', (e) => {
  if (!isComparePanning) return;
  comparePanX = cmpBaseX + (e.clientX - cmpStartX);
  comparePanY = cmpBaseY + (e.clientY - cmpStartY);
  applyCompareTransform();
});

window.addEventListener('mouseup', () => {
  if (!isComparePanning) return;
  isComparePanning = false;
  el('compareStage').classList.remove('panning');
});

el('compareStage').addEventListener('dblclick', resetCompareTransform);

// Touch pan & pinch-to-zoom for Compare stage
let cmpPinchDist = 0;
let cmpPinchBaseZoom = 1.0;
el('compareStage').addEventListener('touchstart', (e) => {
  if (e.touches.length === 2) {
    e.preventDefault();
    cmpPinchDist = Math.hypot(
      e.touches[0].clientX - e.touches[1].clientX,
      e.touches[0].clientY - e.touches[1].clientY,
    );
    cmpPinchBaseZoom = compareZoom;
    isComparePanning = false;
  } else if (e.touches.length === 1 && compareZoom > 1.01) {
    e.preventDefault();
    isComparePanning = true;
    cmpStartX = e.touches[0].clientX;
    cmpStartY = e.touches[0].clientY;
    cmpBaseX = comparePanX;
    cmpBaseY = comparePanY;
  }
}, { passive: false });

el('compareStage').addEventListener('touchmove', (e) => {
  if (e.touches.length === 2 && cmpPinchDist > 0) {
    e.preventDefault();
    const d = Math.hypot(
      e.touches[0].clientX - e.touches[1].clientX,
      e.touches[0].clientY - e.touches[1].clientY,
    );
    compareZoom = Math.round(Math.max(1.0, Math.min(4.0, cmpPinchBaseZoom * (d / cmpPinchDist))) * 100) / 100;
    if (compareZoom <= 1.01) { comparePanX = 0; comparePanY = 0; }
    applyCompareTransform();
  } else if (e.touches.length === 1 && isComparePanning) {
    e.preventDefault();
    comparePanX = cmpBaseX + (e.touches[0].clientX - cmpStartX);
    comparePanY = cmpBaseY + (e.touches[0].clientY - cmpStartY);
    applyCompareTransform();
  }
}, { passive: false });

el('compareStage').addEventListener('touchend', () => {
  isComparePanning = false;
  cmpPinchDist = 0;
});

el('closeCompareBtn').addEventListener('click', () => { el('compareModal').hidden = true; });
el('compareBeforeDay').addEventListener('change', (e) => {
  populateDaySnapshots(e.target.value, el('compareBeforeSelect'));
  updateCompareImages();
});
el('compareAfterDay').addEventListener('change', (e) => {
  if (e.target.value === 'live') {
    el('compareAfterSelect').innerHTML = '<option value="live">Current Feed</option>';
    el('compareAfterSelect').disabled = true;
  } else {
    el('compareAfterSelect').disabled = false;
    populateDaySnapshots(e.target.value, el('compareAfterSelect'));
  }
  updateCompareImages();
});
el('compareBeforeSelect').addEventListener('change', updateCompareImages);
el('compareAfterSelect').addEventListener('change', updateCompareImages);
if (el('compareAlignToggle')) el('compareAlignToggle').addEventListener('change', updateCompareImages);

// Allow scrolling mouse wheel directly over any dropdown to step through options
document.querySelectorAll('select').forEach((sel) => {
  sel.addEventListener('wheel', (e) => {
    e.preventDefault();
    const dir = e.deltaY > 0 ? 1 : -1;
    const next = Math.max(0, Math.min(sel.options.length - 1, sel.selectedIndex + dir));
    if (next !== sel.selectedIndex) {
      sel.selectedIndex = next;
      sel.dispatchEvent(new Event('change'));
    }
  }, { passive: false });
});

// --- Lightweight Interactive Cannabis-Leaf Bio-Field ---
(() => {
  const canvas = el('bgParticles');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const COUNT = 75;
  const SPORE_COUNT = 38;
  const LINK_DIST = 120;
  const MOUSE_DIST = 190;
  const BLAST_RADIUS = 240;
  let w = 0, h = 0, t = 0;
  const mouse = { x: -9999, y: -9999, active: false };
  const shockwaves = [];
  const sparks = [];

  function resize() {
    w = canvas.width = window.innerWidth;
    h = canvas.height = window.innerHeight;
  }
  resize();
  window.addEventListener('resize', resize);
  window.addEventListener('mousemove', (e) => {
    mouse.x = e.clientX;
    mouse.y = e.clientY;
    mouse.active = true;
  });
  window.addEventListener('mouseleave', () => { mouse.active = false; });
  window.addEventListener('click', (e) => {
    const cx = e.clientX;
    const cy = e.clientY;
    shockwaves.push({ x: cx, y: cy, r: 8, maxR: BLAST_RADIUS * 0.85, alpha: 0.78 });
    for (let i = 0; i < 18; i++) {
      const ang = Math.random() * Math.PI * 2;
      const spd = 2.2 + Math.random() * 6.0;
      sparks.push({
        x: cx, y: cy,
        vx: Math.cos(ang) * spd, vy: Math.sin(ang) * spd - 0.8,
        life: 1.0,
        r: 1.2 + Math.random() * 1.8,
        hue: Math.random() > 0.45 ? '56, 189, 248' : (Math.random() > 0.4 ? '16, 185, 129' : '192, 132, 252'),
      });
    }
    for (const p of pts) {
      const dx = p.x - cx;
      const dy = p.y - cy;
      const dist = Math.hypot(dx, dy);
      if (dist < BLAST_RADIUS && dist > 0.5) {
        const power = (1 - dist / BLAST_RADIUS) * 14;
        p.vx += (dx / dist) * power;
        p.vy += (dy / dist) * power;
        p.spin += (Math.random() - 0.5) * 0.25;
        p.glow = 1.0;
      }
    }
  });

  const pts = Array.from({ length: COUNT }, () => ({
    x: Math.random() * w,
    y: Math.random() * h,
    vx: (Math.random() - 0.5) * 0.45,
    vy: (Math.random() - 0.5) * 0.45,
    size: 5 + Math.pow(Math.random(), 1.6) * 21,
    angle: Math.random() * Math.PI * 2,
    spin: (Math.random() - 0.5) * 0.008,
    glow: 0,
    hue: Math.random() > 0.45 ? '56, 189, 248' : (Math.random() > 0.4 ? '16, 185, 129' : '167, 139, 250'),
  }));

  // Rising bioluminescent trichome/pollen motes
  const spores = Array.from({ length: SPORE_COUNT }, () => ({
    x: Math.random() * w,
    y: Math.random() * h,
    vy: -(0.25 + Math.random() * 0.55),
    phase: Math.random() * Math.PI * 2,
    r: 0.9 + Math.random() * 1.6,
    alpha: 0.25 + Math.random() * 0.45,
  }));

  function drawCannabisLeaf(x, y, size, angle, rgb, extraGlow) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    const fillAlpha = Math.min(0.95, 0.52 + extraGlow * 0.38);
    const strokeAlpha = Math.min(1.0, 0.75 + extraGlow * 0.25);
    ctx.fillStyle = `rgba(${rgb}, ${fillAlpha})`;
    ctx.strokeStyle = extraGlow > 0.25 ? `rgba(224, 242, 254, ${strokeAlpha})` : `rgba(${rgb}, ${strokeAlpha})`;
    ctx.lineWidth = 0.7 + extraGlow * 0.5;

    const leaflets = [
      { ang: 0, len: 1.0, wid: 0.19 },
      { ang: -0.48, len: 0.86, wid: 0.16 },
      { ang: 0.48, len: 0.86, wid: 0.16 },
      { ang: -0.96, len: 0.64, wid: 0.13 },
      { ang: 0.96, len: 0.64, wid: 0.13 },
      { ang: -1.45, len: 0.38, wid: 0.10 },
      { ang: 1.45, len: 0.38, wid: 0.10 },
    ];
    for (const lf of leaflets) {
      ctx.save();
      ctx.rotate(lf.ang);
      const L = size * lf.len;
      const W = size * lf.wid;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(W, -L * 0.45, 0, -L);
      ctx.quadraticCurveTo(-W, -L * 0.45, 0, 0);
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    }
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(0, size * 0.35);
    ctx.stroke();
    ctx.restore();
  }

  function tick() {
    if (!document.hidden) {
      t += 0.014;
      ctx.clearRect(0, 0, w, h);

      // 1. Cursor bioluminescent halo (gently illuminates nearby leaves)
      if (mouse.active) {
        const halo = ctx.createRadialGradient(mouse.x, mouse.y, 4, mouse.x, mouse.y, MOUSE_DIST);
        halo.addColorStop(0, 'rgba(56, 189, 248, 0.14)');
        halo.addColorStop(0.5, 'rgba(16, 185, 129, 0.06)');
        halo.addColorStop(1, 'rgba(56, 189, 248, 0)');
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(mouse.x, mouse.y, MOUSE_DIST, 0, Math.PI * 2);
        ctx.fill();
      }

      // 3. Rising trichome/pollen motes
      for (const sp of spores) {
        sp.y += sp.vy;
        sp.x += Math.sin(t * 1.5 + sp.phase) * 0.28;
        if (sp.y < -10) { sp.y = h + 10; sp.x = Math.random() * w; }
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, sp.r, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(167, 243, 208, ${sp.alpha * (0.65 + 0.35 * Math.sin(t * 2 + sp.phase))})`;
        ctx.fill();
      }

      // 4. Cannabis-leaf particles (unchanged look + cursor illumination)
      for (let i = 0; i < COUNT; i++) {
        const p = pts[i];
        let cursorBoost = 0;
        if (mouse.active) {
          const dx = mouse.x - p.x;
          const dy = mouse.y - p.y;
          const d2 = dx * dx + dy * dy;
          if (d2 < MOUSE_DIST * MOUSE_DIST) {
            const dist = Math.sqrt(d2);
            cursorBoost = 1 - dist / MOUSE_DIST;
            if (dist > 5) {
              const f = cursorBoost * 0.028;
              p.vx += dx * f * 0.06;
              p.vy += dy * f * 0.06;
            }
          }
        }
        p.glow = Math.max(p.glow * 0.94, cursorBoost);
        p.vx *= 0.985;
        p.vy *= 0.985;
        p.spin *= 0.985;
        p.x += p.vx;
        p.y += p.vy;
        p.angle += p.spin;
        if (p.x < -15) p.x = w + 15; else if (p.x > w + 15) p.x = -15;
        if (p.y < -15) p.y = h + 15; else if (p.y > h + 15) p.y = -15;

        drawCannabisLeaf(p.x, p.y, p.size, p.angle, p.hue, p.glow);

        for (let j = i + 1; j < COUNT; j++) {
          const q = pts[j];
          const dist = Math.hypot(p.x - q.x, p.y - q.y);
          if (dist < LINK_DIST) {
            ctx.beginPath();
            ctx.moveTo(p.x, p.y);
            ctx.lineTo(q.x, q.y);
            ctx.strokeStyle = `rgba(56, 189, 248, ${(1 - dist / LINK_DIST) * 0.16})`;
            ctx.lineWidth = 0.8;
            ctx.stroke();
          }
        }
        if (mouse.active) {
          const md = Math.hypot(mouse.x - p.x, mouse.y - p.y);
          if (md < MOUSE_DIST) {
            ctx.beginPath();
            ctx.moveTo(p.x, p.y);
            ctx.lineTo(mouse.x, mouse.y);
            ctx.strokeStyle = `rgba(125, 211, 252, ${(1 - md / MOUSE_DIST) * 0.30})`;
            ctx.lineWidth = 1;
            ctx.stroke();
          }
        }
      }

      // 5. Click shockwaves & glowing sparks
      for (let i = shockwaves.length - 1; i >= 0; i--) {
        const s = shockwaves[i];
        s.r += 9;
        s.alpha *= 0.91;
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(56, 189, 248, ${s.alpha})`;
        ctx.lineWidth = 1.6;
        ctx.stroke();
        if (s.alpha < 0.03 || s.r > s.maxR) shockwaves.splice(i, 1);
      }
      for (let i = sparks.length - 1; i >= 0; i--) {
        const sp = sparks[i];
        sp.x += sp.vx;
        sp.y += sp.vy;
        sp.vx *= 0.94;
        sp.vy *= 0.94;
        sp.life -= 0.035;
        if (sp.life <= 0) { sparks.splice(i, 1); continue; }
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, sp.r, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${sp.hue}, ${sp.life})`;
        ctx.fill();
      }
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
})();
el('compareSlider').addEventListener('input', (e) => {
  const v = Number(e.target.value);
  el('compareBeforeWrap').style.clipPath = `inset(0 ${100 - v}% 0 0)`;
  el('compareDivider').style.left = `${v}%`;
});
el('closeSettingsBtn').addEventListener('click', () => { el('settingsModal').hidden = true; });
el('saveSettingsBtn').addEventListener('click', async () => {
  await fetch('/api/settings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      plant_name: el('setPlantName').value || undefined,
      grow_notes: el('setGrowNotes').value,
      gemini_api_key: el('setApiKey').value || undefined,
      auto_interval_min: Number(el('setInterval').value || 0),
    }),
  });
  el('settingsModal').hidden = true;
  await refreshStatus();
});

refreshStatus();
refreshHistory();
setInterval(refreshStatus, 2500);

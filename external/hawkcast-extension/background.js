const DEFAULTS = {
  enabled: true,
  trackingEnabled: false,
  serverUrl: '',
  batchMs: 500,
  maxBatch: 50,
  selectedEventId: 3607,
  selectedHeatId: null,
  knownEvents: {},
  knownHeats: {},
  tenantId: null,
  lastCaptureAt: null,
  lastGpsAt: null,
  lastRankingAt: null,
  lastServerOkAt: null,
  lastServerError: null,
  capturedGpsCount: 0,
  capturedRankingCount: 0
};

let queue = [];
let flushTimer = null;

async function getSettings() {
  return { ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) };
}

async function setBadge(text, color) {
  try {
    await chrome.action.setBadgeText({ text });
    if (color) await chrome.action.setBadgeBackgroundColor({ color });
  } catch {}
}

function deriveApiBase(serverUrl) {
  if (!serverUrl) return '';
  return serverUrl.replace(/\/ingest\/?(?:\?.*)?$/i, '');
}

function sanitizePageUrl(url) {
  try {
    const u = new URL(url);
    u.searchParams.delete('token');
    u.searchParams.delete('fbclid');
    return u.toString();
  } catch {
    return url || null;
  }
}

async function apiGet(path) {
  const settings = await getSettings();
  const base = deriveApiBase(settings.serverUrl);
  if (!base) throw new Error('Bridge server URL is not configured');
  // Bridge is tokenless by design (2026-08-14) - trusted-network-only
  // (Tailscale/LAN, never public Internet), see README.md "Hawkcast Bridge".
  const res = await fetch(`${base}${path}`, { method: 'GET' });
  if (!res.ok) throw new Error(`HTTP ${res.status}: ${(await res.text()).slice(0, 220)}`);
  return res.json();
}

async function flush() {
  flushTimer = null;
  if (!queue.length) return;

  const settings = await getSettings();
  if (!settings.enabled) {
    queue = [];
    await setBadge('OFF', '#64748b');
    return;
  }
  if (!settings.serverUrl) {
    if (queue.length > 500) queue = queue.slice(-500);
    await setBadge('!', '#d97706');
    return;
  }

  const batch = queue.splice(0, Math.max(1, Number(settings.maxBatch) || 50));
  try {
    const res = await fetch(settings.serverUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bridge_version: 1, items: batch })
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${(await res.text()).slice(0, 300)}`);
    await chrome.storage.local.set({ lastServerOkAt: new Date().toISOString(), lastServerError: null });
    await setBadge(settings.trackingEnabled ? '●' : 'IDLE', settings.trackingEnabled ? '#16a34a' : '#475569');
  } catch (err) {
    console.error('[Hawkcast Bridge] ingest failed', err);
    queue = batch.concat(queue).slice(-1000);
    await chrome.storage.local.set({ lastServerError: String(err) });
    await setBadge('ERR', '#dc2626');
  }

  if (queue.length) scheduleFlush(500);
}

function scheduleFlush(delay = 500) {
  if (flushTimer) return;
  flushTimer = setTimeout(flush, delay);
}

async function rememberPayload(payload) {
  const patch = { lastCaptureAt: new Date().toISOString() };
  const settings = await getSettings();

  if (payload.event_id) {
    const knownEvents = { ...(settings.knownEvents || {}) };
    const id = String(payload.event_id);
    knownEvents[id] = {
      ...(knownEvents[id] || {}),
      id: Number(payload.event_id),
      title: payload.data?.title || knownEvents[id]?.title || `Event ${payload.event_id}`,
      lastSeenAt: payload.captured_at || new Date().toISOString()
    };
    patch.knownEvents = knownEvents;
  }

  if (payload.tenant_id) patch.tenantId = Number(payload.tenant_id);

  if (payload.heat_id) {
    const knownHeats = { ...(settings.knownHeats || {}) };
    const key = String(payload.heat_id);
    knownHeats[key] = {
      ...(knownHeats[key] || {}),
      id: Number(payload.heat_id),
      eventId: payload.event_id || knownHeats[key]?.eventId || null,
      tenantId: payload.tenant_id || knownHeats[key]?.tenantId || null,
      lastSeenAt: payload.captured_at || new Date().toISOString()
    };
    if (payload.type === 'ranking') {
      knownHeats[key].athletes = Array.isArray(payload.data?.ranklist) ? payload.data.ranklist.length : null;
      knownHeats[key].lastRankingAt = payload.captured_at || new Date().toISOString();
    }
    patch.knownHeats = knownHeats;
  }

  if (payload.type === 'gps') {
    patch.lastGpsAt = payload.captured_at || new Date().toISOString();
    patch.capturedGpsCount = Number(settings.capturedGpsCount || 0) + 1;
  }
  if (payload.type === 'ranking') {
    patch.lastRankingAt = payload.captured_at || new Date().toISOString();
    patch.capturedRankingCount = Number(settings.capturedRankingCount || 0) + 1;
  }
  await chrome.storage.local.set(patch);
}

async function discoverEvent(eventId) {
  const id = Number(eventId);
  if (!id) throw new Error('Invalid event ID');
  const url = `https://hawkcast.n-sportstracking-lab.com/public_events/${id}?redirect_flg=1&no_result=1&play_speed=5&view=individual&release_no=1&ranking=1&counttime=1&line_length=60&_bridge_ts=${Date.now()}`;
  const res = await fetch(url, { cache: 'no-store', credentials: 'include' });
  if (!res.ok) throw new Error(`Event fetch failed: HTTP ${res.status}`);
  const html = await res.text();
  const heatIds = new Set();
  const patterns = [
    /\/heats\/(\d+)/g,
    /\/api\/rankinglists\/(\d+)/g,
    /[?&]heat_id=(\d+)/g,
    /["']heat_id["']\s*[:=]\s*["']?(\d+)/g
  ];
  for (const re of patterns) {
    let m;
    while ((m = re.exec(html)) !== null) heatIds.add(Number(m[1]));
  }

  let title = `Event ${id}`;
  const h1 = html.match(/<h1[^>]*>([\s\S]*?)<\/h1>/i);
  const t = html.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
  const rawTitle = (h1?.[1] || t?.[1] || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
  if (rawTitle) title = rawTitle;

  const settings = await getSettings();
  const knownEvents = { ...(settings.knownEvents || {}) };
  knownEvents[String(id)] = { id, title, lastSeenAt: new Date().toISOString() };
  const knownHeats = { ...(settings.knownHeats || {}) };
  for (const heat of heatIds) {
    knownHeats[String(heat)] = { ...(knownHeats[String(heat)] || {}), id: heat, eventId: id, discoveredAt: new Date().toISOString() };
  }
  await chrome.storage.local.set({ knownEvents, knownHeats, selectedEventId: id });
  return { event_id: id, title, heat_ids: [...heatIds].sort((a, b) => b - a), url };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.action === 'ingest' && message.payload) {
    const payload = { ...message.payload, page_url: sanitizePageUrl(message.payload.page_url) };
    rememberPayload(payload).catch(() => {});
    getSettings().then((settings) => {
      const isTelemetry = payload.type === 'gps' || payload.type === 'ranking';
      const selectedHeat = settings.selectedHeatId == null ? null : Number(settings.selectedHeatId);
      const selectedEvent = settings.selectedEventId == null ? null : Number(settings.selectedEventId);
      const matchesSelection = (!selectedHeat || Number(payload.heat_id) === selectedHeat) && (!selectedEvent || Number(payload.event_id) === selectedEvent);
      const shouldQueue = !isTelemetry || (settings.trackingEnabled && matchesSelection);
      if (!shouldQueue) return;
      queue.push(payload);
      if (queue.length >= Math.max(1, Number(settings.maxBatch) || 50)) flush();
      else scheduleFlush(Math.max(100, Number(settings.batchMs) || 500));
    });
    return;
  }

  if (message?.action === 'getDashboard') {
    Promise.all([
      getSettings(),
      apiGet('/status').catch((e) => ({ error: String(e) })),
      apiGet('/latest').catch((e) => ({ error: String(e) }))
    ]).then(([settings, status, latest]) => sendResponse({ ok: true, settings, status, latest }));
    return true;
  }

  if (message?.action === 'discoverEvent') {
    discoverEvent(message.eventId)
      .then((data) => sendResponse({ ok: true, data }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }

  if (message?.action === 'setTracking') {
    chrome.storage.local.set({
      trackingEnabled: Boolean(message.enabled),
      selectedEventId: message.eventId == null ? null : Number(message.eventId),
      selectedHeatId: message.heatId == null ? null : Number(message.heatId)
    }).then(async () => {
      const s = await getSettings();
      await setBadge(s.trackingEnabled ? '●' : 'IDLE', s.trackingEnabled ? '#16a34a' : '#475569');
      sendResponse({ ok: true });
    });
    return true;
  }

  if (message?.action === 'openEvent') {
    const id = Number(message.eventId);
    chrome.tabs.create({ url: `https://hawkcast.n-sportstracking-lab.com/public_events/${id}?redirect_flg=1&no_result=1&play_speed=5&view=individual&release_no=1&ranking=1&counttime=1&line_length=60` });
    sendResponse({ ok: true });
    return true;
  }

  if (message?.action === 'openRace') {
    getSettings().then((settings) => {
      const heatId = Number(message.heatId || settings.selectedHeatId);
      const tenantId = Number(message.tenantId || settings.tenantId || settings.knownHeats?.[String(heatId)]?.tenantId);
      if (!heatId || !tenantId) {
        sendResponse({ ok: false, error: 'ยังไม่พบ tenant_id — เปิด Event แล้วกด race จาก Hawkcast หนึ่งครั้งก่อน' });
        return;
      }
      const url = `https://hawkcast3d.n-sportstracking-lab.com/?mode=live&heat_id=${heatId}&tenant_id=${tenantId}&env=production&no_result=1&play_speed=5&view=individual&release_no=1&ranking=1&counttime=1&line_length=60`;
      chrome.tabs.create({ url });
      sendResponse({ ok: true, url });
    });
    return true;
  }
});

chrome.runtime.onInstalled.addListener(async () => {
  const existing = await chrome.storage.local.get(DEFAULTS);
  await chrome.storage.local.set({ ...DEFAULTS, ...existing });
  await setBadge('!', '#d97706');
  chrome.runtime.openOptionsPage();
});

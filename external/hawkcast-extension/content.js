(() => {
  'use strict';
  const MARKER = '__HAWKCAST_YRAT_BRIDGE__';
  const DEFAULT_EVENT_ID = 3607;
  const EVENT_POLL_MS = 30000;

  let config = { selectedEventId: DEFAULT_EVENT_ID, selectedHeatId: null, trackingEnabled: false };
  let eventId = extractEventId(location.href) || DEFAULT_EVENT_ID;
  let tenantId = null;
  let activeHeatId = extractHeatFromUrl(location.href);
  let lastEventFingerprint = '';
  const discoveredHeatIds = new Set();
  let extensionContextAlive = true;
  let eventPollTimer = null;
  let observer = null;

  function invalidateExtensionContext(error) {
    if (!extensionContextAlive) return;
    extensionContextAlive = false;
    try { observer?.disconnect?.(); } catch {}
    if (eventPollTimer) {
      try { clearInterval(eventPollTimer); } catch {}
      eventPollTimer = null;
    }
    // This is expected when the unpacked extension is reloaded/updated while the tab stays open.
    // Stop forwarding silently; a page reload will attach the new extension context.
    if (error && !String(error).includes('Extension context invalidated')) {
      console.debug('[Hawkcast Bridge] content context stopped:', error);
    }
  }

  function hasExtensionContext() {
    try {
      return extensionContextAlive && Boolean(chrome?.runtime?.id);
    } catch {
      invalidateExtensionContext();
      return false;
    }
  }

  try {
    chrome.storage.local.get(['selectedEventId', 'selectedHeatId', 'trackingEnabled']).then((v) => {
      config = { ...config, ...v };
      if (!extractEventId(location.href) && config.selectedEventId) eventId = Number(config.selectedEventId);
    }).catch((error) => {
      if (String(error).includes('Extension context invalidated')) invalidateExtensionContext(error);
    });
  } catch (error) {
    if (String(error).includes('Extension context invalidated')) invalidateExtensionContext(error);
  }
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local') return;
    for (const key of ['selectedEventId', 'selectedHeatId', 'trackingEnabled']) {
      if (changes[key]) config[key] = changes[key].newValue;
    }
  });

  function extractEventId(url) {
    const m = String(url).match(/\/public_events\/(\d+)/);
    return m ? Number(m[1]) : null;
  }

  function extractTenantFromWs(url) {
    const m = String(url).match(/\/api\/ws\/hawkcast\/v\d+\/(\d+)/);
    return m ? Number(m[1]) : null;
  }

  function extractHeatFromUrl(url) {
    const patterns = [/\/api\/rankinglists\/(\d+)/, /\/heats\/(\d+)/, /[?&]heat_id=(\d+)/];
    for (const p of patterns) {
      const m = String(url).match(p);
      if (m) return Number(m[1]);
    }
    return null;
  }

  function cleanPageUrl(raw) {
    try {
      const u = new URL(raw);
      u.searchParams.delete('token');
      u.searchParams.delete('fbclid');
      return u.toString();
    } catch { return raw; }
  }

  function envelope(type, data, extra = {}) {
    return {
      bridge_version: 1,
      source: 'hawkcast',
      type,
      event_id: eventId,
      tenant_id: tenantId,
      heat_id: activeHeatId,
      page_url: cleanPageUrl(location.href),
      captured_at: new Date().toISOString(),
      data,
      ...extra
    };
  }

  function send(type, data, extra = {}) {
    if (!hasExtensionContext()) return;
    try {
      const result = chrome.runtime.sendMessage({ action: 'ingest', payload: envelope(type, data, extra) });
      if (result && typeof result.catch === 'function') {
        result.catch((error) => {
          if (String(error).includes('Extension context invalidated')) invalidateExtensionContext(error);
        });
      }
    } catch (error) {
      if (String(error).includes('Extension context invalidated')) invalidateExtensionContext(error);
      else console.debug('[Hawkcast Bridge] send failed:', error);
    }
  }

  const script = document.createElement('script');
  script.src = chrome.runtime.getURL('injected.js');
  script.async = false;
  (document.documentElement || document.head).appendChild(script);
  script.remove();

  window.addEventListener('message', (event) => {
    if (event.source !== window) return;
    const msg = event.data;
    if (!msg || msg.marker !== MARKER) return;
    const payload = msg.payload || {};

    if (msg.kind === 'ws_opening' || msg.kind === 'ws_open') {
      tenantId = extractTenantFromWs(payload.url) || tenantId;
      send('connection', { state: msg.kind, url: payload.url });
      return;
    }

    if (msg.kind === 'ws_message') {
      const data = payload.data;
      if (data && typeof data === 'object' && data.type === 'gps' && data.id) {
        send('gps', {
          device_id: String(data.id),
          lat: Number(data.lat),
          lon: Number(data.long),
          gps_time: data.time ?? null,
          speed: data.spd == null ? null : Number(data.spd),
          speed_5s: data.spd_5s == null ? null : Number(data.spd_5s),
          speed_10s: data.spd_10s == null ? null : Number(data.spd_10s),
          heading: data.dir == null ? null : Number(data.dir),
          emergency_reason: data.emergency_reason || '',
          is_in: Boolean(data.is_in)
        });
      }
      return;
    }

    if (msg.kind === 'http_response') {
      const heat = extractHeatFromUrl(payload.url);
      if (heat) {
        activeHeatId = heat;
        if (!discoveredHeatIds.has(heat)) {
          discoveredHeatIds.add(heat);
          send('heat_discovered', { heat_id: heat, via: payload.transport, url: payload.url }, { heat_id: heat });
        }
      }

      if (/\/api\/rankinglists\/\d+/.test(payload.url) && payload.body && typeof payload.body === 'object') {
        const body = payload.body;
        const bodyHeat = Number(body.heat_id || heat || activeHeatId);
        if (bodyHeat) activeHeatId = bodyHeat;
        send('ranking', {
          total_distance: body.total_distance ?? null,
          ranklist: Array.isArray(body.ranklist) ? body.ranklist : []
        }, { heat_id: bodyHeat || null });
      }
    }
  });

  function discoverHeatIds(text) {
    const found = new Set();
    const patterns = [/\/heats\/(\d+)/g, /\/api\/rankinglists\/(\d+)/g, /["']heat_id["']\s*[:=]\s*["']?(\d+)/g, /[?&]heat_id=(\d+)/g];
    for (const re of patterns) {
      let m;
      while ((m = re.exec(text)) !== null) found.add(Number(m[1]));
    }
    return found;
  }

  function snapshotDom() {
    const text = document.documentElement?.outerHTML || '';
    const found = discoverHeatIds(text);
    for (const id of found) {
      if (!discoveredHeatIds.has(id)) {
        discoveredHeatIds.add(id);
        send('heat_discovered', { heat_id: id, via: 'dom' }, { heat_id: id });
      }
    }

    const title = document.querySelector('h1')?.textContent?.trim() || document.title || null;
    const fingerprint = `${title}|${[...found].sort((a,b)=>a-b).join(',')}|${text.length}`;
    if (fingerprint !== lastEventFingerprint) {
      lastEventFingerprint = fingerprint;
      send('event_snapshot', { title, discovered_heat_ids: [...found].sort((a,b)=>a-b) });
    }
  }

  async function pollEventPage() {
    const id = extractEventId(location.href) || Number(config.selectedEventId) || eventId;
    if (!id) return;
    eventId = id;
    const url = `https://hawkcast.n-sportstracking-lab.com/public_events/${id}?redirect_flg=1&no_result=1&play_speed=5&view=individual&release_no=1&ranking=1&counttime=1&line_length=60&_bridge_ts=${Date.now()}`;
    try {
      const res = await fetch(url, { credentials: 'include', cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const html = await res.text();
      const found = discoverHeatIds(html);
      const newIds = [];
      for (const heat of found) {
        if (!discoveredHeatIds.has(heat)) {
          discoveredHeatIds.add(heat);
          newIds.push(heat);
          send('heat_discovered', { heat_id: heat, via: 'event_poll' }, { heat_id: heat });
        }
      }
      send('event_poll', { ok: true, discovered_heat_ids: [...found].sort((a,b)=>a-b), new_heat_ids: newIds.sort((a,b)=>a-b) });
    } catch (error) {
      send('event_poll', { ok: false, error: String(error) });
    }
  }

  observer = new MutationObserver(() => snapshotDom());
  const start = () => {
    snapshotDom();
    if (document.documentElement) observer.observe(document.documentElement, { childList: true, subtree: true, attributes: true });
    pollEventPage();
    eventPollTimer = setInterval(() => {
      if (!hasExtensionContext()) return;
      pollEventPage();
    }, EVENT_POLL_MS);
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
  else start();
})();

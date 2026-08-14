(() => {
  'use strict';
  if (window.__HAWKCAST_YRAT_BRIDGE_INSTALLED__) return;
  window.__HAWKCAST_YRAT_BRIDGE_INSTALLED__ = true;

  const MARKER = '__HAWKCAST_YRAT_BRIDGE__';
  const emit = (kind, payload) => {
    window.postMessage({ marker: MARKER, kind, payload, pageUrl: location.href, capturedAt: new Date().toISOString() }, '*');
  };

  const parseMaybeJson = (value) => {
    if (typeof value !== 'string') return value;
    try { return JSON.parse(value); } catch { return value; }
  };

  // WebSocket: Hawkcast live GPS is emitted here by the public spectator page.
  const NativeWebSocket = window.WebSocket;
  function BridgeWebSocket(url, protocols) {
    const ws = protocols === undefined ? new NativeWebSocket(url) : new NativeWebSocket(url, protocols);
    emit('ws_opening', { url: String(url) });

    ws.addEventListener('open', () => emit('ws_open', { url: String(url) }));
    ws.addEventListener('close', (ev) => emit('ws_close', { url: String(url), code: ev.code, reason: ev.reason }));
    ws.addEventListener('message', async (ev) => {
      let data = ev.data;
      if (data instanceof Blob) {
        try { data = await data.text(); } catch { return; }
      } else if (data instanceof ArrayBuffer) {
        try { data = new TextDecoder().decode(data); } catch { return; }
      }
      const parsed = parseMaybeJson(data);
      emit('ws_message', { url: String(url), data: parsed });
    });
    return ws;
  }
  BridgeWebSocket.prototype = NativeWebSocket.prototype;
  Object.setPrototypeOf(BridgeWebSocket, NativeWebSocket);
  for (const key of ['CONNECTING', 'OPEN', 'CLOSING', 'CLOSED']) {
    try { BridgeWebSocket[key] = NativeWebSocket[key]; } catch {}
  }
  window.WebSocket = BridgeWebSocket;

  // fetch: useful for event metadata and any future API changes.
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const requestUrl = typeof args[0] === 'string' ? args[0] : args[0]?.url;
    const response = await nativeFetch(...args);
    try {
      const url = response.url || requestUrl || '';
      if (/hawkcast|rankinglists|heat|race|event/i.test(url)) {
        const clone = response.clone();
        const text = await clone.text();
        emit('http_response', { transport: 'fetch', url, status: response.status, body: parseMaybeJson(text) });
      }
    } catch {}
    return response;
  };

  // XHR: Hawkcast rankinglists/{heat_id} currently arrives here.
  const nativeOpen = XMLHttpRequest.prototype.open;
  const nativeSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(method, url, ...rest) {
    this.__hyratMethod = method;
    this.__hyratUrl = String(url);
    return nativeOpen.call(this, method, url, ...rest);
  };
  XMLHttpRequest.prototype.send = function(body) {
    this.addEventListener('load', function() {
      try {
        const url = this.responseURL || this.__hyratUrl || '';
        if (/hawkcast|rankinglists|heat|race|event/i.test(url)) {
          const text = typeof this.responseText === 'string' ? this.responseText : '';
          emit('http_response', {
            transport: 'xhr',
            method: this.__hyratMethod,
            url,
            status: this.status,
            body: parseMaybeJson(text)
          });
        }
      } catch {}
    });
    return nativeSend.call(this, body);
  };

  emit('bridge_ready', { href: location.href });
})();

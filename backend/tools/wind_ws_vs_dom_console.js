// Paste into DevTools Console on a LIVE (status=50, not replay) chart_trac.html page, then Enter.
// Opens OUR OWN WebSocket to sailfish-ntwss (same static token="sailfish" the page itself uses -
// confirmed from the page's own Network > WS > Headers > Request URL), subscribes to
// /topic/BUOY_DATA_<raceCd> for this page's race, decodes the binary protobuf frames with the
// same field layout backend/app/decoder.py's decode_buoy_frame() uses, and prints each decoded
// reading next to the page's own data-compassvalue at that same instant.

(() => {
  const params = new URLSearchParams(location.search);
  const raceCd = params.get("raceCd");
  if (!raceCd) { console.error("No raceCd in URL"); return; }

  function readVarint(buf, pos) {
    let result = 0, shift = 0, b;
    do {
      b = buf[pos++];
      result |= (b & 0x7f) << shift;
      shift += 7;
    } while (b & 0x80);
    return [result >>> 0, pos];
  }

  function parseProtobufFields(buf) {
    const fields = {};
    let pos = 0;
    while (pos < buf.length) {
      let tag;
      [tag, pos] = readVarint(buf, pos);
      const fieldNo = tag >>> 3, wireType = tag & 0x7;
      if (wireType === 0) {
        [fields[fieldNo], pos] = readVarint(buf, pos);
      } else if (wireType === 1) {
        fields[fieldNo] = new DataView(buf.buffer, buf.byteOffset + pos, 8).getFloat64(0, true);
        pos += 8;
      } else if (wireType === 2) {
        let len;
        [len, pos] = readVarint(buf, pos);
        fields[fieldNo] = buf.slice(pos, pos + len);
        pos += len;
      } else if (wireType === 5) {
        fields[fieldNo] = new DataView(buf.buffer, buf.byteOffset + pos, 4).getFloat32(0, true);
        pos += 4;
      } else {
        throw new Error(`Unsupported wire type ${wireType}`);
      }
    }
    return fields;
  }

  function decodeBuoyFrame(binary) {
    try {
      const outer = parseProtobufFields(binary.slice(2));
      const record = parseProtobufFields(outer[1]);
      const deviceBytes = record[4];
      const deviceCd = deviceBytes ? new TextDecoder().decode(deviceBytes) : null;
      return {
        deviceCd,
        speed: record[11],
        degree: record[17],
        capturedAtMs: record[23],
      };
    } catch (e) {
      return null;
    }
  }

  function readDom() {
    const el = document.querySelector("[data-compassvalue]");
    return el ? el.getAttribute("data-compassvalue") : null;
  }

  function base64ToBytes(b64) {
    const bin = atob(b64);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  const url = `wss://${location.host}/sailfish-ntwss?token=sailfish`;
  const ws = new WebSocket(url);
  let n = 0;
  const MAX = 30;
  let heartbeatTimer = null;
  let noDataWarned = false;
  const NO_DATA_WARNING_MS = 20000;
  const noDataTimer = setTimeout(() => {
    if (n === 0) {
      noDataWarned = true;
      console.warn(
        "%cNo BUOY_DATA frames in 20s. This topic only pushes data while the race is " +
        "actually LIVE/RECORDING (status 50) - waiting, finished, or replay races connect " +
        "fine but send nothing. Still listening in case it goes live...",
        "color:#e67e22;font-weight:bold"
      );
    }
  }, NO_DATA_WARNING_MS);

  ws.addEventListener("open", () => {
    console.log("%cWS opened, waiting for CONNECTED...", "color:cyan");
  });

  ws.addEventListener("message", (ev) => {
    const data = ev.data;
    if (data === "\n") return; // heartbeat
    let parsed;
    try { parsed = JSON.parse(data); } catch { parsed = null; }
    if (parsed && parsed.v === "CONNECTED") {
      ws.send(JSON.stringify({ subscribe: `/topic/BUOY_DATA_${raceCd}` }));
      console.log(`%cSubscribed to BUOY_DATA_${raceCd} - watching up to ${MAX} readings`, "color:orange;font-weight:bold");
      console.log("time       WS deg    WS kt     DOM (deg#kt)");
      heartbeatTimer = setInterval(() => ws.readyState === WebSocket.OPEN && ws.send("\n"), 10000);
      return;
    }
    if (parsed) return; // some other JSON control frame (subscribe ack, etc.)

    // Not JSON -> base64-encoded binary frame.
    let binary;
    try { binary = base64ToBytes(data); } catch { return; }
    const wind = decodeBuoyFrame(binary);
    if (!wind || wind.speed == null || wind.degree == null) return;

    n++;
    const timeLabel = new Date().toLocaleTimeString("en-GB");
    const domVal = readDom();
    console.log(
      `${timeLabel}  ${wind.degree.toFixed(2).padStart(7)}  ${wind.speed.toFixed(2).padStart(7)}   ${domVal}`
    );
    if (n >= MAX) {
      console.log("%cDone - closing socket", "color:orange");
      ws.close();
    }
  });

  ws.addEventListener("error", (e) => console.error("WS error", e));
  ws.addEventListener("close", () => {
    console.log("%cWS closed", "color:orange");
    clearInterval(heartbeatTimer);
    clearTimeout(noDataTimer);
  });
})();

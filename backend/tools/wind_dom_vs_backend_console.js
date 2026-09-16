// Paste this whole block into DevTools Console on a LIVE (not replay) chart_trac.html page,
// then press Enter. It polls both sources every 3s for 20 rounds and prints a comparison table:
//   - DOM:     the exact data-compassvalue attribute the extension (content.js) scrapes, no math.
//   - BACKEND: the same REST endpoint + decode our Python backend uses
//              (getRaceDatas -> LZString decompress -> JSON -> windInstrumentList[main].runtime[10]/[16]),
//              reimplemented here in plain JS so it runs standalone in the console.
//
// Get raceCd from the page URL's ?raceCd=... param automatically.

(() => {
  // --- Minimal LZString (pieroxy/lz-string, public domain) - only the pieces we need ---
  const LZString = (function () {
    const keyStrBase64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=";
    const keyStrUriSafe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-$";
    const baseReverseDic = {};
    function getBaseValue(alphabet, character) {
      if (!baseReverseDic[alphabet]) {
        baseReverseDic[alphabet] = {};
        for (let i = 0; i < alphabet.length; i++) baseReverseDic[alphabet][alphabet.charAt(i)] = i;
      }
      return baseReverseDic[alphabet][character];
    }
    function _decompress(length, resetValue, getNextValue) {
      const dictionary = [];
      let enlargeIn = 4, dictSize = 4, numBits = 3, entry = "", result = [];
      let i, w, bits, resb, maxpower, power, c;
      const data = { val: getNextValue(0), position: resetValue, index: 1 };
      for (i = 0; i < 3; i += 1) dictionary[i] = i;
      bits = 0; maxpower = Math.pow(2, 2); power = 1;
      while (power != maxpower) {
        resb = data.val & data.position;
        data.position >>= 1;
        if (data.position == 0) { data.position = resetValue; data.val = getNextValue(data.index++); }
        bits |= (resb > 0 ? 1 : 0) * power;
        power <<= 1;
      }
      switch (bits) {
        case 0:
          bits = 0; maxpower = Math.pow(2, 8); power = 1;
          while (power != maxpower) {
            resb = data.val & data.position; data.position >>= 1;
            if (data.position == 0) { data.position = resetValue; data.val = getNextValue(data.index++); }
            bits |= (resb > 0 ? 1 : 0) * power; power <<= 1;
          }
          c = String.fromCharCode(bits);
          break;
        case 1:
          bits = 0; maxpower = Math.pow(2, 16); power = 1;
          while (power != maxpower) {
            resb = data.val & data.position; data.position >>= 1;
            if (data.position == 0) { data.position = resetValue; data.val = getNextValue(data.index++); }
            bits |= (resb > 0 ? 1 : 0) * power; power <<= 1;
          }
          c = String.fromCharCode(bits);
          break;
        case 2:
          return "";
      }
      dictionary[3] = c; w = c; result.push(c);
      while (true) {
        if (data.index > length) return "";
        bits = 0; maxpower = Math.pow(2, numBits); power = 1;
        while (power != maxpower) {
          resb = data.val & data.position; data.position >>= 1;
          if (data.position == 0) { data.position = resetValue; data.val = getNextValue(data.index++); }
          bits |= (resb > 0 ? 1 : 0) * power; power <<= 1;
        }
        switch (c = bits) {
          case 0:
            bits = 0; maxpower = Math.pow(2, 8); power = 1;
            while (power != maxpower) {
              resb = data.val & data.position; data.position >>= 1;
              if (data.position == 0) { data.position = resetValue; data.val = getNextValue(data.index++); }
              bits |= (resb > 0 ? 1 : 0) * power; power <<= 1;
            }
            dictionary[dictSize++] = String.fromCharCode(bits);
            c = dictSize - 1; enlargeIn--;
            break;
          case 1:
            bits = 0; maxpower = Math.pow(2, 16); power = 1;
            while (power != maxpower) {
              resb = data.val & data.position; data.position >>= 1;
              if (data.position == 0) { data.position = resetValue; data.val = getNextValue(data.index++); }
              bits |= (resb > 0 ? 1 : 0) * power; power <<= 1;
            }
            dictionary[dictSize++] = String.fromCharCode(bits);
            c = dictSize - 1; enlargeIn--;
            break;
          case 2:
            return result.join("");
        }
        if (enlargeIn == 0) { enlargeIn = Math.pow(2, numBits); numBits++; }
        if (dictionary[c]) entry = dictionary[c];
        else { if (c === dictSize) entry = w + w.charAt(0); else return null; }
        result.push(entry);
        dictionary[dictSize++] = w + entry.charAt(0);
        enlargeIn--;
        w = entry;
        if (enlargeIn == 0) { enlargeIn = Math.pow(2, numBits); numBits++; }
      }
    }
    return {
      decompressFromBase64: function (input) {
        if (input == null) return "";
        if (input == "") return null;
        return _decompress(input.length, 32, function (index) {
          return getBaseValue(keyStrBase64, input.charAt(index));
        });
      },
      decompressFromEncodedURIComponent: function (input) {
        if (input == null) return "";
        if (input == "") return null;
        input = input.replace(/ /g, "+");
        return _decompress(input.length, 32, function (index) {
          return getBaseValue(keyStrUriSafe, input.charAt(index));
        });
      },
    };
  })();

  const params = new URLSearchParams(location.search);
  const raceCd = params.get("raceCd");
  if (!raceCd) { console.error("No raceCd in URL"); return; }

  function decodeSnapshot(compressed) {
    let value = compressed.replace(/ /g, "+");
    let decoded = null;
    const tryDecoders = /[-$]/.test(value)
      ? [LZString.decompressFromEncodedURIComponent, LZString.decompressFromBase64]
      : [LZString.decompressFromBase64, LZString.decompressFromEncodedURIComponent];
    for (const fn of tryDecoders) {
      try { decoded = fn(value); } catch (e) { continue; }
      if (decoded) break;
    }
    if (!decoded) throw new Error("Unable to decompress snapshot");
    return JSON.parse(decoded);
  }

  function num(runtime, i) {
    if (i >= runtime.length || runtime[i] === "" || runtime[i] == null) return null;
    const v = parseFloat(runtime[i]);
    return isNaN(v) ? null : v;
  }

  async function readBackend() {
    const nowMs = Date.now();
    const res = await fetch(
      `/sf-admin/api/app-api/match/race/live2/getRaceDatas?raceCd=${raceCd}&time=${nowMs}`,
      { headers: { "Accept-Language": "en" } }
    );
    const body = await res.json();
    const snapshot = decodeSnapshot(body.result);
    const instruments = (snapshot.windInstrumentList || []).filter((i) => i.windInstrumentCd);
    if (!instruments.length) return null;
    const main = instruments.find((i) => String(i.rollType).toLowerCase() === "main") || instruments[0];
    const runtime = main.runtime || [];
    return {
      speed: num(runtime, 10),
      degree: num(runtime, 16),
      capturedAtMs: num(runtime, 22),
    };
  }

  function readDom() {
    const el = document.querySelector("[data-compassvalue]");
    return el ? el.getAttribute("data-compassvalue") : null;
  }

  let n = 0;
  const MAX = 20;
  const INTERVAL_MS = 3000;
  console.log(`%cWatching raceCd=${raceCd} — ${MAX} rounds every ${INTERVAL_MS / 1000}s`, "color:orange;font-weight:bold");
  console.log("time       DOM (deg#kt)              backend deg   backend kt   age_s");

  const timer = setInterval(async () => {
    n++;
    const timeLabel = new Date().toLocaleTimeString("en-GB");
    const domVal = readDom();
    let line = `${timeLabel}  ${String(domVal).padEnd(24)}`;
    try {
      const backend = await readBackend();
      if (backend) {
        const ageS = backend.capturedAtMs ? ((Date.now() - backend.capturedAtMs) / 1000).toFixed(1) : "?";
        line += `${backend.degree?.toFixed(2).padStart(10) ?? "NA"}   ${backend.speed?.toFixed(2).padStart(9) ?? "NA"}   ${ageS}`;
      } else {
        line += "(no wind data)";
      }
    } catch (e) {
      line += `ERROR: ${e.message}`;
    }
    console.log(line);
    if (n >= MAX) clearInterval(timer);
  }, INTERVAL_MS);
})();

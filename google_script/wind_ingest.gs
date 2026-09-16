/**
 * ==========================================================================
 * wind_ingest.gs — รับลมจาก backend (wind_auto) ผ่าน doPost()
 * เพิ่มใหม่ทั้งไฟล์ ของเดิม (doGet/getWindData/clearDailyResponses ใน main.gs)
 * ไม่แตะ — project เดียวกันใช้ namespace ร่วมกันได้เลย
 *
 * สนามนี้มีทุ่นวัดลมทุ่นเดียวใช้ร่วมกันทั้งสนาม (ไม่ใช่ต่อประเภทเรือ) —
 * ชีตปลายทางเลยไม่แยกตาม boat class อีกต่อไป มีคอลัมน์ "Source" กำกับไว้
 * แค่เพื่อ debug ว่าค่านั้นอ่านมาจาก race ไหน ไม่ได้ใช้ filter อะไร
 *
 * Deploy: Apps Script > Deploy > New version > Web app,
 *   Execute as: Me, Who has access: Anyone
 * ตั้งค่า: Project Settings > Script Properties >
 *   WIND_INGEST_TOKEN = <token ยาวๆ ตั้งเอง ใช้ร่วมกับ backend .env>
 *   WIND_LIVE_URL = <URL ของ backend GET /public/wind/current เช่น
 *     https://<โดเมน cloudflared tunnel>/public/wind/current>
 *     ใช้สำหรับปุ่ม "ตอนนี้จริงๆ" บนหน้าเว็บ (getLiveWindNow) - ถ้าไม่ตั้ง
 *     ไว้ ปุ่มนั้นจะโชว์ "ยังไม่ตั้งค่า" เฉยๆ ไม่กระทบอย่างอื่น
 * Trigger: Triggers > ลบ trigger clearDailyResponses รายวันเดิม >
 *   สร้าง trigger รายวันเรียก clearResponses48h แทน
 * ==========================================================================
 */

// ชีตดิบที่ฟอร์มเขียนลง — ชื่อเดียวกับ setup.gs RAW_SHEET_NAME
var WIND_RAW_SHEET = "การตอบแบบฟอร์ม 1";

// Canonical header ล็อกตาม setup.gs ensureRawHeaders_ (ต้องตรงเป๊ะ case-sensitive)
// A=ประทับเวลา(Date), B=Wind Degree(ข้อความลงท้าย "(183°)"), C=Event Name,
// D=Wind Speed(ตัวเลข), E=Source (race ที่อ่านค่านี้มา - แค่ debug ไม่ filter)
var WIND_RAW_HEADERS = ["ประทับเวลา", "Wind Degree", "Event Name", "Wind Speed", "Source"];

function windJsonOut(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

/**
 * Backend ยิง POST JSON มาที่ /exec:
 *   {token, event, degree_text, degree_num, speed_kts, boat_class}
 * Token อยู่ใน POST body เท่านั้น — ห้ามส่งทาง query string
 * ตอบ {ok:true, sheetRow, classSheet} หรือ {ok:false, reason}
 * หมายเหตุ: ContentService คืน HTTP 200 เสมอ ฝั่ง backend เช็ค field ok ใน body
 */
// รูปแบบที่ degree_text ต้องลงท้ายด้วย เช่น "...(63°)" หรือ "...(63.5°)"
// ให้ตรงกับที่ REGEXEXTRACT ในสูตรค่าเฉลี่ยของ setup.gs คาดหวัง
var WIND_DEGREE_TEXT_PATTERN = /\(\d+(\.\d+)?°?\)\s*$/;

function doPost(e) {
  // กันหลายคลาสยิงพร้อมกันชนกันตอน appendRow (เช่น 5 race แข่งพร้อมกันทุก 30s)
  var lock = LockService.getScriptLock();
  try {
    lock.waitLock(5000); // รอคิวสูงสุด 5 วิ
  } catch (lockErr) {
    return windJsonOut({ok: false, reason: "locked, try again"});
  }

  try {
    if (!e || !e.postData || !e.postData.contents) {
      return windJsonOut({ok: false, reason: "empty body"});
    }
    var body = JSON.parse(e.postData.contents);

    var expected = PropertiesService.getScriptProperties().getProperty("WIND_INGEST_TOKEN");
    if (!expected || body.token !== expected) {
      return windJsonOut({ok: false, reason: "unauthorized"});
    }
    var deg = Number(body.degree_num);
    var spd = Number(body.speed_kts);
    if (!isFinite(deg) || !isFinite(spd)) {
      return windJsonOut({ok: false, reason: "bad numbers"});
    }
    if (typeof body.degree_text !== "string" || typeof body.event !== "string") {
      return windJsonOut({ok: false, reason: "bad text fields"});
    }
    // degree_text ต้องมีเลของศาต่อท้ายแบบที่สูตรค่าเฉลี่ยดึงได้ (กัน format เพี้ยนแล้วไปพังเงียบๆ ที่ REGEXEXTRACT)
    if (!WIND_DEGREE_TEXT_PATTERN.test(body.degree_text)) {
      return windJsonOut({ok: false, reason: "degree_text format mismatch, expected suffix like (63°)"});
    }
    // เลขใน degree_text ต้องตรงกับ degree_num ที่ส่งมา (กัน backend ส่งสอง field ไม่ตรงกัน)
    var extractedDeg = Number(body.degree_text.match(WIND_DEGREE_TEXT_PATTERN)[0].replace(/[^\d.]/g, ""));
    if (Math.abs(extractedDeg - deg) > 0.5) {
      return windJsonOut({ok: false, reason: "degree_text/degree_num mismatch"});
    }

    var raw = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(WIND_RAW_SHEET);
    if (!raw) {
      return windJsonOut({ok: false, reason: "no raw sheet"});
    }
    // Header lock: เขียนตามตำแหน่งตายตัว A–E เท่านั้น ถ้า header ไม่ตรง
    // canonical ตอบ fail ดังๆ ห้ามเขียนเงียบ (กันค่าลงผิดคอลัมน์แล้วสูตรเพี้ยน)
    var headers = raw.getRange(1, 1, 1, WIND_RAW_HEADERS.length).getValues()[0];
    for (var i = 0; i < WIND_RAW_HEADERS.length; i++) {
      if (headers[i] !== WIND_RAW_HEADERS[i]) {
        return windJsonOut({ok: false, reason: "header mismatch"});
      }
    }
    // A=Date จริง (สูตรเทียบเวลา), B=ข้อความ, C=event, D=ตัวเลข (AVERAGEIFS), E=source (debug only)
    var source = typeof body.source === "string" && body.source ? body.source : "SailFish";
    raw.appendRow([new Date(), body.degree_text, body.event, spd, source]);
    SpreadsheetApp.flush();
    return windJsonOut({ok: true, sheetRow: raw.getLastRow()});
  } catch (err) {
    return windJsonOut({ok: false, reason: String(err).slice(0, 200)});
  } finally {
    lock.releaseLock();
  }
}

/**
 * ดึงค่าลม "ตอนนี้จริงๆ" ตรงจาก backend (ไม่ผ่านชีต ไม่มี lag จาก
 * สูตร/สมูท/รอบ poll ของ appendRow) — เรียกจาก background.js.html ผ่าน
 * google.script.run เป็นระยะ ฝั่งนี้ยิง UrlFetchApp เอง (server-to-server)
 * เลยไม่ติด CORS แบบที่ browser fetch ตรงๆ จะเจอ
 *
 * ต้องตั้ง Script Properties > WIND_LIVE_URL ไว้ก่อน (ดู comment บนสุดไฟล์)
 * คืนค่า {ok:true, matches:[...]} หรือ {ok:false, reason:"..."} เสมอ ไม่
 * throw ออกไปให้ client เห็น error ดิบๆ
 */
function getLiveWindNow() {
  var url = PropertiesService.getScriptProperties().getProperty("WIND_LIVE_URL");
  if (!url) {
    return {ok: false, reason: "WIND_LIVE_URL ยังไม่ได้ตั้งใน Script Properties"};
  }
  try {
    // Apps Script's UrlFetchApp ไม่มี option ตั้ง timeout เอง (fix ~ไม่กี่สิบ
    // วิของแพลตฟอร์ม) - muteHttpExceptions กันแค่ throw ตอน backend ตอบ
    // non-2xx ไม่ได้ช่วยเรื่อง timeout ถ้า backend ค้าง/ล่มแบบไม่ตอบเลย
    // request นี้จะรอจน Apps Script ตัดเองตามค่า default ของแพลตฟอร์ม
    var response = UrlFetchApp.fetch(url, {
      method: "get",
      muteHttpExceptions: true,
    });
    if (response.getResponseCode() !== 200) {
      return {ok: false, reason: "backend ตอบ HTTP " + response.getResponseCode()};
    }
    var body = JSON.parse(response.getContentText());
    return {ok: true, matches: body.matches || []};
  } catch (err) {
    return {ok: false, reason: String(err).slice(0, 200)};
  }
}

/**
 * ล้างชีตดิบทุก 48 ชม. (แทน clearDailyResponses รายวัน)
 * ใช้ trigger รายวันเหมือนเดิม แต่ข้ามถ้ายังไม่ครบ 48 ชม. นับจากครั้งก่อน
 * (Apps Script ตั้ง trigger แบบวันเว้นวันตรงๆ ไม่ได้)
 */
function clearResponses48h() {
  var props = PropertiesService.getScriptProperties();
  var last = Number(props.getProperty("WIND_LAST_CLEAR_MS") || 0);
  if (Date.now() - last < 48 * 60 * 60 * 1000) {
    return;
  }
  clearRawRows_();
  props.setProperty("WIND_LAST_CLEAR_MS", String(Date.now()));
}

/**
 * ล้างข้อมูลดิบทันที ไม่รอ 48 ชม. — เรียกจากเมนู "จัดการข้อมูลลม" บนสเปรดชีต
 * (ดู onOpen() ใน main.gs) มี dialog ถามยืนยันก่อนลบเสมอ กันมือลั่น
 */
function clearRawNow() {
  var ui = SpreadsheetApp.getUi();
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(WIND_RAW_SHEET);
  var rowCount = sheet ? Math.max(0, sheet.getLastRow() - 1) : 0;

  if (!sheet || rowCount === 0) {
    ui.alert("ไม่มีข้อมูลดิบให้ล้างตอนนี้");
    return;
  }

  var response = ui.alert(
    "ล้างข้อมูลลมดิบทันที",
    "จะลบข้อมูลดิบทั้งหมด " + rowCount + " แถว ออกจากชีต \"" + WIND_RAW_SHEET + "\"\n" +
    "(ไม่กระทบชีต Realtime/3min Data/5min Data เพราะดึงจากชีตนี้แบบสูตร จะว่างไปเองตามข้อมูลดิบ)\n\n" +
    "ยืนยันลบเลยไหม? กู้คืนไม่ได้",
    ui.ButtonSet.YES_NO
  );
  if (response !== ui.Button.YES) {
    return;
  }

  clearRawRows_();
  PropertiesService.getScriptProperties().setProperty("WIND_LAST_CLEAR_MS", String(Date.now()));
  ui.alert("ล้างข้อมูลดิบ " + rowCount + " แถวเรียบร้อยแล้ว");
}

/**
 * ลบแถวข้อมูลดิบทั้งหมด (เหลือแค่ header) — ใช้ clearContent() ไม่ใช่
 * deleteRows() เพราะ Sheets ไม่ยอมให้ deleteRows จนไม่เหลือแถวที่ไม่ frozen
 * เลยสักแถว (error: "not possible to delete all non-frozen rows") ถ้า
 * ชีตไม่มีแถวว่างเผื่อไว้ท้ายชีตพอ — clearContent() ไม่มีข้อจำกัดนี้ และ
 * appendRow() ของ doPost() ใช้ getLastRow() (นับจากเนื้อหา ไม่ใช่ row จริง)
 * เลยยังต่อแถวถัดจาก header ได้ปกติแม้แถวล่างๆ จะยังว่างเปล่าอยู่ในชีต
 */
function clearRawRows_() {
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(WIND_RAW_SHEET);
  if (!sheet) {
    return;
  }
  var lastRow = sheet.getLastRow();
  var lastCol = sheet.getLastColumn();
  if (lastRow > 1 && lastCol > 0) {
    sheet.getRange(2, 1, lastRow - 1, lastCol).clearContent();
  }
}

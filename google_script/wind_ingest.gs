/**
 * ==========================================================================
 * wind_ingest.gs — รับลมจาก backend (wind_auto) ผ่าน doPost()
 * เพิ่มใหม่ทั้งไฟล์ ของเดิม (doGet/getWindData/clearDailyResponses ใน main.gs)
 * ไม่แตะ — project เดียวกันใช้ namespace ร่วมกันได้เลย
 *
 * Deploy: Apps Script > Deploy > New version > Web app,
 *   Execute as: Me, Who has access: Anyone
 * ตั้งค่า: Project Settings > Script Properties >
 *   WIND_INGEST_TOKEN = <token ยาวๆ ตั้งเอง ใช้ร่วมกับ backend .env>
 * Trigger: Triggers > ลบ trigger clearDailyResponses รายวันเดิม >
 *   สร้าง trigger รายวันเรียก clearResponses48h แทน
 * ==========================================================================
 */

// ชีตดิบที่ฟอร์มเขียนลง — ชื่อเดียวกับ setup.gs RAW_SHEET_NAME
var WIND_RAW_SHEET = "การตอบแบบฟอร์ม 1";

// Canonical header ล็อกตาม setup.gs ensureRawHeaders_ (ต้องตรงเป๊ะ case-sensitive)
// A=ประทับเวลา(Date), B=Wind Degree(ข้อความลงท้าย "(183°)"), C=Event Name,
// D=Wind Speed(ตัวเลข), E=Boat Class
var WIND_RAW_HEADERS = ["ประทับเวลา", "Wind Degree", "Event Name", "Wind Speed", "Boat Class"];

// ต้องตรงกับ BOAT_CLASSES ใน setup.gs เป๊ะ (สูตรเทียบ E = '<value>' case-sensitive)
var WIND_BOAT_CLASSES = ["ILCA4", "ILCA6", "ILCA7", "Optimist", "420", "470", "29er", "RS:X", "Windsurf", "อื่นๆ"];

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
    if (WIND_BOAT_CLASSES.indexOf(body.boat_class) < 0) {
      return windJsonOut({ok: false, reason: "bad boat_class"});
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
    // A=Date จริง (สูตรเทียบเวลา), B=ข้อความ, C=event, D=ตัวเลข (AVERAGEIFS), E=class
    raw.appendRow([new Date(), body.degree_text, body.event, spd, body.boat_class]);
    SpreadsheetApp.flush();
    return windJsonOut({ok: true, sheetRow: raw.getLastRow(), classSheet: body.boat_class + " - Realtime"});
  } catch (err) {
    return windJsonOut({ok: false, reason: String(err).slice(0, 200)});
  } finally {
    lock.releaseLock();
  }
}

/**
 * ล้างชีตดิบทุก 48 ชม. (แทน clearDailyResponses รายวัน)
 * ใช้ trigger รายวันเหมือนเดิม แต่ข้ามถ้ายังไม่ครบ 48 ชม. นับจากครั้งก่อน
 * (Apps Script ตั้ง trigger แบบวันเว้นวันตรงๆ ไม่ได้)
 * หมายเหตุ: ใช้ deleteRows (ไม่ใช่ clear) เพื่อไม่ให้ฟอร์ม append ตกไปแถวล่างสุด
 */
function clearResponses48h() {
  var props = PropertiesService.getScriptProperties();
  var last = Number(props.getProperty("WIND_LAST_CLEAR_MS") || 0);
  if (Date.now() - last < 48 * 60 * 60 * 1000) {
    return;
  }
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(WIND_RAW_SHEET);
  if (!sheet) {
    return;
  }
  var lastRow = sheet.getLastRow();
  if (lastRow > 1) {
    sheet.deleteRows(2, lastRow - 1);
  }
  props.setProperty("WIND_LAST_CLEAR_MS", String(Date.now()));
}

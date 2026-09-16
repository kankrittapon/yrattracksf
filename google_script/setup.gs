/**
 * ==========================================================================
 * setupWindSheets.gs
 * สคริปต์ตั้งค่าเริ่มต้น — สร้างชีตทั้งหมดที่ระบบต้องใช้ พร้อมสูตร
 * รันครั้งเดียว: เปิด Apps Script > เลือกฟังก์ชัน setupWindSheets > Run
 *
 * ⚠️ คำเตือน: ฟังก์ชันนี้จะลบชีตแยกประเภทเรือเก่าทั้งหมดทิ้ง (ระบบเปลี่ยนมาใช้
 * ทุ่นเดียวรวมทั้งสนามแล้ว ไม่แยกต่อ boat class อีกต่อไป) แล้ว CLEAR + เขียน
 * สูตรใหม่ทับชีต Realtime/3min Data/5min Data ด้วย ถ้ามีข้อมูล/สูตรแก้มือ
 * อยากเก็บไว้ ให้ backup (Make a copy) สเปรดชีตทั้งไฟล์ก่อนรัน
 * ==========================================================================
 */

const RAW_SHEET_NAME = "การตอบแบบฟอร์ม 1";

// สนามนี้มีทุ่นวัดลมทุ่นเดียวใช้ร่วมกันทั้งสนาม (ไม่ได้แยกต่อประเภทเรือ) —
// เลยไม่มีชีตแยกตาม boat class แล้ว มีแค่ 3 ชีตตาม MODES ด้านล่าง

// นิยามโหมด: ชื่อชีต, หน้าต่างเวลาสำหรับคำนวณค่าเฉลี่ย (นาที), ป้ายกำกับที่โชว์
const MODES = [
  { name: "Realtime",  windowMin: 5,  label: "5 นาที" },
  { name: "3min Data", windowMin: 9,  label: "9 นาที" },
  { name: "5min Data", windowMin: 15, label: "15 นาที" }
];

// ช่วงแถวสูงสุดที่สูตรจะอ่านจากชีตดิบ (กันสูตรอ้าง column ทั้งคอลัมน์ซึ่งช้า)
// 50000 รองรับ ~3.4 วันที่ 5 class พร้อมกัน (10 แถว/นาที) — ต้องเกิน window
// ล้างชีต 48 ชม. (~29k แถว) ไม่งั้นสูตรบอดหลังแถวที่ 20000
const RAW_MAX_ROW = 50000;

/**
 * ฟังก์ชันหลัก — เรียกอันนี้อันเดียวพอ
 * ลบชีตแยกประเภทเรือเก่าทิ้งก่อนเสมอ (เหลือแค่ 3 ชีตตาม MODES)
 */
function setupWindSheets() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();

  removeAllClassSheets();
  ensureRawHeaders_(ss);

  // ทุ่นเดียวใช้ทั้งสนาม - ไม่มี filter ประเภทเรือแล้ว
  MODES.forEach(mode => buildSheet_(ss, mode));

  SpreadsheetApp.flush();
  Logger.log("สร้างชีตครบแล้ว: " + MODES.length + " แผ่น (Realtime / 3min Data / 5min Data)");
}

/**
 * ตรวจ/สร้าง header ของชีตดิบที่ฟอร์มเขียนลง
 * A=Timestamp, B=Wind Degree, C=Event Name, D=Wind Speed, E=Source (debug only)
 */
function ensureRawHeaders_(ss) {
  let sheet = ss.getSheetByName(RAW_SHEET_NAME);
  if (!sheet) sheet = ss.insertSheet(RAW_SHEET_NAME);

  const headers = ["ประทับเวลา", "Wind Degree", "Event Name", "Wind Speed", "Source"];
  const current = sheet.getRange(1, 1, 1, headers.length).getValues()[0];
  const mismatch = headers.some((h, i) => current[i] !== h);

  if (mismatch) {
    sheet.getRange(1, 1, 1, headers.length)
      .setValues([headers])
      .setFontWeight("bold")
      .setBackground("#673ab7")
      .setFontColor("#ffffff");
    sheet.setFrozenRows(1);
  }
}

/**
 * สร้าง/รีเซ็ต 1 ชีตปลายทาง (ทั้ง ALL และแยกประเภท) พร้อมสูตรทั้งหมด
 */
function buildSheet_(ss, mode) {
  const sheetName = mode.name;
  let sheet = ss.getSheetByName(sheetName);
  if (!sheet) {
    sheet = ss.insertSheet(sheetName);
  } else {
    sheet.clear();
  }

  // --- Header แถวข้อมูลดิบ (A:D) — D=Source เพิ่มมาเพื่อ debug ว่าค่านั้นมาจาก race ไหน ---
  sheet.getRange("A1:D1")
    .setValues([["Timestamp", "Wind Degree", "Wind Speed", "Source"]])
    .setFontWeight("bold")
    .setBackground("#1a73e8")
    .setFontColor("#ffffff");
  sheet.setColumnWidths(1, 4, 130);

  // --- A2: ดึงข้อมูลดิบของวันนี้ 15 แถวล่าสุด เรียงใหม่สุดขึ้นบน ---
  // ทุ่นเดียวใช้ทั้งสนาม - ไม่ filter ตามอะไรอีกแล้ว
  // ช่วงเริ่มที่ A2:E (ข้าม header แถว 1 ไปเลย) + header param เป็น 0 —
  // ห้ามใช้ A:E (ทั้งคอลัมน์รวม header) เพราะตอนชีตดิบมีข้อมูลน้อย/ไม่มีเลย
  // Google Sheets เดาประเภทคอลัมน์ A ผิด แล้ว WHERE A >= date ไม่กรอง
  // header row ("ประทับเวลา") ออก จนโผล่มาเป็นแถวข้อมูลปลอม
  const dataFormula =
    "=IFERROR(QUERY('" + RAW_SHEET_NAME + "'!A2:E," +
    "\"SELECT A, B, D, E WHERE A >= date '\"&TEXT(TODAY(),\"yyyy-mm-dd\")&\"'" +
    " ORDER BY A DESC LIMIT 15 FORMAT A 'HH:mm'\",0),\"\")";
  sheet.getRange("A2").setFormula(dataFormula);
  // บังคับฟอร์แมตเวลาที่คอลัมน์ A ฝั่งแสดงผล — พึ่ง QUERY ... FORMAT อย่างเดียว
  // ไม่ได้ (เคยหลุดเป็น serial เช่น 46280.94336 ในชีตสร้างใหม่) ล็อกฟอร์แมตเซลล์ทับ
  sheet.getRange("A2:A16").setNumberFormat("HH:mm");

  // --- คอลัมน์ F:G: กล่องสรุปค่าเฉลี่ย (เลื่อนไปคอลัมน์ F เพราะ D/E ใช้แสดงข้อมูลดิบแล้ว) ---
  sheet.getRange("F1:G1").merge()
    .setValue("ค่าเฉลี่ยย้อนหลัง " + mode.label)
    .setFontWeight("bold")
    .setBackground("#eef2f5")
    .setHorizontalAlignment("center");

  sheet.getRange("F2").setValue("ความเร็วลมเฉลี่ย (kts)").setFontWeight("bold");
  sheet.getRange("F3").setValue("องศาลมเฉลี่ย (°)").setFontWeight("bold");
  sheet.getRange("G2:G3").setHorizontalAlignment("center").setFontSize(14).setFontWeight("bold");

  const timeStartExpr = "(NOW()-(" + mode.windowMin + "/1440))";

  // ความเร็วลมเฉลี่ย: AVERAGEIFS ตรงไปตรงมา (คอลัมน์ D เป็นตัวเลขอยู่แล้ว)
  const speedFormula = "=IFERROR(AVERAGEIFS('" + RAW_SHEET_NAME + "'!$D$2:$D$" + RAW_MAX_ROW + "," +
    "'" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + ",\">=\"&" + timeStartExpr + "),\"-\")";
  sheet.getRange("G2").setFormula(speedFormula).setNumberFormat("0.0");

  // องศาลมเฉลี่ย: ดึงตัวเลของศาท้ายข้อความ (เช่น "...(63°)") มาเฉลี่ยแบบธรรมดา
  // หมายเหตุ: เป็นค่าเฉลี่ยเลขคณิตทั่วไป ไม่ใช่ circular mean — ถ้าลมแกว่งข้าม 0/360°
  // องศา ในช่วงเวลานั้นพอดี ค่าเฉลี่ยอาจคลาดเคลื่อนได้ (ข้อจำกัดที่ยอมรับได้สำหรับ use-case นี้)
  const degreeFormula =
    "=IFERROR(" +
    "SUMPRODUCT(" +
      "IFERROR(VALUE(REGEXEXTRACT('" + RAW_SHEET_NAME + "'!$B$2:$B$" + RAW_MAX_ROW + ",\"(\\d+(\\.\\d+)?)\\D*$\")),0)*" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + "<>\"\")*" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + ">=" + timeStartExpr + ")" +
    ")/" +
    "SUMPRODUCT(" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + "<>\"\")*" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + ">=" + timeStartExpr + ")" +
    ")" +
    ",\"-\")";
  sheet.getRange("G3").setFormula(degreeFormula).setNumberFormat("0.0");

  // --- แถวสุดท้ายอัปเดตเมื่อไร (เผื่อ debug / โชว์ freshness) ---
  sheet.getRange("F5").setValue("อัปเดตล่าสุด:").setFontSize(10).setFontColor("#888");
  sheet.getRange("G5").setFormula("=TEXT(NOW(),\"HH:mm:ss\")").setFontSize(10).setFontColor("#888");
}

/**
 * (ทางเลือก) ลบชีตแยกประเภททั้งหมดที่สร้างจากสคริปต์นี้ — ใช้ตอนอยากเริ่มใหม่
 * ไม่ลบชีต "ทั้งหมด" (Realtime/3min Data/5min Data เดิม) และไม่แตะชีตดิบ
 */
function removeAllClassSheets() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const pattern = /^(.+) - (Realtime|3min Data|5min Data)$/;
  ss.getSheets().forEach(sheet => {
    if (pattern.test(sheet.getName())) {
      ss.deleteSheet(sheet);
    }
  });
  Logger.log("ลบชีตแยกประเภทเรือทั้งหมดแล้ว");
}


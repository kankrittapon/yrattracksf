/**
 * ==========================================================================
 * setupWindSheets.gs
 * สคริปต์ตั้งค่าเริ่มต้น — สร้างชีตทั้งหมดที่ระบบต้องใช้ พร้อมสูตร
 * รันครั้งเดียว: เปิด Apps Script > เลือกฟังก์ชัน setupWindSheets > Run
 *
 * ⚠️ คำเตือน: ฟังก์ชันนี้จะ CLEAR เนื้อหาของชีตปลายทางทุกแผ่นที่ตรงชื่อ
 * แล้วเขียนสูตรใหม่ทับ (เผื่อไว้แก้ชีตที่พังจาก #REF! ก่อนหน้านี้ด้วย)
 * ถ้าชีตไหนมีสูตร/ข้อมูลที่แก้มือไว้แล้วอยากเก็บ ให้ถอด class นั้นออกจาก
 * BOAT_CLASSES ก่อนรัน หรือ backup (Make a copy) สเปรดชีตทั้งไฟล์ก่อน
 * ==========================================================================
 */

const RAW_SHEET_NAME = "การตอบแบบฟอร์ม 1";

// รายชื่อประเภทเรือ — ต้องตรงกับค่าที่ extension/backend ส่งมาเป๊ะ (case-sensitive)
const BOAT_CLASSES = ["ILCA4", "ILCA6", "ILCA7", "Optimist", "420", "470", "29er", "RS:X", "Windsurf", "อื่นๆ"];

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
 */
function setupWindSheets() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();

  ensureRawHeaders_(ss);

  // ชุด "ทั้งหมด" (ไม่ filter ประเภทเรือ)
  MODES.forEach(mode => buildSheet_(ss, null, mode));

  // ชุดแยกตามประเภทเรือ
  BOAT_CLASSES.forEach(boatClass => {
    MODES.forEach(mode => buildSheet_(ss, boatClass, mode));
  });

  SpreadsheetApp.flush();
  Logger.log("สร้างชีตครบแล้ว: ทั้งหมด x3 + " + BOAT_CLASSES.length + " ประเภทเรือ x3 = " +
             (3 + BOAT_CLASSES.length * 3) + " แผ่น");
}

/**
 * ตรวจ/สร้าง header ของชีตดิบที่ฟอร์มเขียนลง
 * A=Timestamp, B=Wind Degree, C=Event Name, D=Wind Speed, E=Boat Class
 */
function ensureRawHeaders_(ss) {
  let sheet = ss.getSheetByName(RAW_SHEET_NAME);
  if (!sheet) sheet = ss.insertSheet(RAW_SHEET_NAME);

  const headers = ["ประทับเวลา", "Wind Degree", "Event Name", "Wind Speed", "Boat Class"];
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
function buildSheet_(ss, boatClass, mode) {
  const sheetName = boatClass ? (boatClass + " - " + mode.name) : mode.name;
  let sheet = ss.getSheetByName(sheetName);
  if (!sheet) {
    sheet = ss.insertSheet(sheetName);
  } else {
    sheet.clear();
  }

  // --- Header แถวข้อมูลดิบ (A:C) ---
  sheet.getRange("A1:C1")
    .setValues([["Timestamp", "Wind Degree", "Wind Speed"]])
    .setFontWeight("bold")
    .setBackground("#1a73e8")
    .setFontColor("#ffffff");
  sheet.setColumnWidths(1, 3, 130);

  const rawRange = "'" + RAW_SHEET_NAME + "'!A2:E" + RAW_MAX_ROW;
  const classCond = boatClass
    ? " AND E = '" + boatClass.replace(/'/g, "\\'") + "'"
    : "";

  // --- A2: ดึงข้อมูลดิบของวันนี้ 15 แถวล่าสุด เรียงใหม่สุดขึ้นบน ---
  const dataFormula =
    "=IFERROR(QUERY('" + RAW_SHEET_NAME + "'!A:E," +
    "\"SELECT A, B, D WHERE A >= date '\"&TEXT(TODAY(),\"yyyy-mm-dd\")&\"'" + classCond +
    " ORDER BY A DESC LIMIT 15 FORMAT A 'HH:mm'\",1),\"\")";
  sheet.getRange("A2").setFormula(dataFormula);
  // บังคับฟอร์แมตเวลาที่คอลัมน์ A ฝั่งแสดงผล — พึ่ง QUERY ... FORMAT อย่างเดียว
  // ไม่ได้ (เคยหลุดเป็น serial เช่น 46280.94336 ในชีตสร้างใหม่) ล็อกฟอร์แมตเซลล์ทับ
  sheet.getRange("A2:A16").setNumberFormat("HH:mm");

  // --- คอลัมน์ E:F: กล่องสรุปค่าเฉลี่ย ---
  sheet.getRange("E1:F1").merge()
    .setValue("ค่าเฉลี่ยย้อนหลัง " + mode.label)
    .setFontWeight("bold")
    .setBackground("#eef2f5")
    .setHorizontalAlignment("center");

  sheet.getRange("E2").setValue("ความเร็วลมเฉลี่ย (kts)").setFontWeight("bold");
  sheet.getRange("E3").setValue("องศาลมเฉลี่ย (°)").setFontWeight("bold");
  sheet.getRange("F2:F3").setHorizontalAlignment("center").setFontSize(14).setFontWeight("bold");

  const timeStartExpr = "(NOW()-(" + mode.windowMin + "/1440))";
  const classArrayCond = boatClass
    ? "('" + RAW_SHEET_NAME + "'!$E$2:$E$" + RAW_MAX_ROW + "=\"" + boatClass + "\")*"
    : "";

  // ความเร็วลมเฉลี่ย: AVERAGEIFS ตรงไปตรงมา (คอลัมน์ D เป็นตัวเลขอยู่แล้ว)
  let speedFormula = "=IFERROR(AVERAGEIFS('" + RAW_SHEET_NAME + "'!$D$2:$D$" + RAW_MAX_ROW + "," +
    "'" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + ",\">=\"&" + timeStartExpr;
  if (boatClass) {
    speedFormula += ",'" + RAW_SHEET_NAME + "'!$E$2:$E$" + RAW_MAX_ROW + ",\"" + boatClass + "\"";
  }
  speedFormula += "),\"-\")";
  sheet.getRange("F2").setFormula(speedFormula).setNumberFormat("0.0");

  // องศาลมเฉลี่ย: ดึงตัวเลของศาท้ายข้อความ (เช่น "...(63°)") มาเฉลี่ยแบบธรรมดา
  // หมายเหตุ: เป็นค่าเฉลี่ยเลขคณิตทั่วไป ไม่ใช่ circular mean — ถ้าลมแกว่งข้าม 0/360°
  // องศา ในช่วงเวลานั้นพอดี ค่าเฉลี่ยอาจคลาดเคลื่อนได้ (ข้อจำกัดที่ยอมรับได้สำหรับ use-case นี้)
  const degreeFormula =
    "=IFERROR(" +
    "SUMPRODUCT(" +
      "IFERROR(VALUE(REGEXEXTRACT('" + RAW_SHEET_NAME + "'!$B$2:$B$" + RAW_MAX_ROW + ",\"(\\d+(\\.\\d+)?)\\D*$\")),0)*" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + "<>\"\")*" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + ">=" + timeStartExpr + ")*" +
      classArrayCond + "1" +
    ")/" +
    "SUMPRODUCT(" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + "<>\"\")*" +
      "('" + RAW_SHEET_NAME + "'!$A$2:$A$" + RAW_MAX_ROW + ">=" + timeStartExpr + ")*" +
      classArrayCond + "1" +
    ")" +
    ",\"-\")";
  sheet.getRange("F3").setFormula(degreeFormula).setNumberFormat("0.0");

  // --- แถวสุดท้ายอัปเดตเมื่อไร (เผื่อ debug / โชว์ freshness) ---
  sheet.getRange("E5").setValue("อัปเดตล่าสุด:").setFontSize(10).setFontColor("#888");
  sheet.getRange("F5").setFormula("=TEXT(NOW(),\"HH:mm:ss\")").setFontSize(10).setFontColor("#888");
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


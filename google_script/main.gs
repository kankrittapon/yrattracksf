/**
 * ฟังก์ชันหลักในการแสดงผลหน้าเว็บ
 */
function doGet() {
  return HtmlService.createTemplateFromFile('index')
    .evaluate()
    .setTitle('Wind Monitoring Realtime')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1')
    .setXFrameOptionsMode(HtmlService.XFrameOptionsMode.ALLOWALL);
}

/**
 * ฟังก์ชันสำหรับรวมไฟล์ HTML อื่นๆ (เช่น JS, CSS) เข้ามาในไฟล์หลัก
 */
function include(filename) {
  return HtmlService.createHtmlOutputFromFile(filename).getContent();
}

/**
 * ฟังก์ชันดึงรายชื่อประเภทเรือทั้งหมด โดยอ่านจากชื่อแผ่นงานที่มีรูปแบบ "<Class> - <mode>"
 */
function getBoatClasses() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheets = ss.getSheets().map(s => s.getName());
  const classes = new Set();
  sheets.forEach(name => {
    const match = name.match(/^(.+) - (Realtime|3min Data|5min Data)$/);
    if (match) classes.add(match[1]);
  });
  return Array.from(classes).sort();
}

/**
 * ฟังก์ชันดึงข้อมูลจาก Sheet ตามประเภทเรือ + โหมดที่เลือก
 * ชื่อแผ่นงานต้องตั้งเป็นรูปแบบ "<BoatClass> - <mode>" เช่น "ILCA4 - Realtime"
 * boatClass = "ALL" หมายถึงดูข้อมูลรวมทุกประเภทเรือ (ใช้ชีต Realtime/3min Data/5min Data เดิม ไม่มี filter)
 */
function getWindData(boatClass, mode) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheetName = (boatClass === "ALL") ? mode : (boatClass + " - " + mode);
  const sheet = ss.getSheetByName(sheetName);

  if (!sheet) return { error: "ไม่พบแผ่นงาน: " + sheetName };

  const lastRow = sheet.getLastRow();
  if (lastRow < 2) return { error: "ไม่มีข้อมูลในตาราง" };

  // --- 1. ดึงข้อมูลหลัก 15 ชุดล่าสุด (คอลัมน์ A ถึง C) ---
  // อ่านช่วงตายตัว A2:C16 ที่ QUERY เขียนลง แล้วกรองแถวว่างออก — ห้ามใช้
  // getLastRow() เพราะแถว 5 ลงไปมีกล่องสรุป (E5/F5) ทำให้ดึงแถวว่างติดมา
  // ด้วยตอนข้อมูลยังน้อย
  const tableVals = sheet.getRange("A2:C16").getDisplayValues();
  const filled = tableVals.filter(row => row[0] !== "");
  const reversedData = filled.slice(-15).reverse(); // ดันข้อมูลใหม่ขึ้นบนสุด

  // --- 2. ป้ายกำกับตามโหมด ---
  let avgLabel;
  if (mode === "Realtime") {
    avgLabel = "5 นาที";
  } else if (mode === "3min Data") {
    avgLabel = "9 นาที";
  } else if (mode === "5min Data") {
    avgLabel = "15 นาที";
  } else {
    avgLabel = mode;
  }

  // --- 3. ค่าเฉลี่ยอ่านตรงจากเซลล์ F2/F3 ที่ setup.gs เป็นเจ้าของ ---
  // ห้ามสแกนทั้งคอลัมน์หา "ค่าล่าสุด" แบบเดิมเด็ดขาด — แถว 5 มี "อัปเดตล่าสุด"
  // (=TEXT(NOW())) ที่จะถูกหยิบผิดมาเป็นค่าเฉลี่ย (อาการ: ช่องความเร็วโชว์เวลา
  // 22:38:26) และคอลัมน์ G/E ไม่ได้เก็บค่าตามที่โค้ดเดิมเข้าใจ (อาการ: ช่ององศา
  // โชว์ "-" ตลอด) — สัญญา: ชีตปลายทางทุกแผ่นต้องมี F2=ความเร็วเฉลี่ย,
  // F3=องศาเฉลี่ย ตามที่ setup.gs สร้างให้
  let avgSpeed = sheet.getRange("F2").getDisplayValue();
  let avgDegree = sheet.getRange("F3").getDisplayValue();
  if (!avgSpeed) avgSpeed = "-";
  if (!avgDegree) avgDegree = "-";

  return {
    modeName: mode,
    rows: reversedData,
    summary: {
      speed: avgSpeed,
      degree: avgDegree,
      label: avgLabel
    }
  };
}

/**
 * ฟังก์ชันสำหรับล้างข้อมูลในชีต "การตอบแบบฟอร์ม 1" ทุกวัน
 */
function clearDailyResponses() {
  const sheetName = "การตอบแบบฟอร์ม 1";
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName(sheetName);
  
  if (!sheet) {
    console.error("ไม่พบแผ่นงานชื่อ: " + sheetName);
    return;
  }

  const lastRow = sheet.getLastRow();
  
  // ตรวจสอบว่ามีข้อมูลนอกจากหัวตาราง (แถวที่ 1) หรือไม่
  if (lastRow > 1) {
    // ลบตั้งแต่แถวที่ 2 จนถึงแถวสุดท้าย
    // การใช้ deleteRows สำคัญมากสำหรับ Google Forms เพื่อไม่ให้ข้อมูลใหม่ไปโผล่แถวล่างสุดที่เคยมีข้อมูลเดิม
    sheet.deleteRows(2, lastRow - 1);
    console.log("ล้างข้อมูลใน " + sheetName + " เรียบร้อยแล้ว");
  }
}

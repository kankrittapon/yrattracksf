# SailFish (www.saill.cn) — Site map: menus, DOM selectors, frontend & backend API

สร้างอัตโนมัติจาก `tools/sf-site-map/` เมื่อ 2026-12-11 12:54:59 (เวลาเครื่อง) ด้วยบัญชี tenant `139` (roles: match_manager, OUT_MATCH_CONTROL) — **อ่านอย่างเดียว**: crawler บล็อกทุก request ที่ไม่ใช่ GET ไปยัง saill.cn (ยกเว้น login/refresh-token) และเก็บ response เป็น "รูปร่าง" (key + type) เท่านั้น ไม่เก็บค่าจริง/token

> เอกสารวิเคราะห์แยกตามหัวข้ออยู่ใน [`docs/sailfish/`](../docs/sailfish/README.md) · ศัพท์ของโดเมนใน [`CONTEXT.md`](../CONTEXT.md)

## 0. สรุปสิ่งที่ค้นพบ

- **Admin (sf-admin)** เป็น yudao/ruoyi-vue-pro (Vue 2 + Element UI) — โครง URL/permission/API เดาได้ตามมาตรฐาน yudao: `/{module}/{entity}/page|get|create|update|delete|export-excel`
- **หน้า control ระดับบนสุด** (`/race-control`, `/race-live-control`, `/race-odf-control`, `/buoy-control`) เป็น static route เปิดได้แม้ไม่อยู่ในเมนู; ส่วน `/match_group/level-statistic`, `data-to-national-team`, `modifyreport/*`, `race-redundant`, `/device/all` → 404 เพราะ route ถูกสร้างจากเมนูของ role
- **Live/Replay track** ใช้ 4 endpoint: `app-api/match/race/getRace`, `replay2|live2/getRaceDatas`, `getRouteInfo`, `replay2/getEncryptionReplayData` (หน้า `chart_trac` ใช้ตัว `admin-api/...` ที่ต้อง login) — ตรงกับที่ `backend/app/sailfish.py` ใช้อยู่
- **POST ที่เป็นการอ่าน** (crawler บล็อกไว้ จึงไม่มี response shape): `device/all/deviceIsOnline` (สถานะออนไลน์ของอุปกรณ์ในหน้า race-control), `toolbox/ntp/getTime`, `system/captcha/get`, เว็บทางการ `/sf-front-api/api/event/list` (อนุญาตในรอบหลัง) และ `/sf-front-api/api/banner/list`
- **WebSocket ของอุปกรณ์/ทุ่น**: URL ได้จาก `GET device/all/getNettyWebsocketUrl` (เรียกในหน้า buoy-control)
- **Selector**: Element UI ให้ class คงที่ (`el-table`, `el-form-item__label`, `el-dialog__title`) แต่ class คอลัมน์ `el-table_N_column_M` เปลี่ยนตามลำดับการ render — ควรอิง `placeholder`, ข้อความปุ่ม (`button:has-text("Add")`) หรือ label ของ form-item แทน nth-of-type ยาวๆ

## 1. Frontend ทั้งหมดของ SailFish

| Frontend | URL | เทคโนโลยี | หมายเหตุ |
|---|---|---|---|
| Admin (旗鱼管理系统) | `https://www.saill.cn/sf-admin/` | Vue 2 + Element UI + vxe-table (yudao / ruoyi-vue-pro), history router base `/sf-admin/` | ระบบหลักที่ backend เราใช้ API อยู่ |
| Live/Replay track | `/sf-admin/html/race/live/open_trac.html?raceCd=…` และ `chart_trac.html` | Riot.js + protobuf.js + ECharts + xgplayer (`/cdn/sf-traj/app/sailing/appX.min.js`) | config ใน `/sf-admin/static/config.js` (`BaseUrl=/sf-admin/api`, storeKey `SF_CLOUD-`) |
| เว็บไซต์ทางการ | `https://www.saill.cn/` | Vue 2 + Element UI + avue + jQuery/Leaflet | หน้า events / race_live / product ฯลฯ |
| H5 mobile | `https://www.saill.cn/sf-cloud-h5/` | SPA | ลิงก์จากปุ่มมือถือใน admin |
| UC (SSO) | `https://www.saill.cn/uc/` | SPA | admin login รองรับ `system/uc/sso/*` |
| Race app | `https://www.saill.cn/s/raceApp` | SPA | |
| เว็บไซต์ทางการ-หลังบ้าน | `https://www.saill.cn/admin/` | — | ระบบแยก บัญชีเราไม่ได้ใช้ |

### Session / Auth ของ admin

- Login: `POST /sf-admin/api/admin-api/system/auth/login` body `{username,password}` header `tenant-id: 139` → `data.accessToken / refreshToken / expiresTime`
- ทุก request: `Authorization: Bearer <accessToken>`, `tenant-id`, `Accept-Language`
- Frontend เก็บ session ใน `localStorage`: `SF_CLOUD-ACCESS_TOKEN`, `SF_CLOUD-REFRESH_TOKEN`, `SF_CLOUD-TENANT_ID`; ภาษาใน cookie `language` (`zh-CN` | `en`)
- Response envelope: `{code: 0, msg, data}` (admin-api) / `{result: …}` (app-api live/replay)

## 2. เมนูที่บัญชีนี้เห็น (จาก `system/auth/list-menus`)

- **赛事管理** `/match_group`
  - **赛事列表** `/match_group/match` → `views/match/match/index`
  - **比赛管理** `/match_group/race` → `views/match/race/index` _(ซ่อน, เปิดจากปุ่ม)_
  - **参数配置管理** `/match_group/config` → `views/match/config/index` _(ซ่อน, เปิดจากปุ่ม)_
  - **级别分类管理** `/match_group/level-classify` → `views/match/levelClassify/index` _(ซ่อน, เปิดจากปุ่ม)_
  - **赛事-视频记录管理** `/match_group/match-video-recording` → `views/match/matchVideoRecording/index` _(ซ่อน, เปิดจากปุ่ม)_
  - **仲裁赛事** `/match_group/match-arbitrate` → `views/match/match/matcharbitrate`
  - **仲裁比赛** `/match_group/race-arbitrate` → `views/match/race/racearbitrate` _(ซ่อน, เปิดจากปุ่ม)_
  - **字幕控制** `/match_group/subtitle-control` → `views/match/subtitleControl/index` _(ซ่อน, เปิดจากปุ่ม)_
  - **赛事主屏** `/match_group/match-main-screen` → `views/match/match/mainscreen` _(ซ่อน, เปิดจากปุ่ม)_
  - **比赛控制台** `/match_group/race-control` → `views/match/race/control` _(ซ่อน, เปิดจากปุ่ม)_
  - **比赛手机控制台** `/match_group/mobile-control` → `views/match/race/mobile` _(ซ่อน, เปิดจากปุ่ม)_
  - **比赛手机控制台详情** `/match_group/mobile-info-control` → `views/match/race/mobileinfo` _(ซ่อน, เปิดจากปุ่ม)_
  - **比赛手机控制台-比赛数据** `/match_group/mobile-key-data` → `views/match/race/mobilekeydata` _(ซ่อน, เปิดจากปุ่ม)_
- **设备管理** `/device`
  - **设备列表** `/device/device` → `views/device/device/index`
  - **设备数据** `/device/devicedata`
    - **GPS数据** `/device/devicedata/device-gps-data` → `views/device/deviceGpsData/index`
- **系统管理** `/system`
  - **用户管理** `/system/user` → `views/system/user/index`

Permission ทั้งหมด 93 รายการ ดู `menu-and-permissions.json`

## 3. หน้าที่ crawl จริง + DOM selector หลัก

รายละเอียดเต็ม (ทุกปุ่ม/input/ตาราง/dialog พร้อม CSS selector) อยู่ใน `pages/<name>.json`, ภาพใน `screens/<name>.jpg` (ไม่รวมหน้า profile / system-user ที่มีข้อมูลส่วนบุคคล)

### admin

#### `login` — 旗鱼赛事系统
- URL: `/sf-admin/login` → final `https://www.saill.cn/sf-admin/login`
- ช่องค้นหา/กรอก: Tenant Name → `input[placeholder="Tenant Name"]`; Account → `input[placeholder="Account"]`; Password → `input[placeholder="Password"]`
- ปุ่ม: Sign in → `div.el-form-item__content > button.el-button.el-button--default`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`

#### `index` — Sailfish Events
- URL: `/sf-admin/index` → final `https://www.saill.cn/sf-admin/index`
- ปุ่ม: today → `button[title="This month"]`; month → `button[title="month view"]`; list → `button[title="list view"]`; Save → `div:nth-of-type(2) > div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`, `GET …/system/user/profile/get`, `GET …/system/user-calendar/page`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/system/notice/page`

#### `profile` — Sailfish Events
- URL: `/sf-admin/user/profile` → final `https://www.saill.cn/sf-admin/user/profile`
- ช่องค้นหา/กรอก: Nickname → `div.el-tab-pane:nth-of-type(1) > form.el-form > div.el-form-item.el-form-item--medium:nth-of-type(1) > div.el-form-item__content > div.el-input.el-input--medium > input.el-input__inner`; Phone No. → `div.el-tab-pane:nth-of-type(1) > form.el-form > div.el-form-item.el-form-item--medium:nth-of-type(2) > div.el-form-item__content > div.el-input.el-input--medium > input.el-input__inner`; Email → `div.el-tab-pane:nth-of-type(1) > form.el-form > div.el-form-item.el-form-item--medium:nth-of-type(3) > div.el-form-item__content > div.el-input.el-input--medium > input.el-input__inner`; Gender → `label.el-radio:nth-of-type(1) > span.el-radio__input:nth-of-type(1) > input.el-radio__original`; Gender → `label.el-radio:nth-of-type(2) > span.el-radio__input:nth-of-type(1) > input.el-radio__original`
- ปุ่ม: Save → `div.el-form-item.el-form-item--medium:nth-of-type(5) > div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Close → `div.el-form-item.el-form-item--medium:nth-of-type(5) > div.el-form-item__content > button.el-button.el-button--danger:nth-of-type(2)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/system/user/profile/get`

#### `match-list` — Sailfish Events
- URL: `/sf-admin/match_group/match` → final `https://www.saill.cn/sf-admin/match_group/match`
- ตาราง `div.el-table.el-table--fit:nth-of-type(2)` คอลัมน์: No., LOGO, Name, Start, Finish, Country, City, Venue, Actions | แถว 15 | action ในแถว: Enter, Edit, More
- ช่องค้นหา/กรอก: Name → `input[placeholder="search for event"]`; Start → `input[placeholder="search for start time"]`; Finish → `input[placeholder="search for finish time"]`; Country → `input[placeholder="search for country"]`; City → `input[placeholder="search for city"]`; Venue → `input[placeholder="search for Venue"]`; Select → `input[placeholder="Select"]`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Add → `div.el-col.el-col-1\.5:nth-of-type(1) > button.el-button.el-button--primary`; Enter → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > button.el-button.el-button--text:nth-of-type(1)`; Edit → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > button.el-button.el-button--text:nth-of-type(2)`; More → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > div.el-dropdown > button.el-button.el-button--text`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`
- Dialog จากปุ่ม **Add**: Name, Start, Finish, Country, City, Venue, Event Name, Event LOGO, Event Date, Country, City, Venue, Coordinates, Results URL, SOS Email
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/match/page`, `GET …/match/match/hasDefaultPosition`

#### `race-list` — Sailfish Events
- URL: `/sf-admin/match_group/race?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `/www.saill.cn/sf-admin/match_group/race?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- ตาราง `div.el-table.el-table--fit:nth-of-type(2)` คอลัมน์: Class, Race, Course, Status, Start Time, Finish Time, Replay, Actions | แถว 20 | action ในแถว: Start Sailing, Finish Sailing, Report, Edit, More
- ช่องค้นหา/กรอก: Class → `div.el-form-item.el-form-item--small:nth-of-type(1) > div.el-form-item__content > div.el-select.el-select--small > div.el-select__tags:nth-of-type(1) > input.el-select__input`; Class → `input[placeholder="Class(multiple selection)"]`; Race → `input[placeholder="Race"]`; Status → `div.el-form-item.el-form-item--small:nth-of-type(3) > div.el-form-item__content > div.el-select.el-select--small > div.el-select__tags:nth-of-type(1) > input.el-select__input`; Status → `input[placeholder="Status(multiple selection)"]`; Replay → `input[placeholder="Replay"]`; Start → `input[placeholder="Start Date"]`; Select → `input[placeholder="Select"]`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Add → `div.el-col.el-col-1\.5:nth-of-type(1) > button.el-button.el-button--primary`; Edit Team Info → `div.el-col.el-col-1\.5:nth-of-type(4) > button.el-button.el-button--primary`; Export Device Allocation Table → `div.el-col.el-col-1\.5:nth-of-type(6) > button.el-button.el-button--warning`; R1 → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_7.el-table__cell:nth-of-type(3) > div.el-tooltip > div.el-dropdown > span.el-dropdown-selfdefine`; Start Sailing → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > div > button.el-button.el-button--text:nth-of-type(1)`; Edit → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > div > button.el-button.el-button--text:nth-of-type(3)`; More → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > div > div.el-dropdown:nth-of-type(2) > button.el-button.el-button--text`; R10 → `tr.el-table__row:nth-of-type(2) > td.el-table_2_column_7.el-table__cell:nth-of-type(3) > div.el-tooltip > div.el-dropdown > span.el-dropdown-selfdefine`; Report → `tr.el-table__row:nth-of-type(2) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > div > div.el-dropdown:nth-of-type(1) > button.el-button.el-button--text`; R11 → `tr.el-table__row:nth-of-type(3) > td.el-table_2_column_7.el-table__cell:nth-of-type(3) > div.el-tooltip > div.el-dropdown > span.el-dropdown-selfdefine`; R9 → `tr.el-table__row:nth-of-type(7) > td.el-table_2_column_7.el-table__cell:nth-of-type(3) > div.el-tooltip > div.el-dropdown > span.el-dropdown-selfdefine`; R8 → `tr.el-table__row:nth-of-type(12) > td.el-table_2_column_7.el-table__cell:nth-of-type(3) > div.el-tooltip > div.el-dropdown > span.el-dropdown-selfdefine`; R7 → `tr.el-table__row:nth-of-type(18) > td.el-table_2_column_7.el-table__cell:nth-of-type(3) > div.el-tooltip > div.el-dropdown > span.el-dropdown-selfdefine`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`
- Dialog จากปุ่ม **Add**: Class, Race, Status, Replay, Start, Class, Race Name, Group Name, Mode, Visibility, Configuration, Work ship count
- API ที่หน้านี้เรียก: `GET …/match/match/page`, `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/match/match/get`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/race/raceNameAndGroupList`, `GET …/match/race/page`, `GET …/match/match-device-pool/page`, `GET …/match/match-level/page`, `GET …/match/race-kernel-log/getRacePollingInfo`

#### `config` — Sailfish Events
- URL: `/sf-admin/match_group/config` → final `https://www.saill.cn/sf-admin/match_group/config`
- ตาราง `div.el-table.el-table--fit:nth-of-type(2)` คอลัมน์: 主键, 设定编号, 设定名称, 分类, 内容, 备注, 创建时间, 操作 | แถว 9 | action ในแถว: 修改, 删除
- ช่องค้นหา/กรอก: 设定编号 → `input[placeholder="请输入设定编号"]`; 设定名称 → `input[placeholder="请输入设定名称"]`; 分类 → `input[placeholder="请选择分类"]`; 内容 → `input[placeholder="请输入内容"]`; 备注 → `input[placeholder="请输入备注"]`; 创建时间 → `input[placeholder="开始日期"]`; 创建时间 → `input[placeholder="结束日期"]`; Select → `input[placeholder="Select"]`
- ปุ่ม: 搜索 → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; 重置 → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; 新增 → `div.el-col.el-col-1\.5:nth-of-type(1) > button.el-button.el-button--primary`; 删除 → `button.el-button.el-button--danger`; 导出 → `button.el-button.el-button--warning`; 修改 → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_13.el-table__cell:nth-of-type(9) > div > button.el-button.el-button--text:nth-of-type(1)`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- Dialog จากปุ่ม **新增**: 设定编号, 设定名称, 分类, 内容, 备注, 创建时间, 设定编号, 设定名称, 分类, 内容, 备注
- API ที่หน้านี้เรียก: `GET …/match/race/raceNameAndGroupList`, `GET …/match/match/get`, `GET …/match/race/page`, `GET …/match/match-level/page`, `GET …/match/race-kernel-log/getRacePollingInfo`, `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/notify-message/get-unread-count`, `GET …/system/uc/sso/getVisibleApps`, `GET …/match/config/page`

#### `level-classify` — Sailfish Events
- URL: `/sf-admin/match_group/level-classify` → final `https://www.saill.cn/sf-admin/match_group/level-classify`
- ตาราง `div.el-table.el-table--fit:nth-of-type(2)` คอลัมน์: 主键, 级别分类cd, 级别分类名称, 级别分类logo, 船只类型编号(2d), 创建时间, 操作 | แถว 15 | action ในแถว: 
- ช่องค้นหา/กรอก: 级别分类名称 → `input[placeholder="请输入级别分类名称"]`; 船只类型编号(2d) → `input[placeholder="请输入船只类型编号(2d)"]`; 创建时间 → `input[placeholder="开始日期"]`; 创建时间 → `input[placeholder="结束日期"]`; Select → `input[placeholder="Select"]`
- ปุ่ม: 搜索 → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; 重置 → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/level-classify/page`

#### `match-video-recording` — Sailfish Events
- URL: `/sf-admin/match_group/match-video-recording?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `admin/match_group/match-video-recording?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- ตาราง `div.vxe-table.vxe-table--render-default:nth-of-type(3)` คอลัมน์: No., Class, FileName, ShotTime, Duration, File size(MB), Phone model, Upload, Location, GPS diff, Controls | แถว 0 | action ในแถว: 
- ช่องค้นหา/กรอก: Class → `input[placeholder="Please select class"]`; Race → `input[placeholder="Please select race"]`; FileName → `input[placeholder="Please enter file name"]`; ShotTime → `input[placeholder="Start time"]`; ShotTime → `input[placeholder="End time"]`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Batch del → `button.el-button.el-button--danger`; Set decision distance（Currently as 200m） → `button.el-button.el-button--success`; Manually upload video → `div.el-col.el-col-1\.5:nth-of-type(3) > button.el-button.el-button--primary`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/match-video-recording/page`, `GET …/match/match-level/levelList`

#### `match-arbitrate` — Sailfish Events
- URL: `/sf-admin/match_group/match-arbitrate` → final `https://www.saill.cn/sf-admin/match_group/match-arbitrate`
- ตาราง `div.el-table.el-table--fit:nth-of-type(2)` คอลัมน์: Event Name, Start, Finish, Country, City, Actions | แถว 0 | action ในแถว: 
- ช่องค้นหา/กรอก: Event Name → `input[placeholder="search for event"]`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Save → `div > div > div > button.el-button.el-button--primary:nth-of-type(1)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/match-user/match-page`

#### `race-arbitrate` — Sailfish Events
- URL: `/sf-admin/match_group/race-arbitrate?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `.cn/sf-admin/match_group/race-arbitrate?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- API ที่หน้านี้เรียก: `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`

#### `subtitle-control` — Sailfish Events
- URL: `/sf-admin/match_group/subtitle-control?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `https://www.saill.cn/sf-admin/`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`

#### `match-main-screen` — Sailfish Events
- URL: `/sf-admin/match_group/match-main-screen?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `/sf-admin/match_group/match-main-screen?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- ปุ่ม: Save → `div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/match/match/get`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`

#### `race-control` — Optimist R10
- URL: `/sf-admin/match_group/race-control?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- ตาราง `div.el-col.el-col-14:nth-of-type(1) > div.el-row:nth-of-type(2) > div.vxe-table.vxe-table--render-default` คอลัมน์: Team, Sail Number, Target Mark, Device, Online, Actions | แถว 55 | action ในแถว: 
- ตาราง `div.el-col.el-col-10:nth-of-type(2) > div > div.el-row:nth-of-type(2) > div.vxe-table.vxe-table--render-default` คอลัมน์: Mark Name, Rounding Direction, Status, Device, Online | แถว 7 | action ในแถว: 
- ปุ่ม: Start Sailing → `div.el-col.el-col-12:nth-of-type(1) > button.el-button.el-button--primary:nth-of-type(1)`; Race Info → `button.el-button.el-button--success:nth-of-type(2)`; Abandon(General Recall) → `button.el-button.el-button--info`; Target Mark → `div.el-col.el-col-12:nth-of-type(2) > button.el-button.el-button--primary:nth-of-type(1)`; Lock All Team Rankings → `button.el-button.el-button--warning:nth-of-type(2)`; Copy info of offline teams → `button.el-button.el-button--success:nth-of-type(3)`; Common Command → `div.el-col.el-col-9:nth-of-type(3) > div > div:nth-of-type(1) > div.el-button-group > div.el-dropdown > button.el-button.el-button--success`; More → `tr.vxe-body--row:nth-of-type(1) > td.vxe-table--column.vxe-body--column:nth-of-type(7) > div.vxe-cell > div.vxe-cell--wrapper.vxe-body-cell--wrapper > div.el-dropdown > button.el-button.el-button--text`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/race/get`, `GET …/match/race-trac-ext/get`, `GET …/match/race/page`, `GET …/match/race-team/list`, `GET …/match/race-work-ship/page`, `GET …/match/race-searoute/page`, `GET …/match/race-wind-instrument/page`, `GET …/match/race-team/team-runtime-list`

#### `mobile-control` — Sailfish Events
- URL: `/sf-admin/match_group/mobile-control?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `.cn/sf-admin/match_group/mobile-control?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- ตาราง `div.vxe-table.vxe-table--render-default:nth-of-type(2)` คอลัมน์: 名称, 轮次, 航线, 比赛状态, 1标|冲线时间, 航线名称, 操作 | แถว 1 | action ในแถว: 
- ช่องค้นหา/กรอก: 请输入搜索条件 → `input[placeholder="请输入搜索条件"]`
- ปุ่ม: 刷新 → `div.el-col.el-col-1\.5:nth-of-type(1) > button.el-button.el-button--default`; 比赛预备 → `button.el-button.el-button--success`; 比赛数据 → `button.el-button.el-button--warning`; Save → `div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/race/open/getRaceList`, `GET …/match/race/open/getMatch`, `GET …/match/race/open/getMatchSearoutePage`

#### `mobile-info-control` — Sailfish Events
- URL: `/sf-admin/match_group/mobile-info-control?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- ช่องค้นหา/กรอก: 请选择航线 → `input[placeholder="请选择航线"]`
- ปุ่ม: 返回列表 → `button.el-button.el-button--default:nth-of-type(1)`; 刷新 → `div.el-col.el-col-24 > button.el-button.el-button--default:nth-of-type(2)`; 本轮结束 → `button.el-button.el-button--info`; Save → `div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/race/open/getRace`, `GET …/match/race/open/getMatchSearoutePage`

#### `mobile-key-data` — Sailfish Events
- URL: `/sf-admin/match_group/mobile-key-data?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- ตาราง `div.vxe-table.vxe-table--render-default` คอลัมน์: 队伍, 帆号, 起航时间, 晚航时间, 1标时间, 冲线时间 | แถว 0 | action ในแถว: 
- ปุ่ม: 返回 → `button.el-button.el-button--default:nth-of-type(1)`; 刷新 → `div.el-col.el-col-24 > button.el-button.el-button--default:nth-of-type(2)`; Save → `div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/notify-message/get-unread-count`, `GET …/match/race/open/pageKeyData`

#### `level-statistic` — Sailfish Events
- URL: `/sf-admin/match_group/level-statistic?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `https://www.saill.cn/sf-admin/404?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`

#### `data-to-national-team` — Sailfish Events
- URL: `/sf-admin/match_group/data-to-national-team?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `https://www.saill.cn/sf-admin/404?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`

#### `modifyreport-leg` — Sailfish Events
- URL: `/sf-admin/match_group/modifyreport/leg?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`

#### `modifyreport-start` — Sailfish Events
- URL: `/sf-admin/match_group/modifyreport/start?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/get-permission-info`, `GET …/system/auth/list-menus`

#### `race-redundant` — Sailfish Events
- URL: `/sf-admin/match_group/race-redundant` → final `https://www.saill.cn/sf-admin/404`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`

#### `device-list` — Sailfish Events
- URL: `/sf-admin/device/device` → final `https://www.saill.cn/sf-admin/device/device`
- ตาราง `div.vxe-table.vxe-table--render-default:nth-of-type(3)` คอลัมน์: Device, Device Name, Online status, Battery, Latest gps time, Type, Hardware No., Actions | แถว 0 | action ในแถว: 
- ช่องค้นหา/กรอก: Match → `div.el-form-item.el-form-item--small:nth-of-type(1) > div.el-form-item__content > div.el-select.el-select--small > div.el-input.el-input--small:nth-of-type(1) > input.el-input__inner`; Device → `div.el-form-item.el-form-item--small:nth-of-type(2) > div.el-form-item__content > div.el-input.el-input--small > input.el-input__inner`; Device Name → `div.el-form-item.el-form-item--small:nth-of-type(3) > div.el-form-item__content > div.el-input.el-input--small > input.el-input__inner`; Type → `div.el-form-item.el-form-item--small:nth-of-type(4) > div.el-form-item__content > div.el-select.el-select--small > div.el-input.el-input--small:nth-of-type(1) > input.el-input__inner`; Hardware No. → `div.el-form-item.el-form-item--small:nth-of-type(5) > div.el-form-item__content > div.el-input.el-input--small > input.el-input__inner`; ICCID → `div.el-form-item.el-form-item--small:nth-of-type(6) > div.el-form-item__content > div.el-input.el-input--small > input.el-input__inner`; Version → `div.el-form-item.el-form-item--small:nth-of-type(7) > div.el-form-item__content > div.el-input.el-input--small > input.el-input__inner`; Online status → `div.el-form-item.el-form-item--small:nth-of-type(8) > div.el-form-item__content > div.el-select.el-select--small > div.el-input.el-input--small:nth-of-type(1) > input.el-input__inner`; Battery → `div.el-col.el-col-11:nth-of-type(1) > div.el-input.el-input--small > input.el-input__inner`; Battery → `div.el-col.el-col-11:nth-of-type(3) > div.el-input.el-input--small > input.el-input__inner`; Select → `input[placeholder="Select"]`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Simple Mode → `div.el-col.el-col-1\.5:nth-of-type(1) > button.el-button.el-button--default`; Del → `button.el-button.el-button--danger`; Export → `button.el-button.el-button--warning`; Common Command → `div.el-dropdown > button.el-button.el-button--success`; Copy → `div.el-col.el-col-1\.5:nth-of-type(6) > button.el-button.el-button--success`; Save → `div > div > div > button.el-button.el-button--primary:nth-of-type(1)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/notify-message/get-unread-count`, `GET …/system/uc/sso/getVisibleApps`, `GET …/match/match/page`

#### `device-gps-data` — Sailfish Events
- URL: `/sf-admin/device/devicedata/device-gps-data` → final `https://www.saill.cn/sf-admin/device/devicedata/device-gps-data`
- ตาราง `div.vxe-table.vxe-table--render-default:nth-of-type(2)` คอลัมน์: Device, Time, Latitude, Longitude, Altitude, SOG, COG, UTC Time, Battery, SOS, Accuracy, Record Date, Type, Actions | แถว 0 | action ในแถว: 
- ช่องค้นหา/กรอก: Device → `div.el-form-item.el-form-item--small:nth-of-type(1) > div.el-form-item__content > div.el-input.el-input--small > input.el-input__inner`; Start time → `div.el-form-item.el-form-item--small:nth-of-type(2) > div.el-form-item__content > div.el-date-editor.el-input > input.el-input__inner`; End time → `div.el-form-item.el-form-item--small:nth-of-type(3) > div.el-form-item__content > div.el-date-editor.el-input > input.el-input__inner`; Status → `div.el-select.el-select--small > div.el-input.el-input--small:nth-of-type(1) > input.el-input__inner`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Cancel → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Save → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div:nth-of-type(2) > div > div > div > button.el-button.el-button--default:nth-of-type(2)`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/notify-message/get-unread-count`, `GET …/system/uc/sso/getVisibleApps`

#### `device-all` — Sailfish Events
- URL: `/sf-admin/device/all` → final `https://www.saill.cn/sf-admin/404`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`

#### `system-user` — Sailfish Events
- URL: `/sf-admin/system/user` → final `https://www.saill.cn/sf-admin/system/user`
- ตาราง `div.el-table.el-table--fit:nth-of-type(2)` คอลัมน์: User ID, User Name, Nickname, Department, Phone No., State, Creation Time, Operate | แถว 2 | action ในแถว: Update, More
- ช่องค้นหา/กรอก: Please enter the department name → `input[placeholder="Please enter the department name"]`; User Name → `input[placeholder="Please enter the user name"]`; Phone No. → `input[placeholder="Please enter your phone number"]`; State → `input[placeholder="User status"]`; Creation Time → `input[placeholder="Start"]`; Creation Time → `input[placeholder="Finish"]`; Select → `input[placeholder="Select"]`
- ปุ่ม: Search → `div.el-form-item__content > button.el-button.el-button--primary:nth-of-type(1)`; Reset → `div.el-form-item__content > button.el-button.el-button--default:nth-of-type(2)`; Add → `div.el-col.el-col-1\.5:nth-of-type(1) > button.el-button.el-button--primary`; Import → `button.el-button.el-button--info`; Export → `button.el-button.el-button--warning`; Update → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_12.el-table__cell:nth-of-type(8) > div > button.el-button.el-button--text`; More → `tr.el-table__row:nth-of-type(1) > td.el-table_2_column_12.el-table__cell:nth-of-type(8) > div > div.el-dropdown > button.el-button.el-button--text`; Save → `div:nth-of-type(2) > div:nth-of-type(2) > div > div > div > button.el-button.el-button--primary:nth-of-type(1)`
- Dialog จากปุ่ม **Add**: User Name, Phone No., State, Creation Time, Nickname, Department, Phone No., Email, User Name, Password, User Gender, Post, Notes
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/system/notify-message/get-unread-count`, `GET …/system/post/list-all-simple`, `GET …/system/dept/list-all-simple`, `GET …/system/uc/sso/getVisibleApps`, `GET …/system/user/page`

#### `race-control-top` — Optimist R10
- URL: `/sf-admin/race-control?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- ตาราง `div.el-col.el-col-14:nth-of-type(1) > div.el-row:nth-of-type(2) > div.vxe-table.vxe-table--render-default` คอลัมน์: Team, Sail Number, Target Mark, Device, Online, Actions | แถว 55 | action ในแถว: 
- ตาราง `div.el-col.el-col-10:nth-of-type(2) > div > div.el-row:nth-of-type(2) > div.vxe-table.vxe-table--render-default` คอลัมน์: Mark Name, Rounding Direction, Status, Device, Online | แถว 7 | action ในแถว: 
- ปุ่ม: Start Sailing → `div.el-col.el-col-12:nth-of-type(1) > button.el-button.el-button--primary:nth-of-type(1)`; Race Info → `button.el-button.el-button--success:nth-of-type(2)`; Abandon(General Recall) → `button.el-button.el-button--info`; Target Mark → `div.el-col.el-col-12:nth-of-type(2) > button.el-button.el-button--primary:nth-of-type(1)`; Lock All Team Rankings → `button.el-button.el-button--warning:nth-of-type(2)`; Copy info of offline teams → `button.el-button.el-button--success:nth-of-type(3)`; Common Command → `div.el-col.el-col-9:nth-of-type(3) > div > div:nth-of-type(1) > div.el-button-group > div.el-dropdown > button.el-button.el-button--success`; More → `tr.vxe-body--row:nth-of-type(1) > td.vxe-table--column.vxe-body--column:nth-of-type(7) > div.vxe-cell > div.vxe-cell--wrapper.vxe-body-cell--wrapper > div.el-dropdown > button.el-button.el-button--text`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/match/race/get`, `GET …/match/race-trac-ext/get`, `GET …/match/race/page`, `GET …/match/race-work-ship/page`, `GET …/match/race-team/list`, `GET …/match/race-searoute/page`, `GET …/match/race-wind-instrument/page`, `GET …/match/race-team/team-runtime-list`

#### `race-live-control` — Sailfish Events
- URL: `/sf-admin/race-live-control?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- ปุ่ม: Refresh → `div:nth-of-type(2) > button.el-button.el-button--primary`; Start Sailing → `div:nth-of-type(4) > button.el-button.el-button--text:nth-of-type(1)`; Edit → `button.el-button.el-button--text:nth-of-type(4)`; More → `div.el-dropdown > button.el-button.el-button--text`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/match/race/page`, `GET …/match/race-kernel-log/getRacePollingInfo`

#### `race-odf-control` — Optimist R10
- URL: `/sf-admin/race-odf-control?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1` → final `da9a3&matchCd=0d378d50d1e2449ba9131114d2b77bb6&raceName=x&rounds=R1&formalFlag=1`
- ตาราง `div.el-col.el-col-24:nth-of-type(1) > div.el-row:nth-of-type(2) > div.vxe-table.vxe-table--render-default` คอลัมน์: No., Team, Sail Number, Device, Online, 航段1, 航段2, 航段3, 航段4, Actions | แถว 55 | action ในแถว: 
- ตาราง `div.el-col.el-col-24:nth-of-type(2) > div > div.el-row:nth-of-type(2) > div.vxe-table.vxe-table--render-default` คอลัมน์: Mark Name, Rounding Direction, Status, Device, Online | แถว 7 | action ในแถว: 
- ช่องค้นหา/กรอก: Select → `div.el-select.el-select--medium:nth-of-type(1) > div.el-input.el-input--medium:nth-of-type(1) > input.el-input__inner`; Select → `div.el-select.el-select--medium:nth-of-type(2) > div.el-input.el-input--medium:nth-of-type(1) > input.el-input__inner`; Select → `div.el-select.el-select--medium:nth-of-type(3) > div.el-input.el-input--medium:nth-of-type(1) > input.el-input__inner`
- ปุ่ม: ODF数据 → `button.el-button.el-button--danger:nth-of-type(1)`; 重新生成ODF数据 → `button.el-button.el-button--danger:nth-of-type(2)`; Start Sailing → `div.el-col.el-col-12:nth-of-type(1) > button.el-button.el-button--primary:nth-of-type(1)`; Race Info → `button.el-button.el-button--success:nth-of-type(2)`; Common Command → `div.el-col.el-col-12:nth-of-type(2) > div > div:nth-of-type(1) > div.el-button-group > div.el-dropdown > button.el-button.el-button--success`; More → `tr.vxe-body--row:nth-of-type(1) > td.vxe-table--column.vxe-body--column:nth-of-type(11) > div.vxe-cell > div.vxe-cell--wrapper.vxe-body-cell--wrapper > div.el-dropdown > button.el-button.el-button--text`; 数据 → `div.vxe-cell--wrapper.vxe-body-cell--wrapper > button.el-button.el-button--text`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/match/race/get`, `GET …/match/race-searoute/page`, `GET …/match/race-team/list`, `GET …/match/race/page`, `GET …/match/race-wind-instrument/page`, `GET …/match/match-level/page`, `GET …/match/race-report/pageLeg`

#### `buoy-control` — Sailfish Events
- URL: `/sf-admin/buoy-control?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `ps://www.saill.cn/sf-admin/buoy-control?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- ปุ่ม: Manual → `span.el-dropdown-link.el-dropdown-selfdefine`; 前 → `button.el-button.el-button--default:nth-of-type(1)`; 后 → `div:nth-of-type(1) > div:nth-of-type(3) > button.el-button.el-button--default:nth-of-type(2)`; 左 → `button.el-button.el-button--default:nth-of-type(3)`; 右 → `button.el-button.el-button--default:nth-of-type(4)`; 停 → `button.el-button.el-button--danger:nth-of-type(5)`; × → `a[aria-label="Close popup"]`; + → `a[aria-label="Zoom in"]`; − → `a[aria-label="Zoom out"]`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/system/auth/get-permission-info`, `GET …/system/dict-data/list-all-simple`, `GET …/system/auth/list-menus`, `GET …/device/all/getNettyWebsocketUrl`

#### `customer-match-list` — Sailfish Events
- URL: `/sf-admin/customer-match-list` → final `https://www.saill.cn/sf-admin/customer-match-list`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/match/customer-match/open/match-list`, `GET …/match/customer/open/get-customer`

#### `customer-report-list` — Sailfish Events
- URL: `/sf-admin/customer-report-list?matchCd=0d378d50d1e2449ba9131114d2b77bb6` → final `.saill.cn/sf-admin/customer-report-list?matchCd=0d378d50d1e2449ba9131114d2b77bb6`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `GET …/match/race/open/getMatch`, `GET …/match/customer-match/open/race-list`, `GET …/match/customer/open/get-customer`

#### `ntp-server` — Sailfish Events
- URL: `/sf-admin/ntp-server` → final `https://www.saill.cn/sf-admin/ntp-server`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`

**Write requests ที่ถูกบล็อกระหว่าง crawl** (พิสูจน์ว่าไม่มีการแก้ข้อมูล): POST /sf-admin/api/admin-api/device/all/deviceIsOnline, POST /sf-admin/api/admin-api/system/captcha/get, POST /sf-admin/api/admin-api/toolbox/ntp/getTime

### public

#### `pub-home` — 旗鱼体育 - 水上运动传播专家
- URL: `https://www.saill.cn/` → final `https://www.saill.cn/#/events-en`
- ช่องค้นหา/กรอก: Please enter search keywords... → `input[placeholder="Please enter search keywords..."]`; Enter email... → `input[placeholder="Enter email..."]`
- ปุ่ม: 英文 → `#dropdownLanguage`; Download App → `span.app-download.app-download--desktop > span > button.app-download-trigger.el-popover__reference`; Search → `div > div:nth-of-type(2) > div > button`; SailFish → `div > div:nth-of-type(2) > button`
- API ที่หน้านี้เรียก: `GET …/system/uc/sso/check-login-state`, `POST /sf-front-api/api/event/list`

#### `pub-events` — 旗鱼体育 - 水上运动传播专家
- URL: `https://www.saill.cn/#/events-en` → final `https://www.saill.cn/#/events-en`
- ช่องค้นหา/กรอก: Please enter search keywords... → `input[placeholder="Please enter search keywords..."]`; Enter email... → `input[placeholder="Enter email..."]`
- ปุ่ม: 英文 → `#dropdownLanguage`; Download App → `span.app-download.app-download--desktop > span > button.app-download-trigger.el-popover__reference`; Search → `div > div:nth-of-type(2) > div > button`; SailFish → `div > div:nth-of-type(2) > button`
- API ที่หน้านี้เรียก: `POST /sf-front-api/api/event/list`

#### `pub-race-live` — 旗鱼体育 - 水上运动传播专家
- URL: `https://www.saill.cn/#/race_live` → final `https://www.saill.cn/#/race_live`
- ช่องค้นหา/กรอก: Enter email... → `input[placeholder="Enter email..."]`
- ปุ่ม: 英文 → `#dropdownLanguage`; Download App → `span.app-download.app-download--desktop > span > button.app-download-trigger.el-popover__reference`

#### `pub-path-tracking` — 旗鱼体育 - 水上运动传播专家
- URL: `https://www.saill.cn/#/path_tracking` → final `https://www.saill.cn/#/path_tracking`
- ช่องค้นหา/กรอก: Enter email... → `input[placeholder="Enter email..."]`
- ปุ่ม: 英文 → `#dropdownLanguage`; Download App → `span.app-download.app-download--desktop > span > button.app-download-trigger.el-popover__reference`

#### `pub-videos` — 旗鱼体育 - 水上运动传播专家
- URL: `https://www.saill.cn/#/videos-en` → final `https://www.saill.cn/#/videos-en`
- ช่องค้นหา/กรอก: Enter email... → `input[placeholder="Enter email..."]`
- ปุ่ม: 英文 → `#dropdownLanguage`; Download App → `span.app-download.app-download--desktop > span > button.app-download-trigger.el-popover__reference`; To know more! → `section:nth-of-type(2) > div > div > div:nth-of-type(2) > button`; SailFish → `section:nth-of-type(3) > div > div > div:nth-of-type(2) > button`
- API ที่หน้านี้เรียก: `GET /api/v1/playUrl`

#### `trac-open-replay` — Optimist R10 - SAILFISH SPORTS
- URL: `/sf-admin/html/race/live/open_trac.html?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&replayFlag=true` → final `race/live/open_trac.html?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&replayFlag=true`
- ช่องค้นหา/กรอก: Filter → `#teamFilter`
- ปุ่ม: + → `a[aria-label="Zoom in"]`; − → `a[aria-label="Zoom out"]`
- API ที่หน้านี้เรียก: `GET /sf-admin/api/app-api/match/race/getRace`, `GET /sf-admin/api/app-api/match/race/replay2/getRaceDatas`, `GET /sf-admin/api/app-api/match/race/getRouteInfo`, `GET /sf-admin/api/app-api/match/race/replay2/getEncryptionReplayData`

#### `trac-chart-replay` — Optimist R10 - SAILFISH SPORTS
- URL: `/sf-admin/html/race/live/chart_trac.html?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&replayFlag=true` → final `html?raceCd=b0b4eb68c4e948a8889b46d1c38da9a3&replayFlag=true#19/7.80965/98.29044`
- ช่องค้นหา/กรอก: Filter → `#teamFilter`
- ปุ่ม: ? → `div:nth-of-type(2) > div:nth-of-type(1) > div:nth-of-type(2) > div:nth-of-type(4) > div > a`; + → `a[aria-label="Zoom in"]`; − → `a[aria-label="Zoom out"]`
- API ที่หน้านี้เรียก: `GET …/match/race/get`, `GET …/match/race/replay2/getRaceDatas`, `GET /sf-admin/api/app-api/match/race/getRouteInfo`, `GET …/match/race/replay2/getEncryptionReplayData`

#### `h5-home` — 登 录
- URL: `https://www.saill.cn/sf-cloud-h5/` → final `https://www.saill.cn/sf-cloud-h5/#/`

#### `uc-home` — Sailfish UserCenter
- URL: `https://www.saill.cn/uc/` → final `https://www.saill.cn/uc/login`
- ช่องค้นหา/กรอก: Email → `input[placeholder="Email"]`; Verification Code → `form.el-form.el-form--default > div.el-form-item.el-form-item--label-right:nth-of-type(2) > div.el-form-item__content > div.el-input.el-input--large > div.el-input__wrapper:nth-of-type(1) > input.el-input__inner`
- ปุ่ม: English → `span.el-tooltip__trigger`; Send Code → `form.el-form.el-form--default > div.el-form-item.el-form-item--label-right:nth-of-type(2) > div.el-form-item__content > div.el-input.el-input--large > div.el-input-group__append:nth-of-type(2) > button.el-button`; Sign In / Sign Up → `div.el-tab-pane:nth-of-type(1) > form.el-form.el-form--default > button.el-button.el-button--primary`

#### `race-app` — 
- URL: `https://www.saill.cn/s/raceApp` → final `https://www.saill.cn/s/raceApp`

**Write requests ที่ถูกบล็อกระหว่าง crawl** (พิสูจน์ว่าไม่มีการแก้ข้อมูล): POST /uc/uc-api/api/auth/refresh

## 4. Backend API catalog

รวม 671 endpoint (static จาก bundle ของ admin + ที่สังเกตได้ตอน crawl) — รายละเอียด method / view ที่ใช้ / response shape ใน `api-catalog.json`

| กลุ่ม | จำนวน | ตัวอย่าง |
|---|---|---|
| `match` | 216 | `/match/config/create`, `/match/config/delete`, `/match/config/export-excel`, `/match/config/get` |
| `system` | 182 | `/system/area/get-by-ip`, `/system/area/tree`, `/system/auth/get-permission-info`, `/system/auth/list-menus` |
| `device` | 132 | `/device/all-group/create`, `/device/all-group/delete`, `/device/all-group/export-excel`, `/device/all-group/get` |
| `infra` | 82 | `/infra/android-app-logs/delete`, `/infra/android-app-logs/page`, `/infra/api-access-log/export-excel`, `/infra/api-access-log/page` |
| `ocean` | 16 | `/ocean/chat-group/create`, `/ocean/chat-group/delete`, `/ocean/chat-group/export-excel`, `/ocean/chat-group/get` |
| `app` | 14 | `/app/event/auto-sync`, `/app/event/delete`, `/app/event/get`, `/app/event/page` |
| `toolbox` | 13 | `/toolbox/judgeVideo/getSteamList`, `/toolbox/ntp/getTime`, `/toolbox/qiniuYunApi/cancelDelete`, `/toolbox/qiniuYunApi/deleteAfterDays` |
| `sf-admin` | 9 | `/sf-admin/api/admin/applications`, `/sf-admin/api/app-api/match/race/getRace`, `/sf-admin/api/app-api/match/race/getRouteInfo`, `/sf-admin/api/app-api/match/race/replay2/getEncryptionReplayData` |
| `odf` | 4 | `/odf/report-leg/deleteOdfInfo`, `/odf/report-leg/getOdfInfo`, `/odf/report-leg/getOdfInfoKeyList`, `/odf/report-leg/setOdfInfo` |
| `api` | 1 | `/api/v1/playUrl` |
| `datacenter` | 1 | `/datacenter/leg-dictionary/group-list` |
| `sf-front-api` | 1 | `/sf-front-api/api/event/list` |

### Endpoint ที่ backend เราใช้อยู่แล้ว (`backend/app/sailfish.py`)

- `system/auth/login` — พบใน catalog
- `match/match/page` — พบใน catalog
- `match/race/open/getRaceList` — พบใน catalog
- `match/race/get` — พบใน catalog
- `/app-api/match/race/getRace` — พบใน catalog
- `/app-api/match/race/live2/getRaceDatas` — ไม่พบใน admin bundle (อยู่ฝั่ง track page / app-api)
- `/app-api/match/race/replay2/getRaceDatas` — พบใน catalog
- `/app-api/match/race/replay2/getEncryptionReplayData` — พบใน catalog

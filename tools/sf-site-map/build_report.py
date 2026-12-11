"""Assemble crawl + static analysis into sailfish-site-map/ (JSON + Thai markdown report)."""
import json, os, sys, shutil, collections
SRC, DST = sys.argv[1], sys.argv[2]
os.makedirs(f'{DST}/pages', exist_ok=True)
perm = json.load(open(f'{SRC}/get-permission-info.json'))['data']
menus = json.load(open(f'{SRC}/list-menus.json'))['data']
static = json.load(open(f'{SRC}/static.json'))
crawls = {}
for mode in ('admin', 'public'):
    for fn in (f'{SRC}/out/crawl-{mode}.json', f'{SRC}/out/crawl-{mode}.partial.json'):
        if os.path.exists(fn): crawls[mode] = json.load(open(fn)); break
if os.path.exists(f'{SRC}/out/crawl-public2.json') and 'public' in crawls:
    p2 = {p['name']: p for p in json.load(open(f'{SRC}/out/crawl-public2.json'))['pages'] if 'error' not in p}
    crawls['public']['pages'] = [p2.get(p['name'], p) for p in crawls['public']['pages']]
    crawls['public']['blocked_writes'] = [b for b in crawls['public']['blocked_writes'] if b['page'] not in p2]
# admin2 = targeted re-crawl (dialog capture fixed); its pages replace same-named admin pages
if os.path.exists(f'{SRC}/out/crawl-admin2.json') and 'admin' in crawls:
    a2 = json.load(open(f'{SRC}/out/crawl-admin2.json'))
    by = {p['name']: p for p in a2['pages'] if 'error' not in p}
    crawls['admin']['pages'] = [by.get(p['name'], p) for p in crawls['admin']['pages']]
    crawls['admin']['blocked_writes'] += a2.get('blocked_writes', [])

def strip_menu(ms, parent=''):
    out = []
    for m in ms:
        full = m['path'] if m['path'].startswith('/') else parent.rstrip('/') + '/' + m['path']
        out.append({'id': m['id'], 'name_zh': m['name'], 'route': full, 'component': m.get('component'),
                    'visible_in_sidebar': m.get('visible'), 'children': strip_menu(m.get('children') or [], full)})
    return out
tree = strip_menu(menus)
json.dump({'menus': tree, 'roles': perm.get('roles'), 'permissions': sorted(p for p in perm['permissions'] if p)},
          open(f'{DST}/menu-and-permissions.json', 'w'), ensure_ascii=False, indent=1)

# API catalog: static (all endpoints compiled into the admin bundle) + runtime observations
api = {}
PREFIX = '/sf-admin/api/admin-api'
for u, d in static['apis'].items():
    key = u if u.startswith('/sf-admin') else PREFIX + u.split('?')[0]
    api.setdefault(key, {'methods': set(), 'views': set(), 'observed': []})
    api[key]['methods'] |= set(d['methods']); api[key]['views'] |= {f for f in d['files'] if f.startswith('view-')}
for mode, c in crawls.items():
    for p in c['pages']:
        for call in p.get('api_calls', []):
            a = api.setdefault(call['path'], {'methods': set(), 'views': set(), 'observed': []})
            a['methods'].add(call['method'].lower())
            if len(a['observed']) < 3:
                a['observed'].append({'page': p['name'], 'status': call['status'], 'code': call.get('code'),
                                      'query_keys': call['query_keys'], 'response_shape': call.get('shape')})
catalog = {k: {'methods': sorted(v['methods']), 'used_in_views': sorted(v['views']), 'observed': v['observed']} for k, v in sorted(api.items())}
json.dump(catalog, open(f'{DST}/api-catalog.json', 'w'), ensure_ascii=False, indent=1)
json.dump(static['views'], open(f'{DST}/admin-views-static.json', 'w'), ensure_ascii=False, indent=1)

PRIVATE_SCREENS = ('profile', 'system-user')  # show people's names/phones/emails: kept out of the repo
def scrub(o):
    # an input's innerText/value is what is typed in it (profile name, phone...) - keep only its placeholder/label
    if isinstance(o, dict):
        if o.get('kind') == 'input': o['text'] = ''
        for v in o.values(): scrub(v)
    elif isinstance(o, list):
        for v in o: scrub(v)
for c in crawls.values(): scrub(c)
for mode, c in crawls.items():
    for p in c['pages']:
        json.dump(p, open(f"{DST}/pages/{p['name']}.json", 'w'), ensure_ascii=False, indent=1)
    if os.path.isdir(f'{SRC}/out/screens'):
        os.makedirs(f'{DST}/screens', exist_ok=True)
        for fn in os.listdir(f'{SRC}/out/screens'):
            if fn.startswith(PRIVATE_SCREENS): continue
            try:  # JPEG keeps the repo small; fall back to a plain copy without Pillow
                from PIL import Image
                Image.open(f'{SRC}/out/screens/{fn}').convert('RGB').save(f'{DST}/screens/{fn[:-4]}.jpg', quality=70, optimize=True)
            except ImportError:
                shutil.copy(f'{SRC}/out/screens/{fn}', f'{DST}/screens/{fn}')

# ---- markdown
L = []
w = L.append
w('# SailFish (www.saill.cn) — Site map: menus, DOM selectors, frontend & backend API\n')
gen = next(iter(crawls.values()))['generated_at'] if crawls else '-'
w(f'สร้างอัตโนมัติจาก `tools/sf-site-map/` เมื่อ {gen} (เวลาเครื่อง) ด้วยบัญชี tenant `139` '
  f'(roles: {", ".join(perm.get("roles") or [])}) — **อ่านอย่างเดียว**: crawler บล็อกทุก request ที่ไม่ใช่ GET '
  'ไปยัง saill.cn (ยกเว้น login/refresh-token) และเก็บ response เป็น "รูปร่าง" (key + type) เท่านั้น ไม่เก็บค่าจริง/token\n')
w('> เอกสารวิเคราะห์แยกตามหัวข้ออยู่ใน [`docs/sailfish/`](../docs/sailfish/README.md) · ศัพท์ของโดเมนใน [`CONTEXT.md`](../CONTEXT.md)\n')
w('## 0. สรุปสิ่งที่ค้นพบ\n')
w('- **Admin (sf-admin)** เป็น yudao/ruoyi-vue-pro (Vue 2 + Element UI) — โครง URL/permission/API เดาได้ตามมาตรฐาน yudao: `/{module}/{entity}/page|get|create|update|delete|export-excel`')
w('- **หน้า control ระดับบนสุด** (`/race-control`, `/race-live-control`, `/race-odf-control`, `/buoy-control`) เป็น static route เปิดได้แม้ไม่อยู่ในเมนู; ส่วน `/match_group/level-statistic`, `data-to-national-team`, `modifyreport/*`, `race-redundant`, `/device/all` → 404 เพราะ route ถูกสร้างจากเมนูของ role')
w('- **Live/Replay track** ใช้ 4 endpoint: `app-api/match/race/getRace`, `replay2|live2/getRaceDatas`, `getRouteInfo`, `replay2/getEncryptionReplayData` (หน้า `chart_trac` ใช้ตัว `admin-api/...` ที่ต้อง login) — ตรงกับที่ `backend/app/sailfish.py` ใช้อยู่')
w('- **POST ที่เป็นการอ่าน** (crawler บล็อกไว้ จึงไม่มี response shape): `device/all/deviceIsOnline` (สถานะออนไลน์ของอุปกรณ์ในหน้า race-control), `toolbox/ntp/getTime`, `system/captcha/get`, เว็บทางการ `/sf-front-api/api/event/list` (อนุญาตในรอบหลัง) และ `/sf-front-api/api/banner/list`')
w('- **WebSocket ของอุปกรณ์/ทุ่น**: URL ได้จาก `GET device/all/getNettyWebsocketUrl` (เรียกในหน้า buoy-control)')
w('- **Selector**: Element UI ให้ class คงที่ (`el-table`, `el-form-item__label`, `el-dialog__title`) แต่ class คอลัมน์ `el-table_N_column_M` เปลี่ยนตามลำดับการ render — ควรอิง `placeholder`, ข้อความปุ่ม (`button:has-text("Add")`) หรือ label ของ form-item แทน nth-of-type ยาวๆ\n')
w('## 1. Frontend ทั้งหมดของ SailFish\n')
w('| Frontend | URL | เทคโนโลยี | หมายเหตุ |\n|---|---|---|---|')
w('| Admin (旗鱼管理系统) | `https://www.saill.cn/sf-admin/` | Vue 2 + Element UI + vxe-table (yudao / ruoyi-vue-pro), history router base `/sf-admin/` | ระบบหลักที่ backend เราใช้ API อยู่ |')
w('| Live/Replay track | `/sf-admin/html/race/live/open_trac.html?raceCd=…` และ `chart_trac.html` | Riot.js + protobuf.js + ECharts + xgplayer (`/cdn/sf-traj/app/sailing/appX.min.js`) | config ใน `/sf-admin/static/config.js` (`BaseUrl=/sf-admin/api`, storeKey `SF_CLOUD-`) |')
w('| เว็บไซต์ทางการ | `https://www.saill.cn/` | Vue 2 + Element UI + avue + jQuery/Leaflet | หน้า events / race_live / product ฯลฯ |')
w('| H5 mobile | `https://www.saill.cn/sf-cloud-h5/` | SPA | ลิงก์จากปุ่มมือถือใน admin |')
w('| UC (SSO) | `https://www.saill.cn/uc/` | SPA | admin login รองรับ `system/uc/sso/*` |')
w('| Race app | `https://www.saill.cn/s/raceApp` | SPA | |')
w('| เว็บไซต์ทางการ-หลังบ้าน | `https://www.saill.cn/admin/` | — | ระบบแยก บัญชีเราไม่ได้ใช้ |\n')
w('### Session / Auth ของ admin\n')
w('- Login: `POST /sf-admin/api/admin-api/system/auth/login` body `{username,password}` header `tenant-id: 139` → `data.accessToken / refreshToken / expiresTime`')
w('- ทุก request: `Authorization: Bearer <accessToken>`, `tenant-id`, `Accept-Language`')
w('- Frontend เก็บ session ใน `localStorage`: `SF_CLOUD-ACCESS_TOKEN`, `SF_CLOUD-REFRESH_TOKEN`, `SF_CLOUD-TENANT_ID`; ภาษาใน cookie `language` (`zh-CN` | `en`)')
w('- Response envelope: `{code: 0, msg, data}` (admin-api) / `{result: …}` (app-api live/replay)\n')
w('## 2. เมนูที่บัญชีนี้เห็น (จาก `system/auth/list-menus`)\n')
def md_tree(ms, d=0):
    for m in ms:
        w(f"{'  '*d}- **{m['name_zh']}** `{m['route']}`" + (f" → `views/{m['component']}`" if m['component'] else '') + ('' if m['visible_in_sidebar'] else ' _(ซ่อน, เปิดจากปุ่ม)_'))
        md_tree(m['children'], d+1)
md_tree(tree)
w(f"\nPermission ทั้งหมด {len([p for p in perm['permissions'] if p])} รายการ ดู `menu-and-permissions.json`\n")
w('## 3. หน้าที่ crawl จริง + DOM selector หลัก\n')
w('รายละเอียดเต็ม (ทุกปุ่ม/input/ตาราง/dialog พร้อม CSS selector) อยู่ใน `pages/<name>.json`, ภาพใน `screens/<name>.jpg` (ไม่รวมหน้า profile / system-user ที่มีข้อมูลส่วนบุคคล)\n')
for mode, c in crawls.items():
    w(f'### {mode}\n')
    for p in c['pages']:
        if 'error' in p:
            w(f"#### `{p['name']}` — ERROR `{p['error'][:100]}`\n"); continue
        d = p['dom']
        w(f"#### `{p['name']}` — {' / '.join(d['breadcrumb']) or d['title']}")
        w(f"- URL: `{p['url'].replace(c['base'], '/sf-admin') if c['base'] in p['url'] else p['url']}` → final `{p['final_url'][-80:]}`")
        for t in d['tables'][:2]:
            w(f"- ตาราง `{t['selector']}` คอลัมน์: {', '.join(t['columns'][:20])} | แถว {t['row_count']} | action ในแถว: {', '.join(x for x in t['row_actions'] if x)}")
        fl = [i for i in d['inputs'] if i.get('form_label') or i.get('placeholder')][:12]
        if fl: w('- ช่องค้นหา/กรอก: ' + '; '.join(f"{i.get('form_label') or i.get('placeholder')} → `{i['selector']}`" for i in fl))
        seen_t = set(); bl = []
        for b in d['buttons']:
            if b['text'] and b['text'] not in seen_t and b['text'] != 'THA': seen_t.add(b['text']); bl.append(b)
        bl = bl[:16]
        if bl: w('- ปุ่ม: ' + '; '.join(f"{b['text']} → `{b['selector']}`" for b in bl))
        for dl in p.get('dialogs_opened', []):
            if dl.get('dialogs'):
                w(f"- Dialog จากปุ่ม **{dl['trigger']}**: " + ', '.join(f"{f.get('label') or ''}".strip() for f in dl['form_items'] if f.get('label'))[:400])
        if p.get('api_calls'):
            w('- API ที่หน้านี้เรียก: ' + ', '.join(f"`{a['method']} {a['path'].replace(PREFIX, '…')}`" for a in p['api_calls'][:15]))
        w('')
    if c.get('blocked_writes'):
        w('**Write requests ที่ถูกบล็อกระหว่าง crawl** (พิสูจน์ว่าไม่มีการแก้ข้อมูล): ' + ', '.join(sorted({f"{b['method']} {b['path']}" for b in c['blocked_writes']})) + '\n')
    if c.get('websockets'):
        w('**WebSocket ที่เปิด:** ' + ', '.join(sorted({f"`{x['url'][:120]}`" for x in c['websockets']})) + '\n')
w('## 4. Backend API catalog\n')
by = collections.defaultdict(list)
for k, v in catalog.items():
    seg = k.replace(PREFIX, '').strip('/').split('/')
    by[seg[0] if seg else '?'].append((k, v))
w(f'รวม {len(catalog)} endpoint (static จาก bundle ของ admin + ที่สังเกตได้ตอน crawl) — รายละเอียด method / view ที่ใช้ / response shape ใน `api-catalog.json`\n')
w('| กลุ่ม | จำนวน | ตัวอย่าง |\n|---|---|---|')
for g, items in sorted(by.items(), key=lambda x: -len(x[1])):
    w(f"| `{g}` | {len(items)} | " + ', '.join(f"`{k.replace(PREFIX, '')}`" for k, _ in items[:4]) + ' |')
w('\n### Endpoint ที่ backend เราใช้อยู่แล้ว (`backend/app/sailfish.py`)\n')
for e in ['system/auth/login', 'match/match/page', 'match/race/open/getRaceList', 'match/race/get', '/app-api/match/race/getRace',
          '/app-api/match/race/live2/getRaceDatas', '/app-api/match/race/replay2/getRaceDatas', '/app-api/match/race/replay2/getEncryptionReplayData']:
    hit = [k for k in catalog if k.endswith(e) or e in k]
    w(f"- `{e}` — {'พบใน catalog' if hit else 'ไม่พบใน admin bundle (อยู่ฝั่ง track page / app-api)'}")
open(f'{DST}/README-TH.md', 'w').write('\n'.join(L) + '\n')
print('written', DST, 'pages', sum(len(c['pages']) for c in crawls.values()), 'apis', len(catalog))

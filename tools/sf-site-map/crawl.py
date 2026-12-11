"""Read-only crawl of SailFish sf-admin: every menu route -> DOM selectors, network calls, screenshots.

Safety: every non-GET request to saill.cn is aborted (except auth login/refresh), so no
page visit or dialog click can create/update/delete anything. Response bodies are reduced
to key/type shapes - no values are stored.
"""
import json, os, re, sys, time, urllib.parse
from playwright.sync_api import sync_playwright

OUT = sys.argv[1]; SESSION = json.load(open(sys.argv[2]))
MATCH, RACE = sys.argv[3], sys.argv[4]
MODE = sys.argv[5] if len(sys.argv) > 5 else 'admin'
BASE = SESSION['base'] + '/sf-admin'
os.makedirs(f'{OUT}/screens', exist_ok=True)
ALLOW_WRITE = ('/system/auth/login', '/system/auth/refresh-token', '/sf-front-api/api/event/list')  # event/list is a read query sent as POST
SAFE_CLICK = re.compile(r'^(新增|添加|查看|详情|Add|Create|View|Detail|Details|Info|Race Info)$')
q = urllib.parse.urlencode
R = f'raceCd={RACE}&matchCd={MATCH}&raceName=x&rounds=R1&formalFlag=1'
ROUTES = [
 ('index','/index'), ('profile','/user/profile'),
 ('match-list','/match_group/match'), ('race-list',f'/match_group/race?matchCd={MATCH}'),
 ('config','/match_group/config'), ('level-classify','/match_group/level-classify'),
 ('match-video-recording',f'/match_group/match-video-recording?matchCd={MATCH}'),
 ('match-arbitrate','/match_group/match-arbitrate'), ('race-arbitrate',f'/match_group/race-arbitrate?matchCd={MATCH}'),
 ('subtitle-control',f'/match_group/subtitle-control?{R}'), ('match-main-screen',f'/match_group/match-main-screen?matchCd={MATCH}'),
 ('race-control',f'/match_group/race-control?{R}'), ('mobile-control',f'/match_group/mobile-control?matchCd={MATCH}'),
 ('mobile-info-control',f'/match_group/mobile-info-control?{R}'), ('mobile-key-data',f'/match_group/mobile-key-data?{R}'),
 ('level-statistic',f'/match_group/level-statistic?matchCd={MATCH}'), ('data-to-national-team',f'/match_group/data-to-national-team?matchCd={MATCH}'),
 ('modifyreport-leg',f'/match_group/modifyreport/leg?{R}'), ('modifyreport-start',f'/match_group/modifyreport/start?{R}'),
 ('race-redundant','/match_group/race-redundant'),
 ('device-list','/device/device'), ('device-gps-data','/device/devicedata/device-gps-data'), ('device-all','/device/all'),
 ('system-user','/system/user'),
 ('race-control-top',f'/race-control?{R}'), ('race-live-control',f'/race-live-control?{R}'), ('race-odf-control',f'/race-odf-control?{R}'),
 ('buoy-control',f'/buoy-control?matchCd={MATCH}'), ('customer-match-list','/customer-match-list'),
 ('customer-report-list',f'/customer-report-list?matchCd={MATCH}'), ('ntp-server','/ntp-server'),
]
S = 'https://www.saill.cn'
PUBLIC_ROUTES = [
 ('pub-home', S + '/'), ('pub-events', S + '/#/events-en'), ('pub-race-live', S + '/#/race_live'),
 ('pub-path-tracking', S + '/#/path_tracking'), ('pub-videos', S + '/#/videos-en'),
 ('trac-open-replay', BASE + f'/html/race/live/open_trac.html?raceCd={RACE}&replayFlag=true'),
 ('trac-chart-replay', BASE + f'/html/race/live/chart_trac.html?raceCd={RACE}&replayFlag=true'),
 ('h5-home', S + '/sf-cloud-h5/'), ('uc-home', S + '/uc/'), ('race-app', S + '/s/raceApp'),
]
CONTROL = re.compile(r'control|main-screen|modifyreport|key-data|ntp')

DOM_JS = r"""
() => {
 const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
   return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
 const txt = el => (el.innerText || el.value || '').trim().replace(/\s+/g,' ').slice(0,60);
 const cssEsc = s => CSS.escape(s);
 function sel(el) {
   if (el.id && !/^el-id-|^\d/.test(el.id)) return '#' + cssEsc(el.id);
   for (const a of ['name','placeholder','aria-label','title','data-testid']) {
     const v = el.getAttribute(a); if (v) { const s = `${el.tagName.toLowerCase()}[${a}="${v.replace(/"/g,'\\"')}"]`;
       if (document.querySelectorAll(s).length === 1) return s; }
   }
   const parts = []; let cur = el;
   while (cur && cur.nodeType === 1 && cur !== document.body && parts.length < 6) {
     let p = cur.tagName.toLowerCase();
     const cls = [...cur.classList].filter(c => /^(el-|app-|navbar|sidebar|vxe-)/.test(c) && !/is-|hover|focus|active/.test(c)).slice(0,2);
     if (cls.length) p += '.' + cls.map(cssEsc).join('.');
     const sib = cur.parentElement ? [...cur.parentElement.children].filter(c => c.tagName === cur.tagName) : [];
     if (sib.length > 1) p += `:nth-of-type(${sib.indexOf(cur)+1})`;
     parts.unshift(p);
     const s = parts.join(' > ');
     if (document.querySelectorAll(s).length === 1) return s;
     cur = cur.parentElement;
   }
   return parts.join(' > ');
 }
 function formLabel(el) {
   const fi = el.closest('.el-form-item'); const l = fi && fi.querySelector('.el-form-item__label');
   return l ? l.innerText.trim() : null;
 }
 const pick = (q, kind, extra) => [...document.querySelectorAll(q)].filter(vis).map(el => Object.assign(
   {kind, text: txt(el), selector: sel(el), tag: el.tagName.toLowerCase(), classes: [...el.classList].slice(0,4).join(' ')}, extra ? extra(el) : {}));
 return {
   title: document.title,
   breadcrumb: [...document.querySelectorAll('.el-breadcrumb__inner')].map(txt),
   sidebar_menu: pick('.el-menu-item, .el-submenu__title', 'menu', el => ({href: (el.closest('a')||{}).getAttribute ? (el.closest('a')||{getAttribute:()=>null}).getAttribute('href') : null})),
   tabs: pick('.el-tabs__item, .tags-view-item', 'tab'),
   buttons: pick('button, .el-button, [role=button]', 'button'),
   links: pick('a[href]', 'link', el => ({href: el.getAttribute('href')})).filter(l => l.text),
   inputs: pick('input:not([type=hidden]), textarea', 'input', el => ({type: el.type, name: el.name || null, placeholder: el.placeholder || null, form_label: formLabel(el), readonly: el.readOnly})),
   selects: pick('.el-select, .el-cascader, .el-date-editor, .el-switch, .el-radio-group, .el-checkbox-group', 'widget', el => ({form_label: formLabel(el)})),
   form_items: pick('.el-form-item', 'form_item', el => ({label: (el.querySelector('.el-form-item__label')||{}).innerText || null})),
   tables: [...document.querySelectorAll('.el-table, .vxe-table')].filter(vis).map(t => ({
      selector: sel(t),
      columns: [...t.querySelectorAll('.el-table__header-wrapper th, .vxe-header--column')].map(th => th.innerText.trim()).filter(Boolean),
      row_count: t.querySelectorAll('.el-table__body-wrapper tbody tr, .vxe-body--row').length,
      row_actions: [...new Set([...t.querySelectorAll('.el-table__body-wrapper tbody tr:first-child button, .el-table__fixed-right tbody tr:first-child button')].map(txt))],
   })),
   dialogs: pick('.el-dialog__wrapper:not([style*="display: none"]) .el-dialog, .el-drawer, .el-message-box', 'dialog', el => ({heading: txt(el.querySelector('.el-dialog__title, .el-drawer__header, .el-message-box__title') || el)})),
   pagination: pick('.el-pagination', 'pagination'),
   canvases_maps: pick('canvas, .leaflet-container, .amap-container, .mapboxgl-map, .ol-viewport, iframe', 'map_or_canvas', el => ({src: el.src || null})),
 };
}
"""

def shape(v, d=0):
    if d > 4: return '…'
    if isinstance(v, dict): return {k: shape(x, d+1) for k, x in list(v.items())[:60]}
    if isinstance(v, list): return [shape(v[0], d+1)] if v else []
    return type(v).__name__

def main():
    report = {'base': BASE, 'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'), 'blocked_writes': [], 'pages': []}
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = b.new_context(viewport={'width': 1600, 'height': 1000}, locale='en-US')
        ctx.add_cookies([{'name': 'language', 'value': 'en', 'domain': 'www.saill.cn', 'path': '/'}])
        net = []
        def on_route(route):
            r = route.request
            if 'saill.cn' in r.url and r.method not in ('GET', 'HEAD', 'OPTIONS') and not any(a in r.url for a in ALLOW_WRITE):
                report['blocked_writes'].append({'method': r.method, 'path': urllib.parse.urlsplit(r.url).path, 'page': cur['name']})
                return route.abort()
            route.continue_()
        ctx.route('**/*', on_route)
        def on_response(resp):
            u = urllib.parse.urlsplit(resp.url)
            if '/api/' not in u.path: return
            e = {'method': resp.request.method, 'path': u.path, 'query_keys': sorted(urllib.parse.parse_qs(u.query).keys()), 'status': resp.status}
            try:
                body = resp.json(); e['code'] = body.get('code') if isinstance(body, dict) else None; e['shape'] = shape(body)
            except Exception: pass
            net.append(e)
        cur = {'name': 'login'}
        page = ctx.new_page()
        page.on('response', on_response)
        ws = []; wsframes = []
        page.on('websocket', lambda w: ws.append({'page': cur['name'], 'url': re.sub(r'(token=)[^&]+', r'\1<redacted>', w.url)}))

        def capture(name, url, click=True):
            cur['name'] = name; net.clear()
            try:
                page.goto(url, wait_until='domcontentloaded', timeout=45000)
                try: page.wait_for_load_state('networkidle', timeout=15000)
                except Exception: pass
                page.wait_for_timeout(4000 if MODE.startswith('admin') else 1500)
            except Exception as ex:
                report['pages'].append({'name': name, 'url': url, 'error': str(ex)[:200]}); return
            entry = {'name': name, 'url': url, 'final_url': page.url, 'dom': page.evaluate(DOM_JS)}
            page.screenshot(path=f'{OUT}/screens/{name}.png', full_page=True)
            entry['dialogs_opened'] = []
            if click and not CONTROL.search(name):
                firsts = {}
                for bt in entry['dom']['buttons']:
                    if SAFE_CLICK.match(bt['text'] or '') and bt['text'] not in firsts: firsts[bt['text']] = bt['selector']
                for t, bsel in sorted(firsts.items()):
                    if t in ('Search', 'Query', '搜索', '查询'): continue
                    try:
                        page.locator(bsel).first.click(timeout=6000)
                        page.wait_for_timeout(1500)
                        d = page.evaluate(DOM_JS)
                        if d['dialogs']:
                            page.screenshot(path=f'{OUT}/screens/{name}__{t}.png')
                            entry['dialogs_opened'].append({'trigger': t, 'dialogs': d['dialogs'], 'form_items': d['form_items'], 'inputs': d['inputs'], 'selects': d['selects'], 'buttons': [x for x in d['buttons'] if x['selector'].find('dialog') >= 0 or x['selector'].find('message-box') >= 0]})
                        page.keyboard.press('Escape'); page.wait_for_timeout(500)
                        for c in page.locator('.el-dialog__headerbtn:visible, .el-message-box__headerbtn:visible').all(): c.click(timeout=2000)
                    except Exception as ex:
                        entry['dialogs_opened'].append({'trigger': t, 'error': str(ex)[:120]})
            seen = set(); calls = []
            for e in net:
                k = (e['method'], e['path'])
                if k not in seen: seen.add(k); calls.append(e)
            entry['api_calls'] = calls
            report['pages'].append(entry)
            json.dump(report, open(f'{OUT}/crawl-{MODE}.partial.json', 'w'), ensure_ascii=False)
            print(f"{name:28s} apis={len(calls):3d} buttons={len(entry['dom']['buttons']):3d} inputs={len(entry['dom']['inputs']):3d} tables={len(entry['dom']['tables'])} dialogs={len(entry['dialogs_opened'])} -> {page.url[len(BASE):][:60]}", flush=True)

        # 1) login page, logged out (DOM only, never submitted)
        if MODE == 'admin': capture('login', BASE + '/login', click=False)
        else: page.goto(BASE + '/login', wait_until='domcontentloaded', timeout=45000)
        # 2) inject the API session the app itself stores in localStorage (SF_CLOUD-*)
        page.evaluate("""s => { localStorage.setItem('SF_CLOUD-ACCESS_TOKEN', s.token);
            localStorage.setItem('SF_CLOUD-TENANT_ID', s.tenant); localStorage.setItem('SF_CLOUD-language', 'en'); }""", SESSION)
        targets = [(n, BASE + p) for n, p in ROUTES] if MODE.startswith('admin') else PUBLIC_ROUTES
        if os.environ.get('ONLY'): targets = [t for t in targets if t[0] in os.environ['ONLY'].split(',')]
        for name, url in targets:
            if MODE != 'admin' and name.startswith('trac'):
                page.on('websocket', lambda w: w.on('framereceived', lambda f: wsframes.append({'page': cur['name'], 'bytes': len(f) if f else 0, 'binary': not isinstance(f, str)})))
            capture(name, url, click=MODE.startswith('admin'))
            if name.startswith('trac'): page.wait_for_timeout(12000)
            time.sleep(0.5)
        report['websockets'] = ws; report['ws_frames_sample'] = wsframes[:50]; report['ws_frame_count'] = len(wsframes)
        b.close()
    json.dump(report, open(f'{OUT}/crawl-{MODE}.json', 'w'), ensure_ascii=False, indent=1)
    print('blocked writes:', len(report['blocked_writes']), report['blocked_writes'][:10])

main()

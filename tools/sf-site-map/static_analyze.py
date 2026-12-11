"""Static analysis of sf-admin webpack bundles: API endpoints + per-view UI structure."""
import json, re, sys, glob, os
root = sys.argv[1]; out = sys.argv[2]
files = [os.path.join(root, 'app.afb4ec41.js')] + sorted(glob.glob(os.path.join(root, 'chunks', '*.js')))
API_RE = re.compile(r'\{url:"(/[^"]+)"(?:\+[^,}]+)?,method:"(\w+)"')
API_RE2 = re.compile(r'\{url:"(/[^"]+)"(?:\+[^,}]+)?(?:,(?:params|data|headers|responseType|timeout):[^,}]+)*,method:"(\w+)"')
URL_RE = re.compile(r'url:"(/[^"]+)"')
def attrs_list(s, comp):
    res=[]
    for m in re.finditer(r'"%s",\{(?:[^{}]|\{[^{}]*\})*?attrs:\{([^{}]*)\}' % re.escape(comp), s):
        a=dict(re.findall(r'(\w+|"[^"]+"):"([^"]*)"', m.group(1)))
        a={k.strip('"'):v for k,v in a.items()}
        res.append(a)
    return res
apis={}
views={}
for f in files:
    s=open(f, encoding='utf-8', errors='ignore').read()
    name=os.path.basename(f).rsplit('.',2)[0]
    found=set()
    for rx in (API_RE, API_RE2):
        for u,mth in rx.findall(s): found.add((u,mth.lower()))
    urls_only={u for u in URL_RE.findall(s)} - {u for u,_ in found}
    for u,mth in found: apis.setdefault(u,{'methods':set(),'files':set()}); apis[u]['methods'].add(mth); apis[u]['files'].add(name)
    for u in urls_only: apis.setdefault(u,{'methods':set(),'files':set()}); apis[u]['files'].add(name)
    if not name.startswith('view-') and name!='app': continue
    perms=sorted(set(re.findall(r'v-hasPermi",value:\[([^\]]*)\]', s)))
    btns=sorted(set(re.findall(r'"el-button",\{[^\[]{0,600}?\},\[\w\._v\("([^"]{1,40})"\)', s)))
    v={
      'table_columns':[{k:a.get(k) for k in ('label','prop') if a.get(k)} for a in attrs_list(s,'el-table-column') if a.get('label') or a.get('prop')],
      'form_items':[{k:a.get(k) for k in ('label','prop') if a.get(k)} for a in attrs_list(s,'el-form-item') if a.get('label') or a.get('prop')],
      'inputs_placeholders':sorted(set(re.findall(r'placeholder:"([^"]{1,60})"', s))),
      'dialogs':sorted(set(a.get('title','') for a in attrs_list(s,'el-dialog') if a.get('title'))),
      'tabs':sorted(set(a.get('label','') for a in attrs_list(s,'el-tab-pane') if a.get('label'))),
      'buttons':btns,
      'permissions':perms,
      'apis':sorted({u for u,_ in found}|urls_only),
      'websocket':sorted(set(re.findall(r'(wss?://[^"\'`]+|new WebSocket\([^)]{0,80}\))', s))),
    }
    if name=='app': v={'apis':v['apis'],'permissions':v['permissions']}
    if any(v.values()): views[name]=v
apis={u:{'methods':sorted(d['methods']),'files':sorted(d['files'])} for u,d in sorted(apis.items())}
json.dump({'apis':apis,'views':views}, open(out,'w'), ensure_ascii=False, indent=1)
print('apis',len(apis),'views',len(views))

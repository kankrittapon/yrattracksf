"""Log in to the SailFish admin API with backend/.env credentials; write session.json (token, chmod 600) + menu/permission JSON to the cwd."""
import json, os, sys, urllib.request
env = {}
ENV_FILE = os.environ.get('SF_ENV_FILE', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'backend', '.env'))
for line in open(ENV_FILE):
    line=line.strip()
    if '=' in line and not line.startswith('#'):
        k,v=line.split('=',1); env[k]=v.strip().strip('"').strip("'")
BASE=env.get('SAILFISH_BASE_URL','https://www.saill.cn').rstrip('/')
TEN=env.get('SAILFISH_TENANT_ID','139')
def req(path, method='GET', body=None, token=None):
    h={'tenant-id':TEN,'Content-Type':'application/json','Accept-Language':'en','User-Agent':'Mozilla/5.0'}
    if token: h['Authorization']='Bearer '+token
    r=urllib.request.Request(BASE+path, data=json.dumps(body).encode() if body else None, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=30) as resp: return json.loads(resp.read())
login=req('/sf-admin/api/admin-api/system/auth/login','POST',{'username':env['SAILFISH_USERNAME'],'password':env['SAILFISH_PASSWORD']})
print('login code', login.get('code'), login.get('msg'), list((login.get('data') or {}).keys()))
tok=(login.get('data') or {}).get('accessToken')
json.dump({'token':tok,'base':BASE,'tenant':TEN}, open('session.json','w'))
os.chmod('session.json',0o600)
for p in ['/sf-admin/api/admin-api/system/auth/get-permission-info','/sf-admin/api/admin-api/system/auth/list-menus']:
    try:
        d=req(p,token=tok); print(p,'code',d.get('code'),d.get('msg'))
        json.dump(d,open(p.rsplit('/',1)[1]+'.json','w'),ensure_ascii=False,indent=1)
    except Exception as e: print(p,'ERR',e)

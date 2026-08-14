const DEFAULTS={enabled:true,serverUrl:'',batchMs:500,maxBatch:50};
const el=(id)=>document.getElementById(id);
async function load(){const s=await chrome.storage.local.get(DEFAULTS);for(const k of Object.keys(DEFAULTS)){if(el(k).type==='checkbox')el(k).checked=Boolean(s[k]);else el(k).value=s[k]??'';}}
async function save(){const serverUrl=el('serverUrl').value.trim();let originPattern=null;try{const u=new URL(serverUrl);originPattern=`${u.protocol}//${u.host}/*`;}catch{}if(originPattern){const ok=await chrome.permissions.request({origins:[originPattern]});if(!ok){el('status').textContent='Server permission not granted';return;}}
await chrome.storage.local.set({enabled:el('enabled').checked,serverUrl,batchMs:Math.max(100,Number(el('batchMs').value)||500),maxBatch:Math.min(200,Math.max(1,Number(el('maxBatch').value)||50))});el('status').textContent='Saved';setTimeout(()=>el('status').textContent='',1800);}
el('save').addEventListener('click',save);load();

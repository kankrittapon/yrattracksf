const $ = (id) => document.getElementById(id);
let dashboard = null;
let timer = null;

function ago(iso) {
  if (!iso) return '—';
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 1) return '<1s';
  if (s < 60) return `${Math.floor(s)}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  return `${Math.floor(s / 3600)}h`;
}
function isFresh(iso, sec=10){ return iso && Date.now()-new Date(iso).getTime() < sec*1000; }
function setDot(id, state){ const el=$(id); el.className='dot'+(state==='live'?' live':state==='warn'?' warn':state==='err'?' err':''); }
function showError(msg){ const box=$('errorBox'); if(!msg){box.style.display='none';return;} box.textContent=msg;box.style.display='block'; }

function normalizeHeats(settings, latest) {
  const out = new Map();
  for (const [id, h] of Object.entries(settings.knownHeats || {})) out.set(Number(id), { ...h, id:Number(id) });
  for (const [id, h] of Object.entries(latest?.heats || {})) out.set(Number(id), { ...(out.get(Number(id))||{}), ...h, id:Number(id) });
  return [...out.values()].sort((a,b)=>b.id-a.id);
}

function render(data) {
  dashboard = data;
  const s = data.settings || {};
  const status = data.status || {};
  const latest = data.latest || {};
  const serverOk = !status.error;
  const events = { ...(s.knownEvents || {}) };
  if (s.selectedEventId && !events[String(s.selectedEventId)]) events[String(s.selectedEventId)] = { id:Number(s.selectedEventId), title:`Event ${s.selectedEventId}` };

  const eventSel=$('eventSelect'); const prevEvent=String(s.selectedEventId || eventSel.value || '3607');
  eventSel.innerHTML='';
  Object.values(events).sort((a,b)=>(b.id||0)-(a.id||0)).forEach(e=>{ const o=document.createElement('option');o.value=e.id;o.textContent=e.title||`Event ${e.id}`;eventSel.appendChild(o); });
  if(!eventSel.options.length){ const o=document.createElement('option');o.value='3607';o.textContent='Event 3607';eventSel.appendChild(o); }
  eventSel.value=[...eventSel.options].some(o=>o.value===prevEvent)?prevEvent:eventSel.options[0].value;
  const selectedEvent=Number(eventSel.value);
  $('eventIdText').textContent=`Event #${selectedEvent}`;
  $('eventSeen').textContent=events[String(selectedEvent)]?.lastSeenAt?`seen ${ago(events[String(selectedEvent)].lastSeenAt)} ago`:'public event';

  const heats=normalizeHeats(s,latest).filter(h=>!h.eventId&&!h.event_id||Number(h.eventId||h.event_id)===selectedEvent);
  const heatSel=$('heatSelect'); const prevHeat=String(s.selectedHeatId || heatSel.value || heats[0]?.id || '');
  heatSel.innerHTML='';
  heats.forEach(h=>{ const o=document.createElement('option');o.value=h.id; const active=h.last_ranking_at||h.lastRankingAt; o.textContent=`Heat ${h.id}${active?'  • data':''}`;heatSel.appendChild(o); });
  if(!heatSel.options.length){ const o=document.createElement('option');o.value='';o.textContent='No race discovered yet';heatSel.appendChild(o); }
  if([...heatSel.options].some(o=>o.value===prevHeat)) heatSel.value=prevHeat;
  const heatId=Number(heatSel.value)||null;
  const heat=heats.find(h=>h.id===heatId)||{};
  $('heatMeta').textContent=heat.athletes?`${heat.athletes} athletes in ranking`:'Discovered from event';
  const tenant=Number(s.tenantId||heat.tenantId||heat.tenant_id)||null;
  $('tenantMeta').textContent=tenant?`Tenant ${tenant}`:'Tenant —';

  const gps = Array.isArray(latest.gps) ? latest.gps.filter(x=>!heatId||Number(x.heat_id)===heatId) : [];
  const matched = gps.filter(x=>x.athlete).length;
  $('devices').textContent=status.devices ?? gps.length ?? '—';
  $('matched').textContent=matched || heat.athletes || 0;
  $('lastRx').textContent=ago(status.last_seen || s.lastGpsAt);
  $('counts').textContent=`${s.capturedGpsCount||0} GPS · ${s.capturedRankingCount||0} ranking`;

  const gpsLive=isFresh(s.lastGpsAt,12); const rankLive=isFresh(s.lastRankingAt,20); const serverLive=serverOk && (isFresh(status.last_seen,20)||isFresh(s.lastServerOkAt,20));
  setDot('gpsDot',gpsLive?'live':'warn'); $('gpsText').textContent=gpsLive?`Live · ${ago(s.lastGpsAt)} ago`:'Waiting';
  setDot('rankDot',rankLive?'live':'warn'); $('rankText').textContent=rankLive?`Live · ${ago(s.lastRankingAt)} ago`:'Waiting';
  setDot('serverDot',serverLive?'live':serverOk?'warn':'err'); $('serverText').textContent=serverOk?(serverLive?'Connected':'No recent data'):'Offline';

  const tracking=Boolean(s.trackingEnabled);
  const mainState=tracking?(gpsLive?'LIVE':'ARMED'):'IDLE';
  $('mainState').textContent=mainState; setDot('mainDot',tracking?(gpsLive?'live':'warn'):'');
  const btn=$('trackBtn'); btn.textContent=tracking?'■ STOP TRACKING':'▶ START TRACKING'; btn.className=`track ${tracking?'stop':'primary'}`;
  showError(status.error || latest.error || s.lastServerError || null);
}

async function refresh() {
  try {
    const data=await chrome.runtime.sendMessage({action:'getDashboard'});
    if(data?.ok) render(data); else showError(data?.error||'Unable to load bridge state');
  } catch(e){ showError(String(e)); }
}

$('refreshBtn').addEventListener('click', async()=>{
  const id=Number($('eventSelect').value); $('refreshBtn').classList.add('spin');
  const r=await chrome.runtime.sendMessage({action:'discoverEvent',eventId:id});
  $('refreshBtn').classList.remove('spin');
  if(!r?.ok) showError(r?.error||'Refresh failed'); await refresh();
});
$('eventSelect').addEventListener('change', async()=>{
  const id=Number($('eventSelect').value); await chrome.storage.local.set({selectedEventId:id,selectedHeatId:null});
  await chrome.runtime.sendMessage({action:'discoverEvent',eventId:id}); await refresh();
});
$('heatSelect').addEventListener('change', async()=>{ const id=Number($('heatSelect').value)||null; await chrome.storage.local.set({selectedHeatId:id}); await refresh(); });
$('openEventBtn').addEventListener('click',()=>chrome.runtime.sendMessage({action:'openEvent',eventId:Number($('eventSelect').value)}));
$('openRaceBtn').addEventListener('click',async()=>{ const r=await chrome.runtime.sendMessage({action:'openRace',heatId:Number($('heatSelect').value)}); if(!r?.ok) showError(r?.error); });
$('trackBtn').addEventListener('click',async()=>{
  const s=dashboard?.settings||{}; const enabled=!s.trackingEnabled; const eventId=Number($('eventSelect').value); const heatId=Number($('heatSelect').value)||null;
  if(enabled && !heatId){showError('เลือกรายการ Race / Heat ก่อน Start Tracking');return;}
  await chrome.runtime.sendMessage({action:'setTracking',enabled,eventId,heatId}); await refresh();
});
$('settingsBtn').addEventListener('click',()=>chrome.runtime.openOptionsPage());

refresh(); timer=setInterval(refresh,2000);
window.addEventListener('unload',()=>clearInterval(timer));

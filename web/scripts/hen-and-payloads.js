async function refreshHen(){ try{const r=await call('/hen'); const node=$('henStatus'); if(node) node.textContent='HEN: '+({loaded:'Active',not_loaded:'Inactive',unknown:'Unavailable',disabled:'Disabled'}[r.status]||'Unavailable');}catch{ const node=$('henStatus'); if(node) node.textContent='HEN: Unavailable';} }
async function loadHenSettings(){const r=await call('/settings/hen'); const enabled=$('henEnabled'), port=$('henPort'); if(enabled) enabled.checked=r.enabled; if(port) port.value=r.port;}
async function notifyHenForAction(){
  try{ if(!(await call('/settings/hen')).enabled) show('Enable built-in detection in Settings for detection-based actions.'); }
  catch{ show('Check built-in detection in Settings before running this macro.'); }
}
const henSave=$('henSave'); if(henSave) henSave.onclick=()=>perform(async()=>{await call('/settings/hen',{enabled:$('henEnabled')?.checked,port:$('henPort')?.valueAsNumber}); await loadHenSettings(); await refreshHen(); void refreshHealth(); show('HEN settings saved');});
loadHenSettings().catch(()=>{});
const henStatus=$('henStatus'); if(henStatus){henStatus.textContent='Check HEN status'; henStatus.onclick=refreshHen; henStatus.title='Check HEN status now';}
async function loadPayloads(){
  try{
    const data=await call('/payloads');
    const savedPayloads=data.payloads||[];
    const payloadSelection=$('payloadSelect').value;
    $('payloadSelect').replaceChildren(...savedPayloads.map(item=>option(item.name+' · '+item.id,item.id)));
    if(savedPayloads.some(item=>item.id===payloadSelection)) $('payloadSelect').value=payloadSelection;
    $('payloadState').textContent=savedPayloads.length+' payloads saved'+(data.refreshed_at?' · updated '+new Date(data.refreshed_at).toLocaleString():'');
    $('startPayload').disabled=!savedPayloads.length;
  }catch(error){$('payloadState').textContent='Unavailable: '+error.message;}
}
$('refreshPayloads').onclick=()=>perform(async()=>{await call('/payloads/refresh',{});await loadPayloads();});
$('startPayload').onclick=()=>{const id=$('payloadSelect').value;if(!id)return;confirmAction('Start payload?', 'Ask the PS5 Payload Manager to start '+id+'? It may already be running or autoloaded.', 'Start payload', ()=>perform(async()=>{await call('/payloads/start',{id});show('Payload start requested: '+id);}));};

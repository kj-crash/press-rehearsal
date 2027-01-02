function setHealthBadge(id,text,state,label){ const badge=$(id); if(!badge)return; badge.textContent=text; badge.dataset.state=state; if(label){badge.title=label; badge.setAttribute('aria-label',label);} }
let activeDeviceHealth={state:'bad',label:'Device status unknown'};
function setActiveDeviceState(text,state,label){
  activeDeviceHealth={state:state==='good'?'good':'bad',label:label||text};
  renderActiveDeviceState();
}
function renderActiveDeviceState(){
  const badge=document.querySelector('#remoteDevices .device-badge.selected'); if(!badge)return;
  const linked=deviceButtonConfig.check;
  if(linked===BUILTIN_PS5_CHECK && document.documentElement.dataset.deviceType==='tv'){
    badge.dataset.state='unknown';
    badge.title='PS5 availability is unavailable for this device';
  }else if(linked===BUILTIN_PS5_CHECK){
    const good=lastObservedHealth?.power==='online';
    const description=lastObservedHealth?.power==='online'?'online':lastObservedHealth?.power==='offline'?'offline':'check unavailable';
    badge.dataset.state=good?'good':'bad'; badge.title='PS5 availability: '+description;
  }else if(linked){
    const item=customChecks.find(check=>check.id===linked);
    const result=customCheckResults.get(linked);
    const stale=result?.invalidated || (result?.checked_at && Date.now()-Date.parse(result.checked_at)>5*60*1000);
    const expected=item?.state==='offline'?'unreachable':'reachable';
    const good=item && customCheckValid(item) && !stale && !result?.checking && result?.status===expected;
    const description=!item?'linked check not found':stale?'check result is stale':result?.checking?'checking':result?.status==='reachable'?'reachable':result?.status==='unreachable'?'no response':'check unavailable';
    badge.dataset.state=good?'good':'bad'; badge.title=(item?.name||'Device')+': '+description;
  }else{badge.dataset.state=activeDeviceHealth.state; badge.title=activeDeviceHealth.label;}
}
function checkTime(value){
  if(!value) return '';
  try{return new Intl.DateTimeFormat(undefined,{hour:'2-digit',minute:'2-digit'}).format(new Date(value));}catch{return '';}
}
let lastObservedHealth=null, healthUnavailable=false, lastHenProbeAt=0;
const henProbeCooldownMs=60000;
function consoleHealthClass(power){
  const value=String(power||'unknown').toLowerCase();
  if(['on','connected via bluetooth','reachable'].includes(value)) return 'online';
  if(['off','standby','off or unreachable'].includes(value)) return 'offline';
  return 'unknown';
}
async function refreshHealth(checkHen=false){
  if(refreshHealth.pending || switchingDevice) return;
  const request=refreshHealth.pending=call('/health');
  try{
    const health=await request;
    if(request!==refreshHealth.pending) return;
    const keyboard=health.keyboard||{};
    const power=health.power||'unknown';
    const observed={observedAt:Date.now(),power:consoleHealthClass(power),connected:keyboard.connected===true,paired:keyboard.paired===true};
    const changed=healthUnavailable || (lastObservedHealth && (observed.power!==lastObservedHealth.power || observed.connected!==lastObservedHealth.connected || observed.paired!==lastObservedHealth.paired));
    const checkOnOpen=lastObservedHealth===null;
    if(changed) scheduleCustomChecks();
    lastObservedHealth=observed; healthUnavailable=false;
    const deviceName=document.documentElement.dataset.deviceType==='tv'?'TV':'PS5';
    const powerLabel={on:'on',standby:'in standby',reachable:'reachable; power state unknown','connected via bluetooth':'connected via Bluetooth; power state unknown','off or unreachable':'off or unreachable',off:'off'}[String(power).toLowerCase()] || 'power state unknown';
    const powerState=power==='on'?'good':power==='off'?'bad':'unknown';
    setHealthBadge('consoleStatus',deviceName,powerState,deviceName+' '+powerLabel);
    setActiveDeviceState(power==='on'?'Online':power==='off'?'Offline':'Check status',powerState,deviceName+' '+powerLabel);
    const connection=$('connection');
    connection.dataset.state=keyboard.connected||keyboard.paired?'paired':'unavailable';
    connection.textContent='BT';
    connection.title=keyboard.connected?'Bluetooth keyboard connected to '+deviceName:keyboard.paired?'Bluetooth keyboard paired with '+deviceName:'Bluetooth keyboard unavailable';
    let hen=health.hen||{};
    if(document.documentElement.dataset.deviceType==='tv') hen={status:'disabled'};
    const henOnline=hen.status==='loaded';
    const cooldownActive=henOnline && Date.now()-lastHenProbeAt<henProbeCooldownMs;
    if(healthVisibility.hen && hen.status && hen.status!=='disabled' && (checkHen || checkOnOpen || changed) && (!cooldownActive || checkHen)){
      setHealthBadge('henStatusBadge','HEN…','checking','Checking HEN state');
      try{ hen=await call('/hen'); lastHenProbeAt=Date.now(); }catch{}
    }
    if(request===refreshHealth.pending) renderHenBadge(hen);
  }catch(error){
    if(request!==refreshHealth.pending) return;
    lastObservedHealth=null;
    if(!healthUnavailable){ healthUnavailable=true; invalidateCustomChecks(); }
    const deviceName=document.documentElement.dataset.deviceType==='tv'?'TV':'PS5';
    setHealthBadge('consoleStatus',deviceName,'unknown',deviceName+' status unavailable');
    setActiveDeviceState('Unavailable','unknown',deviceName+' status unavailable');
    setHealthBadge('henStatusBadge','HEN','unknown','HEN status unavailable');
    $('connection').dataset.state='unavailable'; $('connection').textContent='BT'; $('connection').title='Bluetooth keyboard unavailable';
  } finally { if(request===refreshHealth.pending) refreshHealth.pending=null; }
}
function renderHenBadge(hen){
  const checked=checkTime(hen.checked_at);
  const henText=hen.status==='loaded'?'HEN active':hen.status==='not_loaded'?'HEN inactive':hen.status==='disabled'?'HEN disabled':'HEN unknown';
  const age=hen.checked_at?Date.now()-Date.parse(hen.checked_at):Infinity;
  const henState=age>5*60*1000 && ['loaded','not_loaded'].includes(hen.status)?'stale':hen.status==='loaded'?'good':hen.status==='not_loaded'?'bad':'unknown';
  const instruction=['stale','bad'].includes(henState)?'. Press to recheck.':'';
  setHealthBadge('henStatusBadge','HEN',henState,henText+(checked?' · '+checked:'')+instruction);
}
const henBadge=$('henStatusBadge');
if(henBadge){
  henBadge.onclick=()=>{
    if(!['stale','bad'].includes(henBadge.dataset.state)) return;
    return refreshHealth(true);
  };
  henBadge.setAttribute('role','button');
  henBadge.title='Tap to check detection now when the status is stale or not loaded';
}

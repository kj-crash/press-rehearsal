let customChecks=[];
function applyRemoteChecks(config){
  const stored=config?.custom_checks;
  if(Array.isArray(stored)) customChecks=stored.filter(item=>item && typeof item.id==='string' && typeof item.name==='string' && typeof item.ip==='string' && typeof item.port==='string').map(item=>({id:item.id,name:item.name.slice(0,24),ip:item.ip.slice(0,15),port:item.port.slice(0,5),state:item.state==='offline'?'offline':'online',show:item.show!==false}));
  if(typeof renderCustomCheckSettings==='function') renderCustomCheckSettings();
}
const customCheckResults=new Map();
const customCheckStatusNodes=new Map();
const customCheckPending=new Map();
const customCheckCooldownMs=60000;
let customCheckGeneration=0, customRecheckRequested=false, customRecheckRunning=false, customRetryTimer=null;
function saveCustomChecks(){
  if(typeof saveRemoteConfig==='function') void saveRemoteConfig({custom_checks:customChecks});
}
function customCheckValid(item){
  return !!item.name.trim() && privateIPv4(item.ip) && (!item.port || (/^\d{1,5}$/.test(item.port) && Number(item.port)>=1 && Number(item.port)<=65535));
}
function renderCustomBadges(){
  const container=$('customHealthBadges'); container.replaceChildren();
  for(const item of customChecks){
    const result=customCheckResults.get(item.id);
    const stale=result?.invalidated || (result?.checked_at && Date.now()-Date.parse(result.checked_at)>5*60*1000);
    const expected=item.state==='offline'?'unreachable':'reachable';
    const state=stale?'stale':result?.checking?'checking':result?.status===expected?'good':['reachable','unreachable'].includes(result?.status)?'bad':'unknown';
    const description=result?.invalidated?'connection changed; awaiting check':stale?'last result is stale':result?.checking?'checking':result?.status==='reachable'?'reachable':result?.status==='unreachable'?'no response':result?.status==='unknown'?'check unavailable':'not checked';
    const checked=checkTime(result?.checked_at);
    const statusNode=customCheckStatusNodes.get(item.id);
    if(statusNode) statusNode.textContent=description[0].toUpperCase()+description.slice(1)+(checked?' · checked '+checked:'');
    if(!item.show || !item.name.trim()) continue;
    const badge=document.createElement('button'); badge.type='button'; badge.className='health-badge custom-check-badge'; badge.dataset.state=state; badge.textContent=item.name;
    badge.title=item.name+': '+description+(checked?' · checked '+checked:'')+'. Tap to check.';
    badge.setAttribute('aria-label',badge.title); badge.onclick=()=>runCustomCheck(item.id,true);
    container.append(badge);
  }
  renderActiveDeviceState();
}
function applyPollResults(results){
  let changed=false;
  for(const [id,result] of Object.entries(results)){
    const item=customChecks.find(check=>check.id===id);
    if(!item || !customCheckValid(item) || item.ip!==result.ip ||
       (item.port?Number(item.port):null)!==result.port) continue;
    const previous=customCheckResults.get(id);
    const checked=Date.parse(result.checked_at);
    if(!Number.isFinite(checked) || checked<=Date.parse(previous?.pollResult?.checked_at ?? previous?.checked_at)) continue;
    const sample={status:result.status,checked_at:result.checked_at};
    // A manual probe in progress owns its pending entry and may finish later.
    if(previous?.checking) previous.pollResult=sample;
    else {customCheckResults.set(id,sample); changed=true;}
  }
  if(changed) renderCustomBadges();
}
async function runCustomCheck(id,force=false,silent=false){
  const item=customChecks.find(entry=>entry.id===id);
  if(!item) return;
  if(!customCheckValid(item)){show('Enter a name, private IPv4 address, and valid optional port.'); return;}
  if(customCheckPending.has(id)) return customCheckPending.get(id);
  const previous=customCheckResults.get(id);
  if(!force && previous?.status==='reachable' && previous.checked_at){
    const remaining=customCheckCooldownMs-(Date.now()-Date.parse(previous.checked_at));
    if(remaining>0){
      if(previous.invalidated && !customRetryTimer) customRetryTimer=setTimeout(()=>{customRetryTimer=null; scheduleCustomChecks();},Math.min(remaining,customCheckCooldownMs));
      return;
    }
  }
  const target={ip:item.ip,port:item.port?Number(item.port):null};
  const generation=customCheckGeneration;
  const pending={checking:true,checked_at:previous?.checked_at}; customCheckResults.set(id,pending); renderCustomBadges();
  const request=(async()=>{
    try{
      const result=await call('/health/check',target);
      if(generation===customCheckGeneration && customCheckResults.get(id)===pending){
        const latest=Date.parse(pending.pollResult?.checked_at)>Date.parse(result.checked_at)?pending.pollResult:result;
        customCheckResults.set(id,latest);
        if(customCheckValid(item)) return latest;
      }
    }catch(error){
      if(generation===customCheckGeneration && customCheckResults.get(id)===pending) customCheckResults.set(id,pending.pollResult||{status:'unknown',checked_at:new Date().toISOString()});
      if(!silent) show('Check failed: '+error.message);
    }
  })();
  customCheckPending.set(id,request);
  try{return await request;}finally{if(customCheckPending.get(id)===request)customCheckPending.delete(id); renderCustomBadges();}
}
function invalidateCustomChecks(){
  customCheckGeneration++;
  for(const item of customChecks){
    const result=customCheckResults.get(item.id);
    if(result) customCheckResults.set(item.id,{...result,checking:false,invalidated:true});
  }
  renderCustomBadges();
}
function scheduleCustomChecks(){
  if(customRetryTimer){clearTimeout(customRetryTimer); customRetryTimer=null;}
  invalidateCustomChecks();
  customRecheckRequested=true;
  if(customRecheckRunning)return;
  void (async()=>{
    customRecheckRunning=true;
    try{
      while(customRecheckRequested){
        customRecheckRequested=false;
        for(const item of [...customChecks]){
          const prior=customCheckPending.get(item.id);
          if(prior){await prior; if(customCheckPending.get(item.id)===prior)customCheckPending.delete(item.id);}
          if(customChecks.includes(item) && customCheckValid(item)) await runCustomCheck(item.id,false);
        }
      }
    }finally{customRecheckRunning=false;}
  })();
}
function renderCustomCheckSettings(){
  const container=$('customCheckSettings'); if(!container) return; container.replaceChildren();
  refreshRemoteChecks();
  customCheckStatusNodes.clear();
  for(const item of customChecks){
    const row=document.createElement('div'); row.className='custom-check-entry';
    function field(title,key,placeholder,maxLength){
      const label=document.createElement('label'); label.textContent=title; if(key==='name')label.className='custom-check-name';
      const input=document.createElement('input'); input.type='text'; input.value=item[key]; input.placeholder=placeholder; input.maxLength=maxLength; input.autocomplete='off';
      if(key!=='name') input.inputMode='numeric';
      input.oninput=()=>{item[key]=input.value; if(key!=='name')customCheckResults.delete(item.id); saveCustomChecks(); renderCustomBadges();};
      input.onchange=refreshRemoteChecks;
      label.append(input); return label;
    }
    const stateLabel=document.createElement('label'); stateLabel.textContent='Expected state'; const state=document.createElement('select'); state.innerHTML='<option value="online">Online</option><option value="offline">Offline</option>'; state.value=item.state; state.onchange=()=>{item.state=state.value;saveCustomChecks();renderCustomBadges();}; stateLabel.append(state);
    row.append(field('Badge name','name','PS5 Tools',24),field('Private IPv4','ip','192.168.1.50',15),field('TCP port (optional)','port','Ping',5),stateLabel);
    const status=document.createElement('small'); status.className='custom-check-status'; status.setAttribute('role','status'); row.append(status); customCheckStatusNodes.set(item.id,status);
    const actions=document.createElement('div'); actions.className='custom-check-actions';
    const label=document.createElement('label'); const visible=document.createElement('input'); visible.type='checkbox'; visible.checked=item.show;
    visible.onchange=()=>{item.show=visible.checked; saveCustomChecks(); renderCustomBadges();}; label.append(visible,document.createTextNode('Show badge'));
    const check=button('Check now',()=>runCustomCheck(item.id,true)); check.type='button';
    const remove=button('Remove',()=>{customChecks=customChecks.filter(entry=>entry.id!==item.id); customCheckResults.delete(item.id); saveCustomChecks(); renderCustomCheckSettings(); renderCustomBadges();}); remove.type='button';
    actions.append(label,check,remove); row.append(actions); container.append(row);
  }
  renderCustomBadges();
}
const addCustomCheck=$('addCustomCheck'); if(addCustomCheck) addCustomCheck.onclick=()=>{
  customChecks.push({id:Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,10),name:'',ip:'',port:'',state:'online',show:true});
  saveCustomChecks(); renderCustomCheckSettings(); $('customCheckSettings')?.lastElementChild?.querySelector('input')?.focus();
};
const remoteChecksReady=typeof remoteConfigReady!=='undefined'
  ? remoteConfigReady.then(()=>applyRemoteChecks(remoteConfig)) : Promise.resolve();

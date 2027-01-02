let setupPage=0, setupScanTimer=null, setupScanId=0, pairToken='', pairTimer=null, pairBusy=false, pairPending=null;
const pairStorageKey='prkey-pair-session';
function savePairSession(){
  try{if(pairToken) localStorage.setItem(pairStorageKey,JSON.stringify({token:pairToken,deviceType:$('setupDeviceType').value})); else localStorage.removeItem(pairStorageKey);}catch{}
}
const setupMac=value=>value.trim().toUpperCase().replaceAll('-',':');
const validMac=value=>/^([A-F0-9]{2}:){5}[A-F0-9]{2}$/.test(value) && !['00:00:00:00:00:00','FF:FF:FF:FF:FF:FF'].includes(value);
const setupIsTv=()=>$('setupDeviceType').value==='tv';
function setupFields(){return {device_type:$('setupDeviceType').value,ip:$('setupIp').value.trim(),delay:$('setupDelay').valueAsNumber,controller:setupMac($('setupControllerMac').value),console:setupMac($('setupConsoleMac').value)};}
let lastSetupDeviceType=$('setupDeviceType')?.value||'ps5';
function setupDeviceChanged(){
  const changed=lastSetupDeviceType!==$('setupDeviceType').value;
  if(changed) $('setupKnown').replaceChildren();
  if(changed && setupIsTv()){
    $('setupIp').value=''; $('setupControllerMac').value=''; $('setupConsoleMac').value='';
  }
  lastSetupDeviceType=$('setupDeviceType').value;
  $('setupPs5Network').hidden=setupIsTv(); $('setupTvIntro').hidden=!setupIsTv();
  document.querySelector('[data-setup-step="1"]').hidden=setupIsTv();
  const keyboardStep=document.querySelector('[data-setup-step="2"]');
  keyboardStep.querySelector('.setup-step-index').textContent=setupIsTv()?'2':'3';
  keyboardStep.lastChild.textContent=setupIsTv()?'Keyboard':'Keyboard';
  $('setupPairInstructions').textContent=setupIsTv()?'On your TV, open Settings → Remotes & Accessories (the name may vary). Start pairing here, then select the keyboard on the TV.':'On your PS5, open Settings → Accessories → General → Bluetooth Accessories. Start pairing here, then select this server’s keyboard on the PS5.';
}
$('setupDeviceType').onchange=setupDeviceChanged;
function showSetupPage(index){
  if(pairToken) return;
  setupPage=Math.max(0,Math.min(2,index));
  if(setupIsTv() && setupPage===1) setupPage=2;
  ['setupConsole','setupController','setupKeyboard'].forEach((id,i)=>$(id).hidden=i!==setupPage);
  $('setupBack').hidden=setupPage===0; $('setupNext').textContent=setupPage===2?'Save setup':'Continue';
  document.querySelectorAll('[data-setup-step]').forEach((button,i)=>button.setAttribute('aria-current',i===setupPage?'step':'false'));
  if(setupPage===2) checkSetupKeyboard();
}
document.querySelectorAll('[data-setup-step]').forEach(button=>button.onclick=()=>showSetupPage(Number(button.dataset.setupStep)));
$('setupBack').onclick=()=>showSetupPage(setupIsTv() && setupPage===2?0:setupPage-1);
$('setupNext').onclick=()=>perform(async()=>{
  const fields=setupFields(); $('setupNotice').textContent='';
  if(setupPage===0 && !setupIsTv() && (!fields.ip || !Number.isInteger(fields.delay) || fields.delay<1 || fields.delay>180)){ $('setupNotice').textContent='Enter the PS5 IP and a boot delay from 1–180 seconds.'; return; }
  if(setupPage===1 && !validMac(fields.controller)){ $('setupNotice').textContent='Find or enter the paired controller Bluetooth address.'; return; }
  if(setupPage<2){showSetupPage(setupIsTv()?2:setupPage+1);return;}
  if(!validMac(fields.console) || (!setupIsTv() && (!validMac(fields.controller) || fields.console===fields.controller))){$('setupNotice').textContent=setupIsTv()?'Pair the TV keyboard first.':'Enter different valid PS5 and controller Bluetooth addresses.';return;}
  await call('/setup',fields); document.documentElement.dataset.deviceType=fields.device_type; applyDeviceCheckDefaults(fields.device_type); void loadDevices(); $('setupNotice').textContent='Setup saved.'; show('Setup saved.');
});
$('setupCheck').onclick=()=>perform(async()=>{ const info=await call('/setup/check',{ip:$('setupIp').value.trim(),delay:$('setupDelay').valueAsNumber}); $('setupCheckResult').textContent='Console: '+info.power+' · '+info.adapter; });
function setupChoices(devices){
  const out=$('setupDevices'); out.replaceChildren();
  if(!devices.length){out.textContent='No controller found. Try a USB data cable or enter the address manually.';return;}
  devices.forEach(device=>out.append(button(device.model+' · '+device.address,()=>{ $('setupControllerMac').value=device.address; out.textContent='Controller address selected.'; stopSetupScan(); })));
}
$('setupUsb').onclick=()=>perform(async()=>{const data=await call('/setup/controllers'); setupChoices(data.devices);});
async function stopSetupScan(){ ++setupScanId; clearTimeout(setupScanTimer); $('setupScanStop').hidden=true; $('setupScan').disabled=false; try{await call('/setup/controllers',{action:'stop'});}catch{} }
$('setupScanStop').onclick=()=>stopSetupScan();
$('setupScan').onclick=()=>perform(async()=>{
  const id=++setupScanId; $('setupScan').disabled=true; $('setupScanStop').hidden=false; $('setupDevices').textContent='Scanning for up to 18 seconds…';
  async function poll(action){
    try{const data=await call('/setup/controllers',{action}); if(id!==setupScanId)return;
      if(data.devices.length || !data.active) setupChoices(data.devices);
      if(data.error) $('setupDevices').textContent=data.error;
      if(data.active) setupScanTimer=setTimeout(()=>poll('status'),900); else { $('setupScan').disabled=false; $('setupScanStop').hidden=true; }
    }catch(error){if(id===setupScanId){$('setupScan').disabled=false;$('setupScanStop').hidden=true;$('setupDevices').textContent=error.message;}}
  }
  await poll('start');
});
async function checkSetupKeyboard(){
  try{const info=await call('/setup/keyboard'); $('setupPair').disabled=!info.available || !info.powered;
    $('setupPairState').textContent=info.paired?'Adapter keyboard profile is ready. Pair it with this '+(setupIsTv()?'TV':'PS5')+' or enter its saved target address.':!info.available?'Keyboard pairing service is unavailable. Enter an existing target address or check installation.':!info.powered?'Bluetooth adapter is not powered.':'Keyboard ready: '+(info.name||'Press Rehearsal Keyboard');
    const known=$('setupKnown'); known.replaceChildren(); if(!setupIsTv()) (info.consoles||[]).forEach(mac=>known.append(button('Use saved PS5 · '+mac,()=>{$('setupConsoleMac').value=mac;})));
  }catch(error){$('setupPairState').textContent=error.message;}
}
$('setupKeyboardCheck').onclick=checkSetupKeyboard;
async function setupPairRequest(action,extra={}){
  if(pairBusy){
    // Do not drop explicit input while a status poll is in flight. Cancel takes
    // precedence over an earlier code or confirmation request.
    if(action!=='status' && (action==='cancel' || pairPending?.action!=='cancel')) pairPending={action,extra};
    return;
  }
  pairBusy=true; clearTimeout(pairTimer);
  try{const event=await call('/setup/pair',{action,token:pairToken,...extra}); if(event.token){pairToken=event.token;savePairSession();}
    if(action==='code' && !['code','error'].includes(event.phase) && $('setupPin').value===extra.code) $('setupPin').value='';
    const messages={starting:'Preparing Bluetooth…',waiting:setupIsTv()?'Select the keyboard on your TV.':'Select the keyboard on the PS5.',code:'Enter the code shown on the TV.',confirm:'Confirm the pairing request from '+(event.address||'your device')+' if you initiated it on the TV.',verifying:'Waiting for confirmation…',closing:'Closing pairing…',paired:'Keyboard paired. Save setup to use this address.',cancelled:'Pairing cancelled.',timeout:'Pairing timed out.',error:'Pairing failed.'};
    $('setupPairState').textContent=event.message||messages[event.phase]||event.phase;
    if(event.phase==='paired' && event.address) $('setupConsoleMac').value=event.address;
    $('setupPairCode').hidden=event.phase!=='code';
    $('setupPairConfirm').hidden=event.phase!=='confirm';
    if(['starting','waiting','code','confirm','verifying','closing'].includes(event.phase)){ $('setupPairCancel').hidden=false; $('setupNext').disabled=true; pairTimer=setTimeout(()=>setupPairRequest('status'),700); }
    else {pairToken=''; savePairSession(); $('setupPairCancel').hidden=true; $('setupNext').disabled=false;}
  }catch(error){
    $('setupPairState').textContent=error.message;
    if(pairToken && !error.message.includes('session expired')){ $('setupPairCancel').hidden=false; pairTimer=setTimeout(()=>setupPairRequest('status'),1500); }
    else {pairToken='';savePairSession();$('setupPairCancel').hidden=true;$('setupNext').disabled=false;}
  }
  finally{
    pairBusy=false;
    if(pairPending){const pending=pairPending; pairPending=null; if(pairToken) void setupPairRequest(pending.action,pending.extra);}
  }
}
$('setupPair').onclick=()=>{const mac=setupIsTv()?'':setupMac($('setupConsoleMac').value); if(mac && !validMac(mac)){ $('setupPairState').textContent='Clear the console address or enter a valid one.';return;} setupPairRequest('start',{console:mac,device_type:setupIsTv()?'tv':'ps5'});};
$('setupPairCancel').onclick=()=>setupPairRequest('cancel');
$('setupPairConfirm').onclick=()=>setupPairRequest('confirm');
$('setupSendPin').onclick=()=>{const code=$('setupPin').value; if(!/^\d{6}$/.test(code)){ $('setupPairState').textContent='Enter all six digits.'; return; } setupPairRequest('code',{code});};
call('/setup').then(config=>{
  let saved=null; try{saved=JSON.parse(localStorage.getItem(pairStorageKey)||'null');}catch{}
  document.documentElement.dataset.deviceType=config.device_type||'ps5'; applyDeviceCheckDefaults(config.device_type||'ps5'); $('setupDeviceType').value=saved?.deviceType||config.device_type||'ps5'; setupDeviceChanged(); $('setupIp').value=config.ip||''; $('setupDelay').value=config.delay??20; $('setupControllerMac').value=config.controller||''; $('setupConsoleMac').value=config.console||'';
  showSetupPage(saved?.token?2:0);
  if(saved?.token){pairToken=saved.token; document.querySelector('[data-view="pair"]').click(); setupPairRequest('status');}
  else if(!config.console || (config.device_type!=='tv' && (!config.ip || !config.controller))) document.querySelector('[data-view="pair"]').click();
}).catch(error=>{ $('setupNotice').textContent=error.message; });

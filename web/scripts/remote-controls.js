document.querySelectorAll('[data-key]').forEach(bindKeyControl);
async function loadDevices(){
  const result=await call('/devices');
  const previous=availableDevices.find(device=>device.selected)?.id;
  availableDevices=result.devices||[];
  if(previous && previous!==availableDevices.find(device=>device.selected)?.id){
    lastObservedHealth=null;
    refreshHealth.pending=null;
  }
  const select=$('remoteDevice'); select.replaceChildren();
  const badges=$('remoteDevices'); badges.replaceChildren();
  if(!availableDevices.length) {
    select.append(option('Add a device in Pair',''));
    const empty=document.createElement('small'); empty.className='device-empty'; empty.textContent='Add a device in Pair'; badges.append(empty);
  } else {
    for(const device of availableDevices) select.append(option(device.name,device.id));
    for(const device of availableDevices){
      const badge=document.createElement('button');
      badge.type='button'; badge.className='device-badge'; badge.textContent=device.name;
      badge.setAttribute('aria-pressed',String(!!device.selected));
      if(device.selected) badge.classList.add('selected');
      badge.title='Select device';
      if(device.selected){
        const activate=direct=>{
          const config=deviceButtonConfig;
          if(config.mode==='conditional') return runConditionalAction(config,direct);
          if(config.mode==='key' || config.mode==='macro') return runAssignedAction(config,direct);
          if(config.check && config.check!==BUILTIN_PS5_CHECK) return runCustomCheck(config.check,true,true);
          return refreshHealth(true);
        };
        badge.onclick=()=>perform(()=>activate(false));
        bindHoldAction(badge,()=>activate(true),()=>['conditional','macro'].includes(deviceButtonConfig.mode));
      }else badge.onclick=()=>perform(()=>changeDevice('select',device.id));
      badges.append(badge);
    }
  }
  if(typeof renderActiveDeviceState==='function' && typeof customChecks!=='undefined') renderActiveDeviceState();
  const selected=availableDevices.find(device=>device.selected);
  select.value=selected?.id||'';
  select.disabled=!selected;
  const rename=$('renameDevice'); if(rename) rename.hidden=!selected;
}
let switchingDevice=false;
async function changeDevice(action,address){
  if(!address || switchingDevice) return;
  switchingDevice=true;
  keyQueueGeneration++;
  keyQueue.length=0;
  lastSentKey=null;
  lastObservedHealth=null;
  refreshHealth.pending=null;
  try{
    const result=await call('/devices',{action,device:address});
    applyActiveDevice(result.setup||{});
    await loadDevices();
  }finally{
    switchingDevice=false;
    void refreshHealth();
  }
}
function applyActiveDevice(config){
  const oldType=document.documentElement.dataset.deviceType||'ps5';
  document.documentElement.dataset.deviceType=config.device_type||'ps5';
  if(oldType!==(config.device_type||'ps5')) applyDeviceCheckDefaults(config.device_type||'ps5');
  $('setupDeviceType').value=config.device_type||'ps5'; setupDeviceChanged();
  $('setupIp').value=config.ip||''; $('setupDelay').value=config.delay??20;
  $('setupControllerMac').value=config.controller||''; $('setupConsoleMac').value=config.console||'';
}
const renameDevice=$('renameDevice');
if(renameDevice) renameDevice.onclick=()=>perform(async()=>{
  const device=availableDevices.find(item=>item.selected); if(!device) return;
  const name=prompt('Name this device',device.name);
  if(name===null || !name.trim() || name.trim()===device.name) return;
  await call('/devices',{action:'rename',device:device.id,name:name.trim()}); await loadDevices(); show('Device renamed.');
});
$('remoteDevice').onchange=()=>perform(async()=>{try{await changeDevice('select',$('remoteDevice').value);}catch(error){await loadDevices();throw error;}});
void loadDevices().catch(error=>show(error.message));
function sendRemoteShortcut(kind){ return perform(async()=>{if(recordingFinishing) throw Error('Finishing recording…');const result=await call('/shortcut/'+kind,{});show(inputVerb(result)+(kind==='home'?'Go Home':'PS / Control Center'));}); }
document.querySelectorAll('[data-shortcut]').forEach(control=>control.onclick=()=>sendRemoteShortcut(control.dataset.shortcut));
const shortcutDefaults=['escape','options','create'];
function persistRemoteConfig(value){
  if(typeof saveRemoteConfig==='function') return saveRemoteConfig(value);
  try{localStorage.setItem('prkey-remote-shortcuts-v1',JSON.stringify(value));}catch{}
  return Promise.resolve();
}
const deviceButtonCheck=$('deviceButtonCheck'), deviceButtonMacro=$('deviceButtonMacro'), deviceButtonMode=$('deviceButtonMode'), deviceButtonKey=$('deviceButtonKey');
const BUILTIN_PS5_CHECK='builtin:ps5';
const deviceButtonConditional=$('deviceButtonConditional'), deviceButtonReachable=$('deviceButtonReachable'), deviceButtonUnavailable=$('deviceButtonUnavailable');
let deviceButtonConfig={check:'',mode:'none',macro:'',key:'home',reachable:{mode:'none',macro:'',key:'home'},unavailable:{mode:'none',macro:'',key:'home'}};
function actionValue(action){
  if(!action || action.mode==='none') return '';
  return action.mode==='macro' && action.macro ? 'macro:'+action.macro : action.mode==='key' && action.key ? 'key:'+action.key : '';
}
function actionFromValue(value){
  const [mode,...rest]=String(value||'').split(':');
  return mode==='macro' ? {mode,macro:rest.join(':'),key:'home'} : mode==='key' ? {mode,macro:'',key:rest.join(':')} : {mode:'none',macro:'',key:'home'};
}
function fillActionPicker(select, macros, action){
  if(!select) return;
  const current=actionValue(action);
  select.replaceChildren(option('No action',''));
  const macroGroup=document.createElement('optgroup'); macroGroup.label='Saved macros';
  macros.forEach(name=>macroGroup.append(option('Run '+name,'macro:'+name)));
  if(current.startsWith('macro:') && !macros.includes(action.macro)) macroGroup.append(option('Missing: '+action.macro,current));
  select.append(macroGroup);
  const keyGroup=document.createElement('optgroup'); keyGroup.label='Remote keys';
  ['home','control-center','enter','escape','options','create'].forEach(key=>keyGroup.append(option(key==='home'?'Home':key==='control-center'?'PS / Control Center':shortcutLabel(key), 'key:'+key)));
  select.append(keyGroup); select.value=current;
}
function runAssignedAction(action,direct=false){
  if(!action || action.mode==='none') { show('No action is configured for this state.'); return; }
  if(action.mode==='macro'){
    if(!action.macro || !names.includes(action.macro)){
      show('Choose an available macro in Remote → Customize.');
      return;
    }
    return direct ? runMacroDirect(action.macro) : runMacro(action.macro);
  }
  if(action.mode==='key' && action.key) return ['home','control-center'].includes(action.key) ? sendRemoteShortcut(action.key) : sendKey(action.key);
  show('The selected conditional action is unavailable.');
}
const pendingChoices=new Set();
async function runConditionalAction(config, direct=false){
  if(!config || haltPending || switchingDevice) return;
  // The device and a macro button can share the same pending decision.
  const choice=JSON.stringify([keyQueueGeneration,config.check,actionValue(config.reachable),actionValue(config.unavailable)]);
  if(pendingChoices.has(choice)) return;
  pendingChoices.add(choice);
  try { await dispatchConditionalAction(config,direct); }
  finally { pendingChoices.delete(choice); }
}
async function dispatchConditionalAction(config,direct){
  if(!config?.check) { show('Link a check before using conditional actions.'); return; }
  const generation=keyQueueGeneration;
  const target=availableDevices.find(device=>device.selected)?.id;
  let status;
  if(config.check===BUILTIN_PS5_CHECK){
    if(document.documentElement.dataset.deviceType!=='ps5'){
      show('PS5 availability requires an active PS5. No action was run.');
      return;
    }
    if(!lastObservedHealth || Date.now()-lastObservedHealth.observedAt>30000){
      // Join startup's power request without waiting for optional HEN detection.
      void refreshHealth();
      await refreshHealth.pending?.catch(()=>{});
    }
    status=lastObservedHealth?.power==='online'?'reachable':lastObservedHealth?.power==='offline'?'unreachable':null;
  }else{
    const result=await runCustomCheck(config.check,true,true);
    status=['reachable','unreachable'].includes(result?.status)?result.status:null;
  }
  if(generation!==keyQueueGeneration || haltPending || target!==availableDevices.find(device=>device.selected)?.id) return;
  // Editing or removing the assignment while a probe is pending cancels that press.
  if(config!==deviceButtonConfig && !macroButtons.some(item=>item.conditional===config)) return;
  if(!status) { show('Conditional check unavailable; no action was run.'); return; }
  const branch=status==='reachable'?config.reachable:config.unavailable;
  return runAssignedAction(branch,direct);
}
let remoteChecks=[];
function refreshRemoteChecks(){
  remoteChecks=customChecks.filter(customCheckValid);
  renderDeviceButtonConfig();
  renderMacroButtons();
}
function fillCheckPicker(select, current=''){
  select.replaceChildren(option('No linked check',''));
  if(document.documentElement?.dataset.deviceType!=='tv'){
    select.append(option('PS5 availability (built-in)',BUILTIN_PS5_CHECK));
  }else if(current===BUILTIN_PS5_CHECK){
    select.append(option('PS5 availability (unavailable)',current));
  }
  remoteChecks.forEach(item=>select.append(option(item.name,item.id)));
  if(current && current!==BUILTIN_PS5_CHECK && !remoteChecks.some(item=>item.id===current)){
    // Never turn an unresolved choice into an unconditional action on the next edit.
    select.append(option('Missing check: '+current,current));
  }
  select.value=current;
}
function renderDeviceButtonConfig(){
  if(!deviceButtonCheck||!deviceButtonMacro)return;
  fillCheckPicker(deviceButtonCheck,deviceButtonConfig.check);
  deviceButtonMacro.replaceChildren(option('Choose a macro',''),...names.map(name=>option('Run '+name,name)));
  const macro=deviceButtonConfig.macro;
  if(macro && !names.includes(macro)) deviceButtonMacro.append(option('Missing: '+macro,macro));
  fillActionPicker(deviceButtonReachable,names,deviceButtonConfig.reachable);
  fillActionPicker(deviceButtonUnavailable,names,deviceButtonConfig.unavailable);
  deviceButtonMacro.value=macro; deviceButtonMode.value=deviceButtonConfig.mode; deviceButtonKey.value=deviceButtonConfig.key;
  if(deviceButtonConditional) {
    const visible=deviceButtonConfig.mode==='conditional';
    deviceButtonConditional.hidden=!visible;
    deviceButtonConditional.setAttribute('aria-hidden',String(!visible));
  }
  const macroWrap=$('deviceButtonMacroWrap'), keyWrap=$('deviceButtonKeyWrap');
  if(macroWrap) {
    const visible=deviceButtonConfig.mode==='macro';
    macroWrap.hidden=!visible;
    macroWrap.setAttribute('aria-hidden',String(!visible));
  }
  if(keyWrap) {
    const visible=deviceButtonConfig.mode==='key';
    keyWrap.hidden=!visible;
    keyWrap.setAttribute('aria-hidden',String(!visible));
  }
}
function saveDeviceButtonConfig(){deviceButtonConfig={...deviceButtonConfig,check:deviceButtonCheck?.value||'',mode:deviceButtonMode?.value||'none',macro:deviceButtonMacro?.value||'',key:deviceButtonKey?.value||'home',reachable:actionFromValue(deviceButtonReachable?.value),unavailable:actionFromValue(deviceButtonUnavailable?.value)};saveShortcuts();renderDeviceButtonConfig();renderActiveDeviceState();}
const shortcutNames={enter:'× Cross',backspace:'○ Circle',triangle:'△ Triangle',square:'□ Square',pause:'PS',ps:'PS',escape:'Esc',options:'Options',create:'Create',volume_down:'Vol −',volume_up:'Vol +',mute:'Mute'};
const powerRow=$('remotePower');
const macroRow=$('remoteMacroRow');
const powerControls=[...powerRow.querySelectorAll('[data-power-shortcut]')];
const powerOptions=[...$('remoteSettings').querySelectorAll('[data-power-option]')];
const powerOrder=['power_off','power_only','power_flow','power_toggle','power_toggle_boot'];
const normalPowerSlots=powerOrder.length-1;
const toggleShortcuts=['power_toggle','power_toggle_boot'];
const controllerDeck=$('controllerDeck');
const controllerLayout=$('controllerLayout');
const controllerScale=$('controllerScale');
const facePad=$('facePad');
const faceLayout=$('faceLayout');
const healthChecks={bluetooth:$('checkBluetooth'),console:$('checkConsole'),hen:$('checkHen')};
let consolePower='unknown';
let shortcutKeys=[...shortcutDefaults];
let powerSlots=powerOrder.map(()=>null);
let controllerLayoutMode='side';
let controllerScaleValue=1;
let faceSwap=false;
const psHealthVisibility={bluetooth:true,console:true,hen:false};
const tvHealthVisibility={bluetooth:true,console:false,hen:false};
let healthVisibility=psHealthVisibility;
let tvNavigationVisible=true;
let tvExtraControlsVisible=true;
let tvNumberPadVisible=false;
const tvNavigation=$('remote').querySelector('.tv-actions');
const tvExtraControls=$('remote').querySelector('.tv-extra-controls');
const tvNumberPad=$('tvNumberPad');
const showTvNavigation=$('showTvNavigation');
const showTvExtraControls=$('showTvExtraControls');
const showTvNumberPad=$('showTvNumberPad');
const macroIcons={
  bolt:{label:'Lightning',color:'#f6d890',path:'<path d="M13 3 5 13h6l-1 8 9-10h-6z"/>'},
  power:{label:'Power',color:'#a4e7ce',path:'<path d="M12 3v8m5.3-5.3a8 8 0 1 1-10.6 0"/>'},
  stop:{label:'Stop',color:'#ffb0bc',path:'<rect x="5" y="5" width="14" height="14" rx="3"/>'},
  toggle:{label:'Toggle',color:'#c2b6ff',path:'<path d="M20 10a8 8 0 0 0-13.5-4L4 8m0-4v4h4m-4 6a8 8 0 0 0 13.5 4l2.5-2m0 4v-4h-4"/>'},
  play:{label:'Play',color:'#a4e7ce',path:'<path d="m8 5 11 7-11 7z"/>'},
  star:{label:'Star',color:'#f6d890',path:'<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z"/>'},
  spark:{label:'Sparkle',color:'#c2b6ff',path:'<path d="m12 3 2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z"/>'},
  moon:{label:'Moon',color:'#c2b6ff',path:'<path d="M20.9 13A9 9 0 0 1 11 3.1 9 9 0 1 0 20.9 13z"/>'},
  game:{label:'Controller',color:'#a7c7ff',path:'<path d="M7 8h10c2 0 3 1 3.5 3l1 4c.4 2-1 3-2.5 2l-3-2H8l-3 2c-1.5 1-2.9 0-2.5-2l1-4C4 9 5 8 7 8zM7 10v4m-2-2h4m7-1h.01m2 2h.01"/>'},
  home:{label:'Home',color:'#e1e8f4',path:'<path d="M3 10.5 12 3l9 7.5M5.5 9.5V20h13V9.5M9.5 20v-6h5v6"/>'},
  clock:{label:'Clock',color:'#a7c7ff',path:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'},
  refresh:{label:'Refresh',color:'#a4e7ce',path:'<path d="M20 10a8 8 0 0 0-14-4L4 8m0-4v4h4m-4 6a8 8 0 0 0 14 4l2-2m0 4v-4h-4"/>'},
  download:{label:'Download',color:'#a7c7ff',path:'<path d="M12 3v12m-4-4 4 4 4-4M5 18v3h14v-3"/>'},
  settings:{label:'Settings',color:'#e1e8f4',path:'<path d="M4 7h8m4 0h4M4 12h3m4 0h9M4 17h10m4 0h2"/><circle cx="14" cy="7" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="16" cy="17" r="2"/>'},
  tv:{label:'TV',color:'#a7c7ff',path:'<rect x="3" y="5" width="18" height="13" rx="2"/><path d="M8 21h8m-4-3v3"/>'},
  search:{label:'Search',color:'#e1e8f4',path:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4 4"/>'},
  folder:{label:'Folder',color:'#f6d890',path:'<path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'},
  music:{label:'Music',color:'#f2b6df',path:'<path d="M9 18V6l10-2v12M9 10l10-2"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/>'},
  rocket:{label:'Rocket',color:'#f6d890',path:'<path d="M5 15c0-5 5-10 14-11-1 9-6 14-11 14l-3-3zm4 1-3 4-2-2 4-3m3-5h.01M8 9l-4 1-1 3 3 1m9 2-1 4-3 1-1-3"/>'},
  shield:{label:'Shield',color:'#a4e7ce',path:'<path d="M12 3 4 6v5c0 5 3.5 8 8 10 4.5-2 8-5 8-10V6z"/>'},
  lock:{label:'Lock',color:'#ffb0bc',path:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>'},
  unlock:{label:'Unlock',color:'#a4e7ce',path:'<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 7.5-2m-3.5 9v3"/>'},
  wifi:{label:'Wi-Fi',color:'#a7c7ff',path:'<path d="M3 9a14 14 0 0 1 18 0M6 12a9 9 0 0 1 12 0m-9 3a4.5 4.5 0 0 1 6 0m-3 4h.01"/>'},
  link:{label:'Link',color:'#c2b6ff',path:'<path d="M10 13a5 5 0 0 0 7 .5l2-2a5 5 0 0 0-7-7l-1 1m3 5a5 5 0 0 0-7-.5l-2 2a5 5 0 0 0 7 7l1-1"/>'},
  sun:{label:'Sun',color:'#f6d890',path:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19"/>'},
  check:{label:'Check',color:'#a4e7ce',path:'<path d="m4 12 5 5L20 6"/>'},
  timer:{label:'Timer',color:'#a7c7ff',path:'<circle cx="12" cy="13" r="8"/><path d="M12 9v4l3 2M9 2h6m-3 3V2m6 5 2-2"/>'},
  list:{label:'List',color:'#e1e8f4',path:'<path d="M9 6h11M9 12h11M9 18h11M4 6h.01M4 12h.01M4 18h.01"/>'}
};
let macroButtons=[];
function isRegularShortcut(key){
  return typeof key==='string' && (key==='' || key==='control_center' || orderedKeys.includes(key) || /^macro:[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$/.test(key));
}
function compactPowerSlots(){
  if(powerSlots.includes('power_toggle_boot') || !powerSlots[normalPowerSlots]) return;
  powerSlots[powerSlots.indexOf(null)]=powerSlots[normalPowerSlots];
  powerSlots[normalPowerSlots]=null;
}
function applyRemoteConfig(stored){
  if(Array.isArray(stored)){
    shortcutKeys=stored.filter(isRegularShortcut);
    powerSlots=powerOrder.map(kind=>stored.includes(kind)?kind:null);
    return;
  }
  if(!stored || typeof stored!=='object') return;
  if(Array.isArray(stored.shortcuts) && stored.shortcuts.every(isRegularShortcut)) shortcutKeys=[...stored.shortcuts];
  if(Array.isArray(stored.power_slots) && stored.power_slots.length===powerOrder.length && stored.power_slots.every(kind=>kind===null || powerOrder.includes(kind))) powerSlots=[...stored.power_slots];
  if(stored.layout==='stacked' || stored.layout==='side') controllerLayoutMode=stored.layout;
  if(Number.isFinite(stored.controller_scale) && stored.controller_scale>=.8 && stored.controller_scale<=1.2) controllerScaleValue=stored.controller_scale;
  faceSwap=stored.face_swap===true;
  for(const [target, source] of [[psHealthVisibility,stored.health],[tvHealthVisibility,stored.tv_health]]){
    if(source && typeof source==='object') for(const key of Object.keys(target)) if(typeof source[key]==='boolean') target[key]=source[key];
  }
  healthVisibility=(document.documentElement.dataset.deviceType==='tv')?tvHealthVisibility:psHealthVisibility;
  if(Array.isArray(stored.macro_buttons)) macroButtons=stored.macro_buttons.filter(item=>item&&typeof item.macro==='string'&&macroIcons[item.icon]);
  if(stored.device_button && typeof stored.device_button==='object') deviceButtonConfig={...deviceButtonConfig,...stored.device_button};
  if(stored.tv_controls && typeof stored.tv_controls==='object'){
    if(typeof stored.tv_controls.navigation==='boolean') tvNavigationVisible=stored.tv_controls.navigation;
    if(typeof stored.tv_controls.extra_controls==='boolean') tvExtraControlsVisible=stored.tv_controls.extra_controls;
    if(typeof stored.tv_controls.number_pad==='boolean') tvNumberPadVisible=stored.tv_controls.number_pad;
  }
}
if(typeof remoteConfigReady==='undefined'){
  try{applyRemoteConfig(JSON.parse(localStorage.getItem('prkey-remote-shortcuts-v1')||'null'));}catch{}
}
function shortcutLabel(key){ return key==='control_center'?'PS / Control Center (tap)':key.startsWith('macro:')?'Run '+key.slice(6):shortcutNames[key]||labels[key]||key; }
function renderPowerShortcuts(){
  if(macroRow) powerRow.hidden=true;
  const hasLegacy=powerSlots.includes('power_toggle_boot');
  const count=hasLegacy?powerOrder.length:normalPowerSlots;
  powerRow.hidden=!powerSlots.some(Boolean);
  for(const control of powerControls) control.hidden=!powerSlots.includes(control.dataset.powerShortcut);
  const visible=powerSlots.filter(Boolean).map(kind=>powerControls.find(control=>control.dataset.powerShortcut===kind));
  const currentOrder=[...powerRow.children].filter(control=>!control.hidden);
  if(visible.some((control,index)=>control!==currentOrder[index])) powerRow.append(...visible);
  for(const input of powerOptions){
    const kind=input.dataset.powerOption;
    const position=powerSlots.indexOf(kind);
    input.replaceChildren(option('Hidden',''));
    for(let slot=1;slot<=count;slot++) input.append(option('Position '+slot,String(slot)));
    input.value=position<0?'':String(position+1);
    if(kind==='power_toggle_boot') input.closest('label').hidden=!hasLegacy;
  }
}
function renderMacroButtons(){
  if(!macroRow)return;
  macroRow.replaceChildren(); macroRow.hidden=!macroButtons.length;
  $('macroButtonSettings').replaceChildren();
  $('clearMacroButtons').hidden=!macroButtons.length;
  macroButtons.forEach((item,index)=>{
    const conditional=item.conditional||{check:'',reachable:{mode:'none',macro:'',key:'home'},unavailable:{mode:'none',macro:'',key:'home'}};
    const control=document.createElement('button'); control.type='button';
    const icon=macroIcons[item.icon]||macroIcons.bolt;
    control.style.color=icon.color;
    control.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'+icon.path+'</svg>';
    const conditionalReady=!!conditional.check && (actionValue(conditional.reachable)||actionValue(conditional.unavailable));
    control.title=conditionalReady?'Choose an action by check':('Run '+item.macro); control.setAttribute('aria-label',control.title);
    control.disabled=!conditionalReady && !names.includes(item.macro);
    if(!control.disabled) {
      if(conditionalReady){
        control.onclick=()=>perform(()=>runConditionalAction(conditional));
        bindHoldAction(control,()=>runConditionalAction(conditional,true));
      }else bindMacroActivation(control,item.macro);
    }
    macroRow.append(control);
    const row=document.createElement('div'); row.className='macro-button-setting';
    const select=document.createElement('select'); select.append(option('Choose macro',''),...names.map(name=>option(name,name))); select.value=item.macro;
    const picker=document.createElement('details'); picker.className='macro-icon-picker';
    const pickerSummary=document.createElement('summary'); pickerSummary.setAttribute('aria-label','Choose icon for button '+(index+1)+': '+icon.label);
    pickerSummary.style.color=icon.color;
    pickerSummary.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'+icon.path+'</svg>';
    const iconList=document.createElement('div'); iconList.className='macro-icon-list'; iconList.setAttribute('role','group'); iconList.setAttribute('aria-label','Icons for button '+(index+1));
    for(const [iconKey,choice] of Object.entries(macroIcons)){
      const iconButton=document.createElement('button'); iconButton.type='button'; iconButton.title=choice.label; iconButton.setAttribute('aria-label',choice.label); iconButton.setAttribute('aria-pressed',String(item.icon===iconKey)); iconButton.style.color=choice.color;
      iconButton.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'+choice.path+'</svg>';
      iconButton.onclick=()=>{item.icon=iconKey; saveShortcuts(); renderMacroButtons();}; iconList.append(iconButton);
    }
    picker.append(pickerSummary,iconList);
    select.setAttribute('aria-label','Macro for button '+(index+1));
    if(item.macro && !names.includes(item.macro)){ select.append(option('Missing: '+item.macro,item.macro)); select.value=item.macro; }
    select.onchange=()=>{item.macro=select.value; saveShortcuts(); renderMacroButtons();};
    const remove=button('Remove',()=>{macroButtons.splice(index,1); saveShortcuts(); renderMacroButtons();}); remove.type='button';
    const macroLabel=document.createElement('label'); macroLabel.textContent='Macro '+(index+1); macroLabel.append(select);
    const iconLabel=document.createElement('div'); iconLabel.className='macro-icon-field'; iconLabel.textContent='Icon'; iconLabel.append(picker);
    const conditionalPanel=document.createElement('div'); conditionalPanel.className='conditional-action-settings';
    const checkSelect=document.createElement('select'); fillCheckPicker(checkSelect,conditional.check);
    const reachableSelect=document.createElement('select'), unavailableSelect=document.createElement('select');
    fillActionPicker(reachableSelect,names,conditional.reachable);
    fillActionPicker(unavailableSelect,names,conditional.unavailable);
    const checkLabel=document.createElement('label'); checkLabel.textContent='Choose by check'; checkLabel.append(checkSelect);
    const reachableLabel=document.createElement('label'); reachableLabel.textContent='If reachable'; reachableLabel.append(reachableSelect);
    const unavailableLabel=document.createElement('label'); unavailableLabel.textContent='If unavailable'; unavailableLabel.append(unavailableSelect);
    conditionalPanel.append(checkLabel,reachableLabel,unavailableLabel); row.append(macroLabel,iconLabel,conditionalPanel,remove); $('macroButtonSettings').append(row);
    const saveConditional=()=>{item.conditional={check:checkSelect.value,reachable:actionFromValue(reachableSelect.value),unavailable:actionFromValue(unavailableSelect.value)};saveShortcuts();renderMacroButtons();};
    checkSelect.onchange=saveConditional; reachableSelect.onchange=saveConditional; unavailableSelect.onchange=saveConditional;
  });
}
function renderShortcuts(){
  renderPowerShortcuts();
  $('remoteShortcuts').replaceChildren();
  $('shortcutSettings').replaceChildren();
  if(!shortcutKeys.length){
    const empty=document.createElement('small'); empty.className='empty-shortcuts'; empty.textContent='No shortcuts yet. Add one in Customize.';
    $('remoteShortcuts').append(empty);
  }
  shortcutKeys.forEach((key,index)=>{
    const control=document.createElement('button');
    control.type='button'; control.textContent=key?shortcutLabel(key):'Empty';
    if(!key){ control.className='empty-shortcut-slot'; control.textContent=''; control.setAttribute('aria-hidden','true'); }
    const macroName=key.startsWith('macro:')?key.slice(6):'';
    control.disabled=!key || (!!macroName && !names.includes(macroName));
    if(key){
      control.setAttribute('aria-label',control.textContent);
      if(key==='control_center') control.onclick=()=>sendRemoteShortcut('control-center');
      else if(macroName){bindMacroActivation(control,macroName); if(!names.includes(macroName))control.title='This macro is not available.';}
      else {control.dataset.key=key; bindKeyControl(control);}
    }
    $('remoteShortcuts').append(control);
    const label=document.createElement('label'); label.textContent='Slot '+(index+1);
    const select=document.createElement('select');
    select.append(option('Empty',''));
    const keysGroup=document.createElement('optgroup'); keysGroup.label='Keyboard and PlayStation keys';
    keysGroup.append(option('PS / Control Center (tap)','control_center'),...orderedKeys.map(item=>option(shortcutLabel(item),item)));
    const macrosGroup=document.createElement('optgroup'); macrosGroup.label='Saved macros';
    macrosGroup.append(...names.map(name=>option('Run '+name,'macro:'+name)));
    if(macroName && !names.includes(macroName)) macrosGroup.append(option('Missing: '+macroName,key));
    select.append(macrosGroup,keysGroup);
    select.value=key;
    select.onchange=()=>{ shortcutKeys[index]=select.value; saveShortcuts(); renderShortcuts(); };
    label.append(select);
    const remove=button('Remove',()=>{
      shortcutKeys.splice(index,1); saveShortcuts(); renderShortcuts();
      $('addShortcut').focus();
    });
    remove.type='button'; remove.setAttribute('aria-label','Remove shortcut '+(index+1));
    const row=document.createElement('div'); row.className='shortcut-setting';
    row.append(label,remove); $('shortcutSettings').append(row);
  });
}
function saveShortcuts(){ const value={shortcuts:shortcutKeys,power_slots:powerSlots,health:psHealthVisibility,tv_health:tvHealthVisibility,macro_buttons:macroButtons,device_button:deviceButtonConfig,controller_scale:controllerScaleValue,layout:controllerLayoutMode,face_swap:faceSwap,tv_controls:{navigation:tvNavigationVisible,extra_controls:tvExtraControlsVisible,number_pad:tvNumberPadVisible}}; if(typeof customChecks!=='undefined') value.custom_checks=customChecks; void persistRemoteConfig(value); }
function applyDeviceCheckDefaults(type){
  healthVisibility=type==='tv'?tvHealthVisibility:psHealthVisibility;
  renderHealthChecks();
  refreshRemoteChecks();
}
function renderHealthChecks(){
  for(const [key,input] of Object.entries(healthChecks)){ if(!input)continue; input.setAttribute('aria-pressed',String(healthVisibility[key])); input.textContent=(key==='bluetooth'?'BT':key==='console'?'Device status':'HEN')+' · '+(healthVisibility[key]?'Shown':'Hidden'); const badge=$(key==='bluetooth'?'connection':key==='console'?'consoleStatus':'henStatusBadge'); if(badge) badge.hidden=!healthVisibility[key]; }
}
function renderTvControls(){
  if(showTvNavigation) showTvNavigation.checked=tvNavigationVisible;
  if(showTvExtraControls) showTvExtraControls.checked=tvExtraControlsVisible;
  if(showTvNumberPad) showTvNumberPad.checked=tvNumberPadVisible;
  if(tvNavigation) tvNavigation.classList.toggle('tv-control-hidden',!tvNavigationVisible);
  if(tvExtraControls) tvExtraControls.classList.toggle('tv-control-hidden',!tvExtraControlsVisible);
  if(tvNumberPad) tvNumberPad.classList.toggle('tv-control-hidden',!tvNumberPadVisible);
}
if(showTvNavigation) showTvNavigation.onchange=()=>{tvNavigationVisible=showTvNavigation.checked;saveShortcuts();renderTvControls();};
if(showTvExtraControls) showTvExtraControls.onchange=()=>{tvExtraControlsVisible=showTvExtraControls.checked;saveShortcuts();renderTvControls();};
if(showTvNumberPad) showTvNumberPad.onchange=()=>{tvNumberPadVisible=showTvNumberPad.checked;saveShortcuts();renderTvControls();};
for(const [key,input] of Object.entries(healthChecks)) if(input) input.onclick=()=>{healthVisibility[key]=!healthVisibility[key]; saveShortcuts(); renderHealthChecks();};
function renderControllerLayout(){ if(!controllerDeck)return; controllerDeck.classList.toggle('stacked',controllerLayoutMode==='stacked'); if(controllerLayout) controllerLayout.value=controllerLayoutMode; }
function renderControllerScale(){
  const value=Math.max(80,Math.min(120,Math.round(controllerScaleValue*100/5)*5));
  controllerScaleValue=value/100;
  document.documentElement?.style?.setProperty('--controller-scale',String(controllerScaleValue));
  if(controllerScale) controllerScale.value=String(value);
  const output=$('controllerScaleValue'); if(output) output.textContent=value+'%';
}
if(controllerLayout) controllerLayout.onchange=()=>{ controllerLayoutMode=controllerLayout.value==='stacked'?'stacked':'side'; saveShortcuts(); renderControllerLayout(); };
if(controllerScale) controllerScale.oninput=()=>{ controllerScaleValue=Math.max(.8,Math.min(1.2,Number(controllerScale.value)/100)); renderControllerScale(); saveShortcuts(); };
function renderFaceLayout(){ if(!facePad)return; facePad.classList.toggle('swap-face',faceSwap); if(faceLayout) faceLayout.value=faceSwap?'swapped':'standard'; }
if(faceLayout) faceLayout.onchange=()=>{ faceSwap=faceLayout.value==='swapped'; saveShortcuts(); renderFaceLayout(); };
for(const input of powerOptions){
  const kind=input.dataset.powerOption;
  input.onchange=()=>{
    const destination=input.value===''?-1:Number(input.value)-1;
    const current=powerSlots.indexOf(kind);
    if(destination===current) return;
    if(destination<0){
      powerSlots[current]=null;
      compactPowerSlots();
    }else{
      const displaced=powerSlots[destination];
      if(current>=0) powerSlots[current]=displaced;
      else if(displaced!==null) powerSlots[powerSlots.indexOf(null)]=displaced;
      powerSlots[destination]=kind;
    }
    saveShortcuts();
    renderPowerShortcuts();
    if(destination>=0 && toggleShortcuts.includes(kind)) refreshPower();
    if(destination<0 && kind==='power_toggle_boot') powerOptions.find(option=>option.dataset.powerOption==='power_toggle').focus();
  };
}
for(const control of powerControls){
  const kind=control.dataset.powerShortcut;
  bindHoldAction(control,()=>powerShortcut(kind,true));
  control.onclick=async()=>{
    if(toggleShortcuts.includes(kind)){
      control.disabled=true;
      await refreshPower();
      control.disabled=false;
    }
    if(!control.hidden) powerShortcut(kind);
  };
}
$('customizeRemote').onclick=()=>{
  const panel=$('remoteSettings'); panel.hidden=!panel.hidden;
  $('customizeRemote').setAttribute('aria-expanded',String(!panel.hidden));
};
$('addShortcut').onclick=()=>{
  shortcutKeys.push(''); saveShortcuts(); renderShortcuts();
  $('shortcutSettings').lastElementChild.querySelector('select').focus();
};
$('addMacroButton').onclick=()=>{ macroButtons.push({macro:'',icon:'bolt'}); saveShortcuts(); renderMacroButtons(); };
$('clearMacroButtons').onclick=()=>{ macroButtons=[]; saveShortcuts(); renderMacroButtons(); };
$('resetShortcuts').onclick=()=>{ shortcutKeys=[...shortcutDefaults]; powerSlots.fill(null); saveShortcuts(); renderShortcuts(); };
renderShortcuts();
renderMacroButtons();
renderDeviceButtonConfig();
if(deviceButtonCheck) deviceButtonCheck.onchange=saveDeviceButtonConfig;
if(deviceButtonMacro) deviceButtonMacro.onchange=saveDeviceButtonConfig;
if(deviceButtonMode) deviceButtonMode.onchange=saveDeviceButtonConfig;
if(deviceButtonKey) deviceButtonKey.onchange=saveDeviceButtonConfig;
if(deviceButtonReachable) deviceButtonReachable.onchange=saveDeviceButtonConfig;
if(deviceButtonUnavailable) deviceButtonUnavailable.onchange=saveDeviceButtonConfig;
renderControllerLayout();
renderControllerScale();
renderFaceLayout();
renderHealthChecks();
if(typeof remoteConfigReady!=='undefined') remoteConfigReady.then(()=>{applyRemoteConfig(remoteConfig); renderShortcuts(); renderMacroButtons(); renderDeviceButtonConfig(); renderControllerLayout(); renderControllerScale(); renderFaceLayout(); renderHealthChecks(); renderTvControls();});
renderTvControls();

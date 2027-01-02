let macroSubmitting=false, macroLaunch=0;
const unknownMacroOutcome='Macro outcome unknown. Check the device before retrying.';
function macroOptionsPending(name){
  if(macroSavePending && macroSavingName===name){
    show('Wait for the macro save to finish.');
    return true;
  }
  if(name!==current || !savedOptions || JSON.stringify(macroOptions())===JSON.stringify(savedOptions)) return false;
  show('Save or discard changes to the target, wake or safety check before running '+name+'.',5000);
  return true;
}
async function runMacroDirect(name){
  if(macroOptionsPending(name)) return;
  if(haltPending || switchingDevice){ show('Wait for the current action to finish.'); return; }
  if(macroSubmitting || activeJob){
    show('A macro is already in progress. Wait for it to finish or press Halt.');
    return;
  }
  macroSubmitting=true;
  macroLaunch++;
  try{
    const result=await call('/macros/'+encodeURIComponent(name)+'/run',{},15000);
    if(typeof result?.job_id!=='string' || !result.job_id){ show(unknownMacroOutcome); return; }
    activeJob=result.job_id;
    $('stopMacro').disabled=false;
    $('runState').textContent='Running '+name;
    checkJob(activeJob);
    show('Submitted '+name);
  }catch(error){
    show(error.status ? error.message : unknownMacroOutcome);
  }finally{
    macroSubmitting=false;
  }
}
function runMacro(name){
  if(macroOptionsPending(name)) return;
  confirmAction('Run saved macro?', 'Run '+name+' using its configured target, or the active device if none is configured?', 'Run macro', ()=>runMacroDirect(name));
}
// A fast job can replace the pressed button before Android delivers its click.
// Consume that release at the document, even if it lands on a new control.
let suppressHoldClick=false, gestureSequence=0, pointerGeneration;
document.addEventListener('pointerdown',event=>{
  gestureSequence++;
  if(!event.isPrimary){ suppressHoldClick=true; return; }
  const action=event.target.closest?.('[data-hold-action]');
  pointerGeneration=action ? keyQueueGeneration : undefined;
  suppressHoldClick=!!action && (haltPending || switchingDevice);
},true);
document.addEventListener('click',event=>{
  if(!event.detail || event.target.closest?.('#stopMacro')) return;
  if(!suppressHoldClick && (pointerGeneration===undefined || pointerGeneration===keyQueueGeneration)) return;
  suppressHoldClick=false;
  event.preventDefault();
  event.stopImmediatePropagation();
},true);
function bindHoldAction(control,action,enabled=()=>true){
  let timer, pointer;
  control.dataset.holdAction='true';
  const cancel=()=>{
    clearTimeout(timer);
    pointer=undefined;
  };
  control.addEventListener('pointerdown',event=>{
    cancel();
    if(!event.isPrimary || event.button!==0 || !enabled()) return;
    if(haltPending || switchingDevice) return;
    const generation=keyQueueGeneration, gesture=gestureSequence;
    pointer=event;
    timer=setTimeout(()=>{
      cancel();
      if(generation!==keyQueueGeneration || gesture!==gestureSequence || haltPending) return;
      if(!control.isConnected || control.disabled || !control.getClientRects().length ||
         document.hidden || $('confirmAction').open || !enabled()) return;
      suppressHoldClick=true;
      perform(action);
    },600);
  });
  control.addEventListener('pointermove',event=>{
    if(pointer && pointer.pointerId===event.pointerId &&
       Math.hypot(event.clientX-pointer.clientX,event.clientY-pointer.clientY)>10){
      suppressHoldClick=true;
      cancel();
    }
  });
  for(const type of ['pointerup','pointercancel','pointerleave','lostpointercapture']){
    control.addEventListener(type,cancel);
  }
  control.addEventListener('contextmenu',event=>{
    if(enabled()) event.preventDefault();
  });
}
function bindMacroActivation(control,name,onSingle=()=>runMacro(name)){
  let tapTimer, lastTap, tapGeneration;
  bindHoldAction(control,()=>runMacroDirect(name));
  control.onclick=event=>{
    // Keyboard and assistive activations always use the confirmation dialog.
    if(!event?.detail){
      clearTimeout(tapTimer);
      tapTimer=undefined;
      onSingle();
      return;
    }
    const now=performance.now();
    if(haltPending) return;
    if(tapTimer!==undefined && tapGeneration===keyQueueGeneration && now-lastTap<360){
      clearTimeout(tapTimer);
      tapTimer=undefined;
      perform(()=>runMacroDirect(name));
      return;
    }
    lastTap=now;
    tapGeneration=keyQueueGeneration;
    clearTimeout(tapTimer);
    tapTimer=setTimeout(()=>{
      tapTimer=undefined;
      if(tapGeneration===keyQueueGeneration && control.isConnected && control.getClientRects().length) onSingle();
    },360);
  };
}
async function checkJob(id, failures=0){
  if(id!==activeJob) return;
  let job;
  try{
    job=await call('/jobs/'+id,undefined,10000);
  }catch(error){
    if(id!==activeJob) return;
    if(error.status!==404 && failures<2){
      show('Could not check macro status. Retrying…');
      setTimeout(()=>checkJob(id,failures+1),1500);
      return;
    }
    // A restart loses the in-memory job. Never resubmit the macro automatically.
  }
  if(id!==activeJob) return;
  if(job?.poll_results) applyPollResults(job.poll_results);
  if(job?.state==='queued'||job?.state==='running'){
    setTimeout(()=>checkJob(id),500);
    return;
  }
  switch(job?.state){
    case 'failed': show(job.error||job.result?.message||'Macro failed'); break;
    case 'cancelled': show('Macro cancelled.'); break;
    case 'stopped': show(job.result?.message||'All actions halted. Macro ended.'); break;
    case 'done': show(job.result?.message||'Macro finished.'); break;
    default: show(unknownMacroOutcome);
  }
  $('runState').textContent='';
  $('stopMacro').disabled=false;
  activeJob=null;
  if(!$('macros').hidden) void refreshMacroHistory();
  const launch=macroLaunch, generation=keyQueueGeneration;
  try{
    const config=await call('/setup');
    if(launch!==macroLaunch || generation!==keyQueueGeneration || switchingDevice) return;
    const selected=availableDevices.find(device=>device.selected)?.id;
    if(config.console && config.console!==selected){
      if($('pair').hidden) applyActiveDevice(config);
      else {
        document.documentElement.dataset.deviceType=config.device_type||'ps5';
        applyDeviceCheckDefaults(config.device_type||'ps5');
      }
    }
    await loadDevices();
    await refreshHealth(true);
  }catch{}
}
$('stopMacro').onclick=()=>perform(async()=>{
  if(haltPending) return;
  haltPending=true;
  keyQueueGeneration++;
  const cleared=keyQueue.length;
  keyQueue.length=0; lastSentKey=null;
  let result;
  try{result=await call('/macros/stop',{});}finally{haltPending=false;}
    if(result.stopping || result.boot_stopping){
    if(activeJob) $('runState').textContent='Halting actions…';
    else show('Halt requested.');
  }else show(cleared?'Pending inputs cleared.':'No actions are running.');
});

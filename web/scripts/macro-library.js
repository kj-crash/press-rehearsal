function renderReliability(){
  const list=$('reliabilityList'); if(!list) return;
  list.replaceChildren(...reliabilityDraft.map(key=>{
    const remove=button('× '+(labels[key]||key),()=>{ reliabilityDraft=reliabilityDraft.filter(item=>item!==key); renderReliability(); });
    remove.title='Remove '+(labels[key]||key)+' from the reliability set';
    return remove;
  }));
  const dirty=JSON.stringify(reliabilityDraft)!==JSON.stringify(reliabilitySaved);
  $('saveReliability').disabled=!dirty;
  $('reliabilityState').textContent=dirty?'Unsaved reliability changes':'Saved reliability set: '+(reliabilitySaved.map(key=>labels[key]||key).join(', ')||'none');
}
async function loadReliability(){
  if(!$('reliabilityKey') || !$('reliabilityList')) return;
  const data=await call('/settings/reliability');
  reliabilityDraft=[...data.keys]; reliabilitySaved=[...data.keys];
  keyPicker($('reliabilityKey'),orderedKeys.filter(key=>key!=='f24'));
  $('reliabilityKey').value=reliabilityDraft.includes('enter')?'enter':orderedKeys[0];
  renderReliability();
}
function valid(steps){
  const presses=step=>['tap',undefined].includes(step.action)
    ? (step.hen_aware && Number.isInteger(step.hen_base) ? Math.max(step.hen_base,Math.max(0,Math.min(20,step.hen_base+step.no_hen_adjustment))) : Math.max(step.count??1,step.hen_aware?(Object.hasOwn(step,'hen_adjustment')?Math.max(0,Math.min(20,(step.count??1)+step.hen_adjustment)):(step.hen_count??1)):0)) : 0;
  const networkCheck=step=>privateIPv4(step.check_ip) && (!step.check_port || (/^\d+$/.test(String(step.check_port)) && Number(step.check_port)>=1 && Number(step.check_port)<=65535));
  return Array.isArray(steps) && steps.length<=32 && steps.every(step=>step &&
    ['tap','hold','release','text','delay','choose','wait_hen','connect_device','disconnect_device','wake_ps5','choose_check','wait_check','poll_check'].includes(step.action??'tap') &&
    ((step.action??'tap')==='choose' ? ((step.if_hen==='' || names.includes(step.if_hen)) && (step.if_no_hen==='' || names.includes(step.if_no_hen))) :
    step.action==='choose_check' ? (networkCheck(step) && ['',...names].includes(step.if_reachable??'') && ['',...names].includes(step.if_unreachable??'')) :
    ['wait_check','poll_check'].includes(step.action) ? (networkCheck(step) &&
      Number.isFinite(step.timeout??30) && (step.timeout??30)>=1 && (step.timeout??30)<=180 &&
      Number.isFinite(step.poll_interval??1) && (step.poll_interval??1)>=.2 && (step.poll_interval??1)<=60) :
    ['connect_device','disconnect_device'].includes(step.action) ? (validMac(step.device||'')) :
    ['delay','wake_ps5'].includes(step.action??'tap') ? true :
    (step.action??'tap')==='wait_hen' ? (Number.isFinite(step.timeout) && step.timeout>=1 && step.timeout<=900 && ['stop','continue'].includes(step.on_timeout??'stop')) :
    (step.action??'tap')==='text' ? (typeof step.text==='string' && step.text.length>=1 && step.text.length<=64) :
      (typeof step.key==='string' && Number.isInteger(step.count??1) && (step.count??1)>=1 &&
       (step.count??1)<=((step.action??'tap')==='tap'?20:1))) &&
    Number.isFinite(step.wait) && step.wait>=0 && step.wait<=60 &&
    (!Object.hasOwn(step,'halt') || typeof step.halt==='boolean') &&
    (!Object.hasOwn(step,'skip') || typeof step.skip==='boolean') &&
    (!Object.hasOwn(step,'name') || (typeof step.name==='string' && step.name.length<=48)) &&
    (!step.hen_aware || (step.action==='tap' && Number.isInteger(step.hen_count) && (step.hen_count===-1 || (step.hen_count>=1 && step.hen_count<=20)) && (!Object.hasOwn(step,'hen_adjustment') || (Number.isInteger(step.hen_adjustment) && step.hen_adjustment>=-20 && step.hen_adjustment<=20)))) &&
    (!Object.hasOwn(step,'hen_base') || (step.hen_aware && Number.isInteger(step.hen_base) && step.hen_base>=0 && step.hen_base<=20 && Number.isInteger(step.no_hen_adjustment) && step.no_hen_adjustment>=-20 && step.no_hen_adjustment<=20)) &&
    (!Object.hasOwn(step,'duration') || (step.action==='hold' &&
      Number.isFinite(step.duration) && step.duration>0 && step.duration<=60))) &&
    steps.reduce((sum,step)=>sum+presses(step),0)<=80 &&
    steps.reduce((sum,step)=>sum+step.wait+(step.duration??0)+((step.action==='wait_hen')?(step.timeout??15):['wait_check','poll_check'].includes(step.action)?(step.timeout??30):0),0)<=180;
}
let macroListGeneration=0, macroListLatest=Promise.resolve(), macroListReady=false;
async function loadFiles(){
  const generation=++macroListGeneration;
  macroListReady=false;
  $('macroListControls').setAttribute('aria-busy','true');
  $('macroListStatus').textContent='Loading macros…';
  $('macroListRetry').hidden=true;
  $('macroEmpty').hidden=true;
  for(const id of ['macroSelect','openMacro','runSelectedMacro','newMacroSubmit','testRun']) $(id).disabled=true;
  const task=(async()=>{
    try{
      const data=await call('/macros');
      if(generation!==macroListGeneration) return macroListLatest;
      if(!Array.isArray(data.macros) || data.macros.some(name=>typeof name!=='string')) throw Error('Invalid macro list.');
      names=data.macros;
      const selected=$('macroSelect').value;
      $('macroSelect').replaceChildren(...names.map(name=>option(name,name)));
      if(names.includes(current)) $('macroSelect').value=current;
      else if(names.includes(selected)) $('macroSelect').value=selected;
      else $('macroSelect').value=names.find(name=>name!=='boot')??names[0]??'';
      renderLastMacroResult();
      $('macroEmpty').hidden=!!names.length;
      $('testFile').replaceChildren(...names.map(name=>option(name,name)));
      $('apiMacro').replaceChildren(...names.map(name=>option(name,name)));
      apiBuild();
      $('testRun').disabled=!$('testFile').options.length;
      renderShortcuts();
      renderMacroButtons();
      if(typeof renderDeviceButtonConfig==='function') renderDeviceButtonConfig();
      $('macroSelect').disabled=!names.length;
      $('openMacro').disabled=!names.length;
      $('runSelectedMacro').disabled=!names.length;
      $('newMacroSubmit').disabled=false;
      macroListReady=true;
      $('macroListControls').setAttribute('aria-busy','false');
      $('macroListStatus').textContent=names.length?'Macro library loaded.':'';
    }catch(error){
      if(generation!==macroListGeneration) return macroListLatest;
      $('macroEmpty').hidden=true;
      for(const id of ['macroSelect','openMacro','runSelectedMacro','newMacroSubmit','testRun']) $(id).disabled=true;
      $('macroListControls').setAttribute('aria-busy','false');
      $('macroListStatus').textContent='Could not load macros. Check your connection and try again.';
      $('macroListRetry').hidden=false;
      throw error;
    }
  })();
  macroListLatest=task;
  return task;
}
$('macroListRetry').onclick=()=>perform(async()=>{await loadFiles(); openDefaultMacro();});
$('openMacro').onclick=()=>{ const name=$('macroSelect').value; if(name && name!==current && !macroEditRequest) edit(name); };
$('macroSelect').onchange=()=>{
  if($('macroSelect').value) edit($('macroSelect').value);
  renderLastMacroResult();
};
$('runSelectedMacro').onclick=()=>{ if($('macroSelect').value) runMacro($('macroSelect').value); };
const macroOutcomeLabel = {completed:'Completed', stopped:'Stopped', failed:'Failed'};
let macroHistory = [], macroHistoryError = false, macroHistoryLoading = false;
function renderLastMacroResult(){
  const selected=$('macroSelect').value;
  const last=macroHistory.find(run=>run.macro===selected);
  const message=!selected ? '' :
    macroHistoryError ? 'History unavailable' : last ? 'Last run: '+macroOutcomeLabel[last.outcome] : 'No recent run';
  if($('macroLastResult').textContent!==message) $('macroLastResult').textContent=message;
}
async function refreshMacroHistory(){
  if(macroHistoryLoading) return;
  macroHistoryLoading=true;
  try{
    const {runs}=await call('/macro-history');
    if(!Array.isArray(runs)) throw Error('Run history unavailable.');
    if(macroHistoryError || JSON.stringify(runs)!==JSON.stringify(macroHistory)){
      macroHistory=runs;
      const items=runs.map(run=>{
        const item=document.createElement('li');
        const when=run.started_at?new Date(run.started_at).toLocaleString():'';
        const duration=Number.isFinite(run.duration_ms)?' · '+(run.duration_ms<1000?run.duration_ms+' ms':(run.duration_ms/1000).toFixed(1)+' s'):'';
        item.textContent=run.macro+' · '+(when||'time unavailable')+duration+' · '+macroOutcomeLabel[run.outcome];
        return item;
      });
      $('macroHistory').replaceChildren(...items);
    }
    macroHistoryError=false;
  }catch{
    macroHistoryError=true;
  }finally{
    $('macroHistory').hidden=macroHistoryError || !macroHistory.length;
    $('macroHistoryEmpty').hidden=!$('macroHistory').hidden;
    $('macroHistoryEmpty').textContent=macroHistoryError?'Run history unavailable.':'No recent macro runs.';
    renderLastMacroResult();
    macroHistoryLoading=false;
  }
}
setInterval(()=>{ if(!document.hidden && !$('macros').hidden) void refreshMacroHistory(); },5000);
$('newMacro').onsubmit=event=>{
  event.preventDefault();
  perform(async()=>{
    if(!macroListReady) throw Error('Wait for the macro library to load before creating a macro.');
    if(macroSavePending) throw Error('Wait for the current save to finish before creating a macro.');
    if(recordingActive || recordingStarting || recordingFinishing) throw Error('Finish or cancel the recording before creating a macro.');
    const name=$('newName').value.trim();
    if(name.endsWith('.meta')) throw Error('Choose a name that does not end in .meta.');
    if(names.includes(name)) throw Error('A macro with this name already exists.');
    if(current && isDirty()) throw Error('Save the open macro before creating another.');
    await call('/macros/'+encodeURIComponent(name),{steps:[]});
    $('newName').value='';
    await loadFiles();
    await edit(name);
  });
};

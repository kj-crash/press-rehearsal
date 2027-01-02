function consoleSeemsOn(){return ['on','connected via bluetooth','reachable'].includes(consolePower);}
async function refreshPower(){
  try{ consolePower=(await call('/power/status')).power; }catch{ consolePower='unknown'; }
  const status=consolePower==='reachable'?'Console is reachable; power state is uncertain':'Console status: '+consolePower;
  for(const control of powerControls){
    const kind=control.dataset.powerShortcut;
    if(!toggleShortcuts.includes(kind)) continue;
    const next=consoleSeemsOn()?'Power off':kind==='power_toggle_boot'?'Power on with automation':'Power on';
    const description=next+'. '+status;
    control.setAttribute('aria-description',description);
    control.title=description;
  }
}
function powerShortcut(kind,bypass=false){
  if(kind==='power_off' || (['power_toggle','power_toggle_boot'].includes(kind) && consoleSeemsOn())){
    if(!names.includes('power-off')){ show('Create a power-off macro first.'); return; }
    bypass ? perform(()=>runMacroDirect('power-off')) : runMacro('power-off');
    return;
  }
  if(kind==='power_flow' || kind==='power_toggle_boot'){
    if(bypass){
      return perform(async()=>{const result=await call('/power/flow',{}); show(result.message); if(result.running) watchBootFlow();});
    }
    confirmAction('Power on and run boot flow?', 'Wake the console and run the saved boot sequence.', 'Power on + boot flow', async()=>{
      const result=await call('/power/flow',{}); show(result.message);
      if(result.running) watchBootFlow();
    });
    return;
  }
  if(bypass) return perform(async()=>{const result=await call('/power/on',{}); show(result.message);});
  confirmAction('Power on PS5?', 'Send a wake request to the console?', 'Power on', async()=>{
    const result=await call('/power/on',{}); show(result.message);
  });
}
async function watchBootFlow(){
  try{
    const boot=await call('/boot/status');
    $('runState').textContent=boot.status || (boot.active?'Boot flow running…':'');
    if(boot.active){setTimeout(watchBootFlow,2000);return;}
    if(boot.status) show(boot.status);
    $('runState').textContent='';
  }catch(error){show('Could not check boot flow: '+error.message);}
}

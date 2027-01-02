function finishMacroLoad(){
  macroEditRequest=null;
  $('editor').inert=false;
  $('editor').removeAttribute('aria-busy');
  document.querySelector('.library-file-actions').inert=false;
}
function edit(name){
  if(recordingFinishing){ $('macroSelect').value=current; return; }
  if(macroSavePending && name===macroSavingName && current!==name){ show('Wait for the macro save to finish before reopening it.'); $('macroSelect').value=current; return; }
  if((recordingActive || recordingStarting) && recordingTarget && name!==recordingTarget){ show('Finish or cancel the recording before editing another macro.'); $('macroSelect').value=current; return; }
  if(current && isDirty() && !confirm('Discard unsaved changes?')){ $('macroSelect').value=current; return; }
  const request=Symbol();
  macroEditRequest=request;
  $('editor').inert=true;
  $('editor').setAttribute('aria-busy','true');
  document.querySelector('.library-file-actions').inert=true;
  return perform(async()=>{
    const file=await call('/macros/'+encodeURIComponent(name));
    if(macroEditRequest!==request) return;
    // A later selection may win while the device list is still loading.
    const devices=await call('/devices').then(result=>result.devices||[],()=>[]);
    if(macroEditRequest!==request) return;
    editorSession=Symbol();
    current=name;
    $('macroSelect').value=name;
    renderLastMacroResult();
    $('holdHelp').hidden=false;
    draft=file.steps;
    saved=JSON.stringify(draft);
    undoStack=[];
    renderMacroDevices(devices,file.options?.device||'');
    restoreMacroOptions(file.options||{},true);
    savedOptions=macroOptions();
    if(!file.options?.guard_ip){
      delete savedOptions.guard_ip;
      delete savedOptions.guard_port;
    }
    $('filename').textContent=name;
    $('editor').hidden=false;
    setMode(false);
    renderSteps();
  }).finally(()=>{
    if(macroEditRequest===request){
      finishMacroLoad();
      if(current) $('macroSelect').value=current;
      renderLastMacroResult();
      if(recordingReconcilePending){ recordingReconcilePending=false; openDefaultMacro(); }
    }
  });
}
function renderMacroDevices(devices,selected){
  const select=$('macroDevice');
  select.replaceChildren(option('Use active device',''), ...devices.map(device=>option(device.name,device.id)));
  if(selected && !devices.some(device=>device.id===selected)) select.append(option('Unavailable · '+selected,selected));
  select.value=selected;
}
function loadMacroGuardChecks(options,migrate=false){
  const select=$('macroGuardCheck');
  const id=options.guard_check||'', ip=options.guard_ip, port=String(options.guard_port??'');
  const checks=customChecks.filter(customCheckValid).map(item=>({
    ...item, port:item.port?String(Number(item.port)):''
  }));
  const match=checks.find(item=>item.id===id);
  select.replaceChildren(option('No safety check',''),option('PS5 availability (built-in)',BUILTIN_PS5_CHECK));
  for(const item of checks){
    const choice=option(item.name,item.id);
    choice.dataset.ip=item.ip;
    choice.dataset.port=item.port;
    select.append(choice);
  }
  if(id && id!==BUILTIN_PS5_CHECK && (!match || (ip ? match.ip!==ip || match.port!==port : !migrate))){
    // Keep the macro's endpoint even if the browser no longer has that check.
    const original=option(ip?'Macro copy · '+ip:'Missing check · '+id,'snapshot:'+id);
    original.dataset.checkId=id;
    if(ip){
      original.dataset.ip=ip;
      original.dataset.port=port;
    }
    select.append(original);
    original.selected=true;
  }else select.value=id;
  const describe=()=>{
    const choice=select.selectedOptions[0];
    const hint=$('macroGuardHint');
    if(choice.dataset.ip){
      const endpoint=choice.dataset.ip+(choice.dataset.port?':'+choice.dataset.port:' (ping)');
      hint.textContent='Saving copies '+endpoint+' into the macro. Select the check again if its address changes.';
    }else if(choice.dataset.checkId){
      hint.textContent='This macro is blocked. Choose a check and save to restore it.';
    }else hint.textContent='The server checks the required state before running this macro.';
  };
  select.onfocus=()=>loadMacroGuardChecks(macroOptions());
  select.onchange=describe;
  describe();
}
function openDefaultMacro(){
  if($('macros').hidden) return;
  if(recordingActive && recordingTarget){
    if(!names.includes(recordingTarget)){ show('The recorded macro is unavailable. Cancel the recording or restore its target.'); return; }
    if(macroEditRequest){ recordingReconcilePending=true; return; }
    if(current!==recordingTarget){
      if(current && isDirty()){ show('Save or discard this draft, then open the recorded macro.'); return; }
      edit(recordingTarget);
    }
    return;
  }
  const name=$('macroSelect').value;
  if(!current && !macroEditRequest && name) edit(name);
}
function henNumbers(step){
  if(Number.isInteger(step.hen_base) && Number.isInteger(step.no_hen_adjustment)) return [step.hen_base,step.no_hen_adjustment];
  const normal=step.count??1;
  const hen=Object.hasOwn(step,'hen_adjustment') ? Math.max(0,Math.min(20,normal+step.hen_adjustment)) : step.hen_count===-1 ? Math.max(1,normal-1) : (step.hen_count??normal);
  return [hen,normal-hen];
}
function setHenNumbers(step,hen,adjustment){
  step.hen_base=hen; step.no_hen_adjustment=adjustment;
  step.count=Math.max(1,Math.min(20,hen+adjustment));
  step.hen_count=Math.max(1,hen); delete step.hen_adjustment;
}
let draggedStep=null;
const expandedStepOptions=new WeakSet();
// Capture the draft before a field's change handler mutates it. Structural
// controls (move, duplicate and remove) record their own undo snapshots.
$('steps').addEventListener('change',event=>{
  if(event.target.matches('input, select') && event.target.dataset.focusKey!=='move') remember();
},true);
function moveDraftStep(from,to,restoreFocus=false){
  if(from===null || from===to || from<0 || to<0 || from>=draft.length || to>=draft.length) return;
  remember();
  const [step]=draft.splice(from,1);
  draft.splice(to,0,step);
  renderSteps(restoreFocus?{index:to,key:'move'}:null);
}
function renderSteps(focus=null){
  $('steps').replaceChildren();
  draft.forEach((step,index)=>{
    const row=document.createElement('div'); row.className='step'; row.dataset.stepIndex=index;
    row.ondragover=event=>{if(draggedStep!==null){event.preventDefault();event.dataTransfer.dropEffect='move';}};
    row.ondrop=event=>{event.preventDefault();const from=draggedStep;draggedStep=null;moveDraftStep(from,index);};
    const key=document.createElement('select'); key.dataset.focusKey='key';
    const available=orderedKeys.filter(item=>item!=='ps');
    if(typeof step.key==='string' && step.key!=='ps' && !available.includes(step.key)) available.push(step.key);
    keyPicker(key,available);
    const homeOption=option('Home (hold)','ps_home');
    const psOption=[...key.options].find(item=>item.value==='pause');
    if(psOption) key.insertBefore(homeOption,psOption); else key.append(homeOption);
    key.value=step.action==='hold' && ['pause','ps'].includes(step.key) && step.duration===1.5?'ps_home':step.key==='ps'?'pause':step.key;
    if(step.key && !labels[step.key] && key.selectedOptions[0]) key.selectedOptions[0].textContent=step.key;
    key.onchange=()=>{
      if(key.value==='ps_home'){
        step.key='pause'; step.action='hold'; step.duration=1.5; delete step.count;
        delete step.hen_aware; delete step.hen_count; delete step.hen_base; delete step.no_hen_adjustment; delete step.hen_adjustment;
        renderSteps({index,key:'key'});
      }else{ step.key=key.value; step.action??='tap'; sync(); }
    };
    const move=document.createElement('select'); move.dataset.focusKey='move';
    move.setAttribute('aria-label','Move step '+(index+1)+' to slot');
    move.append(option('Move to slot…',''), ...draft.map((_,i)=>option(String(i+1),String(i))));
    move.onchange=()=>{
      if(!move.value) return;
      moveDraftStep(index,Number(move.value),true);
    };
    const heading=document.createElement('div'); heading.className='row';
    const number=document.createElement('strong'); number.textContent='Step '+(index+1);
    const handle=document.createElement('button');
    handle.type='button'; handle.className='drag-handle'; handle.textContent='⋮⋮'; handle.draggable=true;
    handle.title='Drag to reorder'; handle.setAttribute('aria-label','Drag step '+(index+1)+' to reorder');
    handle.ondragstart=event=>{draggedStep=index;event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',String(index));};
    handle.ondragend=()=>{draggedStep=null;};
    const up=button('↑',()=>{ if(index>0){ remember(); [draft[index-1],draft[index]]=[draft[index],draft[index-1]]; renderSteps({index:index-1,key:index>1?'up':'down'}); } });
    up.dataset.focusKey='up';
    up.title='Move step up'; up.setAttribute('aria-label','Move step '+(index+1)+' up'); up.disabled=index===0;
    const down=button('↓',()=>{ if(index<draft.length-1){ remember(); [draft[index],draft[index+1]]=[draft[index+1],draft[index]]; renderSteps({index:index+1,key:index+1<draft.length-1?'down':'up'}); } });
    down.dataset.focusKey='down';
    down.title='Move step down'; down.setAttribute('aria-label','Move step '+(index+1)+' down'); down.disabled=index===draft.length-1;
    const duplicate=button('Duplicate',()=>{remember(); draft.splice(index+1,0,JSON.parse(JSON.stringify(step)));renderSteps({index:index+1,key:'duplicate'});});
    duplicate.dataset.focusKey='duplicate';
    duplicate.className='step-inline-action'; duplicate.title='Duplicate this step';
    const removeStep=button('Remove',()=>{if(!confirm('Remove step '+(index+1)+'?')) return; remember();draft.splice(index,1);renderSteps({index:Math.min(index,draft.length-1),key:'remove'});});
    removeStep.dataset.focusKey='remove';
    removeStep.className='step-inline-action remove-step'; removeStep.title='Remove this step';
    heading.append(number,handle,up,down,duplicate,removeStep);
    if(step.name){
      const actionName=document.createElement('div');
      actionName.className='step-card-name';
      actionName.textContent=step.name;
      actionName.title='Action name';
      row.append(actionName);
    }
    row.append(heading);
    const fields=[];
    const action=document.createElement('select'); action.dataset.focusKey='action';
    action.append(option('Tap','tap'),option('Hold','hold'),option('Release','release'),option('Text','text'),option('Delay','delay'),option('Wake PS5','wake_ps5'));
    action.append(option('Connect device','connect_device'),option('Disconnect device','disconnect_device'),option('Choose by detection','choose'),option('Choose by network check','choose_check'),option('Wait for network check','wait_check'),option('Poll saved check','poll_check'));
    action.value=step.action==='wait_hen'?'delay':(step.action??'tap');
    action.onchange=()=>{
      step.action=action.value;
      if(['connect_device','disconnect_device'].includes(step.action)){
        delete step.key; delete step.count; delete step.duration; delete step.text;
        step.device=availableDevices.find(device=>device.selected)?.id||availableDevices[0]?.id||''; step.wait??=0;
      } else if(step.action==='choose'){
        delete step.key; delete step.count; delete step.duration; delete step.text;
        step.if_hen??=''; step.if_no_hen??=''; step.wait??=0;
      } else if(step.action==='choose_check'){
        delete step.key; delete step.count; delete step.duration; delete step.text;
        step.check_ip??=''; step.if_reachable??=''; step.if_unreachable??=''; step.wait??=0;
      } else if(['delay','wake_ps5','wait_check','poll_check'].includes(step.action)){
        delete step.key; delete step.count; delete step.duration; delete step.text;
        step.wait??=1;
        if(['wait_check','poll_check'].includes(step.action)){ step.check_ip??=''; step.check_port??=''; step.timeout??=30; step.poll_interval??=1; }
      } else if(step.action==='text'){
        delete step.key; delete step.count; delete step.duration;
        step.text??='';
      } else if(step.action==='wait_hen') {
        delete step.key; delete step.count; delete step.duration; delete step.text;
        step.wait??=0; step.timeout??=15;
      } else {
        delete step.text;
        step.key??='up';
      }
      if(step.action!=='hold') delete step.duration;
      if(step.action!=='tap') delete step.count;
      if(step.action!=='tap'){ delete step.hen_aware; delete step.hen_count; delete step.hen_base; delete step.no_hen_adjustment; delete step.hen_adjustment; }
      else step.count??=1;
      renderSteps({index,key:'action'});
      if(step.action==='choose') notifyHenForAction();
    };
    fields.push(['Action',action]);
    if(['delay','wait_hen'].includes(step.action)){
      const delayMode=document.createElement('select'); delayMode.dataset.focusKey='delay';
      delayMode.append(option('Fixed time','delay'),option('Until detection','wait_hen'));
      delayMode.value=step.action;
      delayMode.onchange=()=>{
        step.action=delayMode.value;
        if(step.action==='wait_hen') step.timeout??=15;
        renderSteps({index,key:'delay'});
      };
      fields.push(['Delay type',delayMode]);
    }
    if(['wait_check','poll_check'].includes(step.action)){
      const endpoint={};
      let savedSelect;
      if(step.action==='poll_check'){
        const checks=customChecks.filter(customCheckValid);
        savedSelect=document.createElement('select');
        savedSelect.append(option('Manual address',''),...checks.map(item=>option(item.name,item.id)));
        if(step.check_id && !checks.some(item=>item.id===step.check_id)) savedSelect.append(option('Saved address only',step.check_id));
        savedSelect.value=step.check_id||'';
        savedSelect.onchange=()=>{
          const item=checks.find(check=>check.id===savedSelect.value);
          if(item){
            step.check_id=item.id;
            endpoint.check_ip.value=step.check_ip=item.ip;
            endpoint.check_port.value=step.check_port=item.port;
          }else delete step.check_id;
          sync();
        };
        fields.push(['Saved check',savedSelect]);
      }
      for(const [field,title,placeholder] of [['check_ip','Private IPv4','192.168.1.50'],['check_port','TCP port (optional)','Ping']]){
        const input=document.createElement('input'); input.value=step[field]??''; input.placeholder=placeholder; input.inputMode=field==='check_port'?'numeric':'decimal';
        endpoint[field]=input;
        input.onchange=()=>{
          step[field]=input.value.trim();
          if(savedSelect){ savedSelect.value=''; delete step.check_id; }
          sync();
        };
        fields.push([title,input]);
      }
      const timeout=document.createElement('input'); timeout.type='number'; timeout.min=1; timeout.max=180; timeout.value=step.timeout??30;
      timeout.onchange=()=>{step.timeout=timeout.valueAsNumber;sync();}; fields.push(['Timeout (s)',timeout]);
      if(step.action==='poll_check'){
        const interval=document.createElement('input'); interval.type='number'; interval.min=.2; interval.max=60; interval.step=.1; interval.value=step.poll_interval??1;
        interval.onchange=()=>{step.poll_interval=interval.valueAsNumber;sync();}; fields.push(['Poll every (s)',interval]);
      }
    }
    if(step.action==='choose_check'){
      for(const [field,title] of [['check_ip','Private IPv4'],['check_port','TCP port (optional)'],['if_reachable','If reachable, run'],['if_unreachable','If unavailable, run']]){
        const input=document.createElement(field.startsWith('if_')?'select':'input');
        if(field.startsWith('if_')){
          const choices=names.filter(n=>n!==current);
          input.append(option('Skip',''), ...choices.map(n=>option(n,n)));
          if(step[field] && !choices.includes(step[field])) input.append(option('Missing or unavailable: '+step[field],step[field]));
        }
        input.value=step[field]??''; input.placeholder=field==='check_ip'?'192.168.1.50':field==='check_port'?'Ping':'';
        input.onchange=()=>{step[field]=input.value.trim();sync();}; fields.push([title,input]);
      }
    }
    const nameInput=document.createElement('input');
    nameInput.type='text'; nameInput.maxLength=48; nameInput.value=step.name??''; nameInput.placeholder='Optional action name';
    nameInput.onchange=()=>{ if(nameInput.value){ step.action??='tap'; step.name=nameInput.value; } else delete step.name; sync(); };
    fields.push(['Name',nameInput]);
    if(!['text','delay','choose','wait_hen','connect_device','disconnect_device','wake_ps5','wait_check','poll_check','choose_check'].includes(step.action)) fields.push(['Key',key]);
    if(['connect_device','disconnect_device'].includes(step.action)){
      const select=document.createElement('select');
      select.append(option('Choose a device',''),...availableDevices.map(device=>option(device.name,device.id)));
      if(step.device && !availableDevices.some(device=>device.id===step.device)) select.append(option('Unavailable · '+step.device,step.device));
      select.value=step.device||''; select.onchange=()=>{step.device=select.value;sync();};
      fields.push(['Device',select]);
    }
    if(step.action==='choose'){
      for(const [field,title] of [['if_hen','Detection active: run'],['if_no_hen','Detection inactive: run']]){
        const choices=names.filter(n=>n!==current);
        const select=document.createElement('select'); select.append(option('Skip',''), ...choices.map(n=>option(n,n)));
        if(step[field] && !choices.includes(step[field])) select.append(option('Missing or unavailable: '+step[field],step[field]));
        select.value=step[field]??''; select.onchange=()=>{step[field]=select.value; sync();}; fields.push([title,select]);
      }
    }
    if(step.action==='text'){
      const input=document.createElement('input');
      input.type='text'; input.maxLength=64; input.value=step.text??'';
      input.placeholder='Text to type';
      input.onchange=()=>{ step.text=input.value; sync(); };
      fields.push(['Text',input]);
    }
    if(step.action==='wait_hen'){
      const input=document.createElement('input'); input.type='number'; input.min=1; input.max=180; input.step=1; input.value=step.timeout??15;
      input.onchange=()=>{step.timeout=input.valueAsNumber;sync();};
      fields.push(['Timeout (s)',input]);
      const timeoutChoice=document.createElement('select');
      timeoutChoice.append(option('Stop macro','stop'),option('Continue macro','continue'));
      timeoutChoice.value=step.on_timeout??'stop';
      timeoutChoice.onchange=()=>{step.on_timeout=timeoutChoice.value;sync();};
      fields.push(['On timeout',timeoutChoice]);
    }
    for(const [field,title,max,increment] of [['wait',step.action==='delay'?'Delay (s)':'Wait (s)',60,0.05],['count','Presses',20,1]]){
      if(field==='wait' && step.action==='delay'){
        const input=document.createElement('input');
        input.type='number'; input.min=0; input.max=60; input.step=0.05; input.value=step.wait??0;
        input.onchange=()=>{ step.wait=input.valueAsNumber; sync(); };
        fields.push([title,input]);
        continue;
      }
      if(field==='count' && step.action==='text') continue;
      if(field==='count' && step.action==='delay') continue;
      if(field==='count' && step.action && step.action!=='tap') continue;
      if(field==='wait' && step.action==='delay') continue;
      const input=document.createElement('input');
      input.type='number'; input.min=field==='count' && !step.hen_aware?1:0; input.max=max; input.step=increment;
      input.dataset.focusKey=field;
      input.value=field==='count' && step.hen_aware ? henNumbers(step)[0] : step[field];
      input.onchange=()=>{ if(field==='count' && step.hen_aware){const [,adjustment]=henNumbers(step); setHenNumbers(step,input.valueAsNumber,adjustment); sync(); renderSteps({index,key:'count'});} else {step[field]=input.valueAsNumber; sync();} };
      fields.push([field==='count' && step.hen_aware ? 'Presses (detection active)' : title,input]);
    }
    if((step.action??'tap')==='tap'){
      const henAware=document.createElement('input');
      henAware.type='checkbox'; henAware.checked=step.hen_aware===true; henAware.dataset.focusKey='hen';
      henAware.onchange=()=>{
        const [hen]=henNumbers(step);
        step.hen_aware=henAware.checked;
        if(henAware.checked){step.action??='tap'; step.hen_count??=step.count??1; setHenNumbers(step,step.count??1,0);}
        else {step.count=Math.max(1,hen); delete step.hen_count; delete step.hen_base; delete step.no_hen_adjustment; delete step.hen_adjustment;}
        sync(); renderSteps({index,key:'hen'});
        if(henAware.checked) notifyHenForAction();
      };
      fields.push(['HEN-aware tap',henAware]);
      if(step.hen_aware){
        const adjustment=document.createElement('input');
        const [hen,difference]=henNumbers(step);
        adjustment.type='number'; adjustment.min=-20; adjustment.max=20; adjustment.step=1; adjustment.value=difference;
        adjustment.onchange=()=>{ setHenNumbers(step,hen,adjustment.valueAsNumber); notifyHenForAction(); sync(); };
        fields.push(['Inactive detection adjustment (1 adds, -1 removes)',adjustment]);
      }
    }
    if(step.action==='hold'){
      const input=document.createElement('input');
      input.type='number'; input.min='.05'; input.max='60'; input.step='.05';
      input.placeholder='Until Release';
      input.value=step.duration??'';
      input.onchange=()=>{
        if(input.value==='') delete step.duration;
        else step.duration=input.valueAsNumber;
        if(key.value==='ps_home' && step.duration!==1.5) key.value='pause';
        sync();
      };
      fields.push(['Hold (s)',input]);
    }
    const halt=document.createElement('input');
    halt.type='checkbox'; halt.checked=step.halt===true;
    halt.onchange=()=>{ step.action??='tap'; step.halt=halt.checked; summarizeOptions(); sync(); };
    const skip=document.createElement('input');
    skip.type='checkbox'; skip.checked=step.skip===true;
    skip.onchange=()=>{ step.action??='tap'; step.skip=skip.checked; summarizeOptions(); sync(); };
    const fieldsGrid=document.createElement('div'); fieldsGrid.className='step-fields';
    const extrasGrid=document.createElement('div'); extrasGrid.className='step-fields';
    for(const [title,input] of fields){
      const label=document.createElement('label'); label.append(title,input);
      const extra=title==='Name' || title==='Detection-aware tap' || title.startsWith('Inactive detection adjustment');
      (extra?extrasGrid:fieldsGrid).append(label);
    }
    const actionFlags=document.createElement('div'); actionFlags.className='step-action-flags';
    const haltField=document.createElement('label'); haltField.append('Halt',halt);
    const skipField=document.createElement('label'); skipField.append('Skip',skip);
    actionFlags.append(haltField,skipField); extrasGrid.append(actionFlags);
    row.append(fieldsGrid);
    if(step.action==='wait_hen'){
      const hint=document.createElement('small');
      hint.textContent='Uses the built-in detection setting. Total waits and timeouts are limited to 180 seconds.';
      row.append(hint);
    }
    if(step.action==='text'){
      const hint=document.createElement('small');
      hint.textContent='Release held keys before sending text.';
      row.append(hint);
    }
    const options=document.createElement('details'); options.className='step-options';
    options.open=expandedStepOptions.has(step);
    options.ontoggle=()=>{if(options.open) expandedStepOptions.add(step); else expandedStepOptions.delete(step);};
    const summary=document.createElement('summary');
    function summarizeOptions(){
      const activeOptions=[step.hen_aware?'Detection-aware':'',step.halt?'Halt':'',step.skip?'Skipped':''].filter(Boolean);
      summary.textContent='More options'+(activeOptions.length?' · '+activeOptions.join(', '):'');
    }
    summarizeOptions();
    const management=document.createElement('div'); management.className='row step-management';
    management.append(move);
    options.append(summary,extrasGrid,management); row.append(options);
    $('steps').append(row);
  });
  sync();
  if(focus){
    const row=$('steps').children[focus.index];
    (row?.querySelector('[data-focus-key="'+focus.key+'"]') || $('add')).focus();
  }
}
function sync(){
  $('json').value=format(draft);
  updateEditor();
}
function updateEditor(){
  const dirty=isDirty();
  const editorSummary=advancedMode?'JSON':draft.length+(draft.length===1?' step':' steps');
  const limitIssue=advancedMode?'':macroLimitIssue(draft);
  $('macroSummary').textContent=editorSummary+' · '+(dirty?'Unsaved changes':'Saved')+(limitIssue?' · '+limitIssue:'');
  $('save').disabled=!dirty || macroSavePending;
  if($('saveTop')) $('saveTop').disabled=!dirty || macroSavePending;
  $('discard').disabled=!dirty;
  $('undo').disabled=advancedMode || !undoStack.length;
  $('add').disabled=false;
  $('duplicate').disabled=dirty || macroSavePending;
  $('delete').disabled=macroSavePending;
  $('importMacroButton').disabled=macroSavePending;
  $('restoreMacrosButton').disabled=macroSavePending;
  $('exportMacro').disabled=!current;
  $('json').readOnly=false;
}

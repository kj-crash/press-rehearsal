function updateRecordingControls(state){
  recordingActive=!!state.recording;
  $('recordMacro').disabled=recordingActive || recordingStarting || recordingFinishing;
  $('stopRecording').disabled=!recordingActive || recordingFinishing;
  $('recordSends').disabled=recordingActive || recordingFinishing;
  $('remoteRecording').hidden=!recordingActive;
  $('remoteRecordingMode').textContent=(state.send_keys?'Presses are sent to the active device':'Capture only · no keys are sent')+(recordingTarget?' · Macro: '+recordingTarget:'');
  $('remoteStopRecording').disabled=recordingFinishing;
  $('remoteCancelRecording').disabled=recordingFinishing;
}
let recordingRefreshPending=false;
async function syncRecordingStatus(){
  if(recordingRefreshPending || recordingStarting || recordingFinishing) return;
  recordingRefreshPending=true;
  try{
    const state=await call('/recording');
    if(recordingStarting || recordingFinishing) return;
    const wasActive=recordingActive;
    recordingTarget=state.recording?(state.target||''):'';
    recordingId=state.recording?(state.id||''):'';
    $('recordSends').checked=!!state.send_keys;
    updateRecordingControls(state);
    if(state.recording && !$('macros').hidden) openDefaultMacro();
    if(wasActive && !state.recording) show('Recording ended in another session.');
  }catch{ /* Keep the current controls if status is temporarily unavailable. */ }
  finally{recordingRefreshPending=false;}
}
$('recordMacro').onclick=()=>perform(async()=>{
  if(macroEditRequest){ show('Wait for the macro to load before recording.'); return; }
  if(macroSavePending){ show('Wait for the macro save to finish before recording.'); return; }
  if(!current){ show('Create or open a macro before recording.'); return; }
  if(isDirty()){ show('Save or discard the current draft before recording.'); return; }
  recordingTarget=current; recordingStarting=true;
  $('recordMacro').disabled=true;
  try{
    const state=await call('/recording',{action:'start',send_keys:$('recordSends').checked,target:recordingTarget});
    recordingId=state.id||'';
    lastSentKey=null;
    updateRecordingControls(state);
    document.querySelector('[data-view="remote"]').click();
    $('remoteRecording').scrollIntoView({block:'nearest'});
  }catch(error){ recordingTarget=''; throw error; }
  finally{ recordingStarting=false; $('recordMacro').disabled=recordingActive || recordingFinishing; }
});
async function finishRecording(action){
  if(recordingFinishing) return;
  if(action==='stop' && macroEditRequest){ show('Wait for the macro to load before stopping the recording.'); return; }
  if(action==='stop' && !current){ show('Open a macro to receive the recording, or cancel it.'); return; }
  if(action==='stop' && recordingTarget && current!==recordingTarget){ show('Open the recorded macro before stopping, or cancel the recording.'); return; }
  if(action==='stop' && !recordingTarget && !confirm('This recording has no saved macro target. Attach its captured actions to '+current+'?')) return;
  if(action==='stop' && isDirty()){ show('Save or discard the current draft before replacing it with the recording.'); return; }
  recordingFinishing=true;
  if(action==='stop'){
    $('editor').inert=true;
    $('editor').setAttribute('aria-busy','true');
  }
  updateRecordingControls({recording:true,send_keys:$('recordSends').checked});
  try{
    while(sendingKeys || recordingInFlight) await new Promise(resolve=>setTimeout(resolve,25));
    const result=await call('/recording',{action,target:recordingTarget||(action==='stop'?current:''),id:recordingId});
    recordingTarget='';
    recordingId='';
    lastSentKey=null;
    updateRecordingControls(result);
    document.querySelector('[data-view="macros"]').click();
    if(action==='cancel') show('Recording cancelled.');
    else if(result.steps?.length){
      remember();
      draft=result.steps;
      setMode(false);
      renderSteps();
      const limitIssue=macroLimitIssue(draft);
      show(limitIssue?'Recording kept in draft. '+limitIssue:'Recording stopped. Review the '+result.steps.length+' captured steps, then save.',limitIssue?0:2000);
    }else show('Recording stopped with no steps.');
  }finally{
    $('editor').inert=false;
    $('editor').removeAttribute('aria-busy');
    recordingFinishing=false;
    updateRecordingControls({recording:recordingActive,send_keys:$('recordSends').checked});
  }
}
$('stopRecording').onclick=()=>perform(()=>finishRecording('stop'));
$('remoteStopRecording').onclick=()=>perform(()=>finishRecording('stop'));
$('remoteCancelRecording').onclick=()=>perform(()=>finishRecording('cancel'));
call('/recording').then(state=>{
  if(state.recording){recordingTarget=state.target||''; recordingId=state.id||'';}
  $('recordSends').checked=!!state.send_keys;
  updateRecordingControls(state);
  if(state.recording && !$('macros').hidden) openDefaultMacro();
}).catch(error=>{ $('recordMacro').disabled=false; show('Could not check recording: '+error.message); });

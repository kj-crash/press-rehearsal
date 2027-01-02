 $('add').onclick=()=>{ if(draft.length<32){remember();draft.push({action:'tap',key:'up',count:1,wait:0});renderSteps();} };
$('undo').onclick=undoDraft;
$('save').onclick=()=>perform(async()=>{
  if(macroSavePending || !current) return;
  const steps=advancedMode?readJson():draft;
  const limitIssue=macroLimitIssue(steps);
  if(limitIssue) throw Error(limitIssue);
  if(!valid(steps)) throw Error('Check press counts and waits.');
  const name=current, session=editorSession, options=macroOptions(), submittedJson=advancedMode?$('json').value:null;
  const submitted=JSON.stringify(steps);
  if(document.activeElement===$('save')) (advancedMode?$('json'):$('add')).focus();
  macroSavePending=true; macroSavingName=name; updateEditor();
  try{
    const file=await call('/macros/'+encodeURIComponent(name),{steps:JSON.parse(submitted),options});
    if(editorSession!==session || current!==name){ show('Saved '+name); return; }
    saved=JSON.stringify(file.steps); savedOptions=file.options||options;
    if(advancedMode && submittedJson!==null && $('json').value===submittedJson){ draft=JSON.parse(submitted); $('json').value=format(file.steps); }
    if(!isDirty()) undoStack=[];
    show('Saved '+name+(isDirty()?'. Newer changes are still unsaved.':''));
  }finally{
    macroSavePending=false; macroSavingName=''; updateEditor();
  }
});
$('discard').onclick=()=>{
  if(!current || !isDirty()) return;
  if(!confirm('Discard unsaved changes to '+current+'?')) return;
  draft=JSON.parse(saved);
  undoStack=[];
  restoreMacroOptions(savedOptions);
  renderSteps();
  show('Discarded unsaved changes');
};
const addReliability=$('addReliability'); if(addReliability) addReliability.onclick=()=>{
  const key=$('reliabilityKey').value;
  if(key && !reliabilityDraft.includes(key)){ reliabilityDraft.push(key); renderReliability(); }
};
const saveReliability=$('saveReliability'); if(saveReliability) saveReliability.onclick=()=>perform(async()=>{
  const result=await call('/settings/reliability',{keys:reliabilityDraft});
  reliabilitySaved=[...result.keys]; reliabilityDraft=[...result.keys];
  renderReliability(); show('Saved reliability set');
});
$('duplicate').onclick=()=>perform(async()=>{
  if(macroSavePending) throw Error('Wait for the macro save to finish.');
  const name=prompt('Name for the copy')?.trim();
  if(!name) return;
  if(name.endsWith('.meta')) throw Error('Choose a name that does not end in .meta.');
  if(names.includes(name)) throw Error('A macro with this name already exists.');
  await call('/macros/'+encodeURIComponent(current)+'/duplicate',{name});
  await loadFiles();
  await edit(name);
});
$('exportMacro').onclick=()=>perform(async()=>{if(!current)return;const data=await call('/macros/'+encodeURIComponent(current)+'/export');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));a.download=current+'.prkey.json';a.click();show('Exported '+current);});
$('importMacroButton').onclick=()=>$('importMacro').click();
$('restoreMacrosButton').onclick=()=>$('restoreMacros').click();
$('importMacro').onchange=()=>perform(async()=>{
  const input=$('importMacro'), file=input.files[0]; input.value='';
  if(!file)return;
  if(macroSavePending) throw Error('Wait for the macro save to finish.');
  if(recordingActive || recordingStarting) throw Error('Finish or cancel the recording before importing.');
  if(current && isDirty()) throw Error('Save or discard the current macro draft before importing.');
  const data=JSON.parse(await file.text());
  const name=typeof data?.name==='string'?data.name.trim():'';
  const existing=(await call('/macros')).macros||[];
  if(existing.includes(name) && !confirm('Replace the saved macro '+name+'?')) return;
  const result=await call('/macros/import',{macro:data});
  current=''; await loadFiles(); await edit(result.name); show('Imported '+result.name);
});
const backupSettings=()=>perform(async()=>{const data=await call('/backup');const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));a.download='prkey-backup.json';a.click();show('Backup downloaded. Secrets are excluded.');});
$('backupMacros').onclick=backupSettings;
if($('backupMacrosSettings')) $('backupMacrosSettings').onclick=backupSettings;
$('restoreMacros').onchange=()=>perform(async()=>{
  const input=$('restoreMacros');
  const file=input.files[0];
  input.value='';
  if(!file)return;
  if(macroSavePending) throw Error('Wait for the macro save to finish.');
  if(recordingActive || recordingStarting) throw Error('Finish or cancel the recording before restoring.');
  if(current && isDirty()) throw Error('Save or discard the current macro draft before restoring.');
  const mode=$('restoreMode').value;
  const warning=mode==='replace'
    ? 'Replace the saved macro library and any payload catalog included in the backup? Macros omitted from the backup will be removed.'
    : 'Merge this backup? Matching macro names and payload IDs will be updated. Other entries will be kept.';
  if(!confirm(warning))return;
  const result=await call('/backup/restore',{backup:JSON.parse(await file.text()),mode});
  const previous=current;
  finishMacroLoad();
  current='';
  $('editor').hidden=true;
  await loadFiles();
  if(names.includes(previous)) await edit(previous);
  else openDefaultMacro();
  await Promise.allSettled([loadReliability(),loadHenSettings(),loadPayloads()]);
  const summary=[result.macros_imported.length+' macros restored'];
  if(result.macros_removed.length) summary.push(result.macros_removed.length+' removed');
  if(result.payloads_imported!==null) summary.push(result.payloads_imported+' catalog entries imported');
  if(result.applied_settings.length) summary.push('Settings: '+result.applied_settings.join(', '));
  if(result.skipped_settings.length) summary.push('Skipped: '+result.skipped_settings.join(', '));
  if(result.ignored_sections.length) summary.push('Ignored sections: '+result.ignored_sections.join(', '));
  show(summary.join(' · '));
});
$('delete').onclick=()=>perform(async()=>{
  if(macroSavePending) throw Error('Wait for the macro save to finish.');
  if(recordingActive || recordingStarting) throw Error('Finish or cancel the recording before deleting a macro.');
  if(!confirm('Delete '+current+'?')) return;
  const response=await fetch('/api/v1/macros/'+encodeURIComponent(current),{method:'DELETE'});
  const result=await response.json();
  if(!response.ok) throw Error(result.error || 'Delete failed');
  finishMacroLoad();
  current=''; draft=[]; saved=''; $('editor').hidden=true;
  await loadFiles();
  openDefaultMacro();
  show('Macro deleted');
});
$('advancedMode').onclick=()=>{ if(!advancedMode) setMode(true); };
$('visualMode').onclick=()=>perform(()=>{
  if(!advancedMode) return;
  const next=readJson();
  if(JSON.stringify(next)!==JSON.stringify(draft)) remember();
  draft=next;
  setMode(false);
  renderSteps();
});
$('json').oninput=updateEditor;
if($('saveTop')) $('saveTop').onclick=()=>$('save').click();

for(const id of ['wakeBeforeMacro','wakeTimeout','wakeFixedDelay','macroDevice','macroGuardCheck','macroGuardState','macroGuardIgnore']) $(id).addEventListener('change',updateEditor);

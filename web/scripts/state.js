const $ = id => document.getElementById(id);
let availableDevices=[];
const groups = {
  Common:{up:'↑ Up',down:'↓ Down',left:'← Left',right:'→ Right',enter:'X / Enter', backspace:'Circle / Backspace', escape:'Esc', tab:'Tab', space:'Space', delete:'Del', insert:'Ins', home:'Keyboard Home', end:'End', page_up:'Pg Up', page_down:'Pg Dn', print_screen:'Prt Sc', scroll_lock:'Scr Lk', caps_lock:'Caps', pause:'PS / Pause'},
  Letters:Object.fromEntries([... 'abcdefghijklmnopqrstuvwxyz'].map(key => [key,key.toUpperCase()])),
  Numbers:Object.fromEntries([... '0123456789'].map(key => [key,key])),
  Function:Object.fromEntries(Array.from({length:24}, (_,i) => ['f'+(i+1),'F'+(i+1)])),
  Numpad:{...Object.fromEntries([... '0123456789'].map(key => ['keypad_'+key,'Num '+key])),
    keypad_slash:'Num /',keypad_asterisk:'Num *',keypad_minus:'Num −',keypad_plus:'Num +',keypad_enter:'Num Enter',keypad_decimal:'Num .'},
  Symbols:{minus:'−',equals:'=',left_bracket:'[',right_bracket:']',backslash:'Backslash',semicolon:';',apostrophe:"'",grave:'Backtick',comma:',',period:'.',slash:'/'},
  Shortcuts:{triangle:'Triangle / F1',square:'Square / F2',options:'Options / F3',ps:'PS / Pause',create:'Create / Prt Sc',volume_up:'Vol +',volume_down:'Vol −',mute:'Mute'}
};
const labels = Object.assign({up:'Up',down:'Down',left:'Left',right:'Right'}, ...Object.values(groups));
const keyboardLabels = {
  enter:'Enter', backspace:'Backspace', home:'Home', pause:'PS',
  triangle:'F1', square:'F2', options:'F3', ps:'PS', create:'Prt Sc'
};
const modifiers = new Set();
const modifierCodes = {Shift:'shift',Ctrl:'ctrl',Alt:'alt',Win:'gui'};
const knownPsKeys = ['enter','backspace','escape','pause','triangle','square','options','create'];
const macroKeys = [...knownPsKeys,'up','down','left','right'];
const orderedKeys = [...macroKeys,...Object.keys(labels).filter(key=>!macroKeys.includes(key))];
let current = '', draft = [], saved = '', names = [], advancedMode = false, undoStack = [];
let macroEditRequest = null, savedOptions = null, editorSession = null, macroSavePending = false, macroSavingName = '';
function macroOptions(){
  const check=$('macroGuardCheck').selectedOptions[0];
  const options={
    wake:$('wakeBeforeMacro').checked, timeout:$('wakeTimeout').valueAsNumber,
    fixed_delay:$('wakeFixedDelay').valueAsNumber, device:$('macroDevice').value,
    guard_check:check.dataset.checkId??check.value,
    guard_state:$('macroGuardState').value, guard_ignore:$('macroGuardIgnore').checked
  };
  if(check.dataset.ip){
    options.guard_ip=check.dataset.ip;
    options.guard_port=check.dataset.port;
  }
  return options;
}
function restoreMacroOptions(options,migrate=false){
  $('wakeBeforeMacro').checked=!!options.wake;
  $('wakeTimeout').value=options.timeout??90;
  $('wakeFixedDelay').value=options.fixed_delay??0;
  $('macroDevice').value=options.device||'';
  loadMacroGuardChecks(options,migrate);
  $('macroGuardState').value=options.guard_state||'reachable';
  $('macroGuardIgnore').checked=options.guard_ignore===true;
}
let reliabilityDraft = ['enter'], reliabilitySaved = ['enter'];
let activeJob = null;
let lastSentKey = null;
const format = value => JSON.stringify(value,null,2);
function privateIPv4(value){
  const parts=String(value||'').split('.');
  if(parts.length!==4 || parts.some(part=>!/^\d+$/.test(part) || Number(part)>255 || (part.length>1 && part[0]==='0'))) return false;
  const [a,b]=parts.map(Number);
  return a===10 || (a===172 && b>=16 && b<=31) || (a===192 && b===168);
}
// Recording keeps every captured action, even when the result exceeds a
// macro limit. Explain how to make the draft saveable instead of truncating it.
function macroLimitIssue(steps){
  if(!Array.isArray(steps)) return '';
  if(steps.length>32) return `Remove ${steps.length-32} action${steps.length-32===1?'':'s'} to fit the 32-action limit.`;
  const emptyText=steps.findIndex(step=>step?.action==='text' && step.text==='');
  if(emptyText>=0) return `Enter text in action ${emptyText+1} or remove it.`;
  const longText=steps.findIndex(step=>step?.action==='text' && typeof step.text==='string' && step.text.length>64);
  if(longText>=0) return `Shorten or split text in action ${longText+1}; each text action is limited to 64 characters.`;
  let presses=0, seconds=0;
  for(const step of steps){
    if(!step || typeof step!=='object') continue;
    const action=step.action??'tap';
    if(action==='text') presses+=typeof step.text==='string'?step.text.length:0;
    else if(['tap','hold','release'].includes(action)){
      const normal=Number.isFinite(step.count)?step.count:1;
      let maxPresses=normal;
      if(step.hen_aware && Number.isFinite(step.hen_base) && Number.isFinite(step.no_hen_adjustment)){
        maxPresses=Math.max(step.hen_base,Math.max(0,Math.min(20,step.hen_base+step.no_hen_adjustment)));
      }else if(step.hen_aware){
        const active=Number.isFinite(step.hen_adjustment)?Math.max(0,Math.min(20,normal+step.hen_adjustment)):step.hen_count===-1?Math.max(1,normal-1):Number.isFinite(step.hen_count)?step.hen_count:normal;
        maxPresses=Math.max(normal,active);
      }
      presses+=maxPresses;
    }
    seconds+=(Number.isFinite(step.wait)?step.wait:0)+(Number.isFinite(step.duration)?step.duration:0);
    if(action==='poll_check'){
      const interval=step.poll_interval??1;
      if(!Number.isFinite(interval) || interval<.2 || interval>60) return 'Poll every must be between 0.2 and 60 seconds.';
      if(!privateIPv4(step.check_ip)) return 'Choose a saved check or enter a private IPv4 address.';
      if(!Number.isFinite(step.timeout??30) || (step.timeout??30)<1 || (step.timeout??30)>180) return 'Poll timeout must be between 1 and 180 seconds.';
    }
    if(['wait_hen','wait_check','poll_check'].includes(action)) seconds+=Number.isFinite(step.timeout)?step.timeout:(action==='wait_hen'?15:30);
  }
  if(presses>80) return `Remove inputs to fit the 80-input limit (currently ${presses}).`;
  if(seconds>180) return 'Reduce waits and timed holds to fit the 180-second limit.';
  return '';
}
function isDirty(){
  if(!current || !saved) return false;
  return (advancedMode ? $('json').value!==format(JSON.parse(saved)) : JSON.stringify(draft)!==saved) || (savedOptions!==null && JSON.stringify(macroOptions())!==JSON.stringify(savedOptions));
}
function remember(){ undoStack.push(JSON.stringify(draft)); if(undoStack.length>30) undoStack.shift(); updateEditor(); }
function undoDraft(){ if(!undoStack.length)return; draft=JSON.parse(undoStack.pop()); renderSteps(); if(!undoStack.length) $('add').focus(); }
function readJson(){
  let steps;
  try{ steps=JSON.parse($('json').value); }
  catch{ throw Error('Fix the JSON syntax and try again.'); }
  const limitIssue=macroLimitIssue(steps);
  if(limitIssue) throw Error(limitIssue);
  if(!valid(steps)) throw Error('Check the keys, press counts, and waits.');
  return steps;
}
function setMode(advanced){
  advancedMode=advanced;
  $('steps').hidden=advanced;
  $('advanced').hidden=!advanced;
  $('add').hidden=advanced;
  $('visualMode').setAttribute('aria-pressed',!advanced);
  $('advancedMode').setAttribute('aria-pressed',advanced);
  if(advanced) $('json').value=format(draft);
  updateEditor();
}
let recordingActive=false, recordingStarting=false, recordingFinishing=false, recordingInFlight=0, recordingTarget='', recordingId='', recordingReconcilePending=false;
function inputVerb(result){
  if(typeof result?.recorded==='boolean') return result.recorded?(result.sent_to_device===false?'Recorded ':'Sent and recorded '):'Sent ';
  return recordingActive?($('recordSends').checked?'Sent and recorded ':'Recorded '):'Sent ';
}

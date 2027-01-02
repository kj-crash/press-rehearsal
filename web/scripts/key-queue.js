const keyQueue = [];
let sendingKeys = false;
let haltPending = false;
let keyQueueGeneration = 0;
function sendKey(key,label=labels[key]){
  if(haltPending){ show('Halting actions…'); return; }
  if(recordingFinishing){ show('Finishing recording…'); return; }
  const base=key.split('+').pop();
  const needsSeparator=lastSentKey===base && reliabilityDraft.includes(base);
  if(keyQueue.length+(needsSeparator?2:1)>16){
    show('Key queue is full. Wait for it to clear.');
    return;
  }
  if(needsSeparator){
    keyQueue.push({chord:'f24',label:'F24 reliability separator',reliabilitySeparator:true});
  }
  keyQueue.push({
    chord:[...Array.from(modifiers, name=>modifierCodes[name]),key].join('+'),
    label:[...modifiers,label].join(' + ')
  });
  lastSentKey=base;
  if(sendingKeys) show('Queued keys: '+keyQueue.length,keyFeedbackDuration);
  else void drainKeys();
}
function bindKeyControl(control){
  control.onclick=()=>sendKey(control.dataset.key,control.getAttribute('aria-label') || labels[control.dataset.key]);
}
async function drainKeys(){
  sendingKeys=true;
  try{
    while(keyQueue.length){
      const generation=keyQueueGeneration;
      const {chord,label,reliabilitySeparator}=keyQueue.shift();
      const body={keys:[chord]};
      if(reliabilitySeparator) body.reliability_separator=true;
      const result=await call('/keys',body);
      if(generation!==keyQueueGeneration) continue;
      if(!reliabilitySeparator){
        const verb=inputVerb(result);
        show(verb+label+(keyQueue.length?' · '+keyQueue.length+' queued':''),keyFeedbackDuration);
      }
    }
  }catch(error){
    const dropped=keyQueue.length;
    keyQueue.length=0;
    lastSentKey=null;
    show(error.message+(dropped?' · '+dropped+' pending inputs cleared':''));
  }finally{
    sendingKeys=false;
  }
}

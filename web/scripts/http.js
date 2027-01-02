async function call(path, body, timeoutMs=0){
  const recorded=recordingActive && body!==undefined && (path==='/keys' || path==='/text' || path.startsWith('/shortcut/'));
  if(recorded) recordingInFlight++;
  const controller=timeoutMs ? new AbortController() : null;
  const timer=controller && setTimeout(()=>controller.abort(),timeoutMs);
  try{
    const options=body===undefined?{cache:'no-store'}:{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    };
    if(controller) options.signal=controller.signal;
    const response=await fetch('/api/v1'+path,options);
    if(!response.ok){
      const result=await response.json().catch(()=>null);
      const error=Error(result?.error || 'Request failed ('+response.status+')');
      error.status=response.status;
      throw error;
    }
    const result=await response.json();
    if(typeof result.recorded==='boolean' && result.recorded!==recordingActive && !body?.reliability_separator && typeof syncRecordingStatus==='function') void syncRecordingStatus();
    return result;
  }finally{
    if(controller) clearTimeout(timer);
    if(recorded) recordingInFlight--;
  }
}
async function perform(action){ try{ await action(); } catch(error){ show(error.message); } }

let logFollowing=true, logLoading=false, logRefreshPending=false, logEvents=[];
function formatLogEvent(event){
  const timestamp=new Date(event.at);
  const time=Number.isNaN(timestamp.valueOf()) ? String(event.at||'') : timestamp.toLocaleString();
  const phase=event.phase?' · '+String(event.phase).replaceAll('_',' '):'';
  const job=event.job_id?' · job '+String(event.job_id):'';
  return `${time}  ${String(event.level||'info').toUpperCase()}${phase}${job}  ${String(event.message||'')}`;
}
async function refreshLog(){
  if(logLoading){ logRefreshPending=true; return; }
  logLoading=true;
  try{
    const result=await call('/log');
    if(!Array.isArray(result.events)) throw Error('Invalid log response.');
    logEvents=result.events;
    const logging=result.keypress_logging===true;
    $('logKeypresses').disabled=typeof result.keypress_logging!=='boolean';
    $('logKeypresses').setAttribute('aria-pressed', String(logging));
    $('logKeypressStatus').textContent=logging?'On. Turn off before entering passwords.':'Off. Keep off while entering passwords.';
    const latest=logEvents.at(-1);
    const lastError=logEvents.findLast(event=>event.level==='error');
    $('logPhase').textContent=String(result.current_phase||latest?.phase||'idle').replaceAll('_',' ');
    $('logLastError').textContent=result.last_error||lastError?.message||'None';
    const output=$('logOutput');
    const nearBottom=output.scrollHeight-output.scrollTop-output.clientHeight<40;
    const entries=logEvents.map(event=>{
      const line=document.createElement('span');
      line.className=event.level==='error'?'log-entry log-error':'log-entry';
      line.textContent=formatLogEvent(event)+'\n';
      return line;
    });
    if(!entries.length){
      const empty=document.createElement('span');
      empty.className='log-empty'; empty.textContent='No activity yet.';
      entries.push(empty);
    }
    output.replaceChildren(...entries);
    if(nearBottom) output.scrollTop=output.scrollHeight;
    $('logStatus').textContent=logFollowing?'Following activity':'Paused';
  }catch(error){
    $('logStatus').textContent='Log unavailable: '+error.message;
  }finally{
    logLoading=false;
    if(logRefreshPending){ logRefreshPending=false; void refreshLog(); }
  }
}
$('logFollow').onclick=()=>{
  logFollowing=!logFollowing;
  $('logFollow').textContent=logFollowing?'Pause':'Follow';
  $('logFollow').setAttribute('aria-pressed',String(logFollowing));
  $('logStatus').textContent=logFollowing?'Following activity':'Paused';
  if(logFollowing) void refreshLog();
};
$('logRefresh').onclick=()=>void refreshLog();
$('logDownload').onclick=()=>{
  const content=logEvents.filter(event=>event.phase!=='keypress').map(formatLogEvent).join('\n')+'\n';
  const url=URL.createObjectURL(new Blob([content],{type:'text/plain;charset=utf-8'}));
  const link=document.createElement('a'); link.href=url; link.download='prkey-activity.log'; link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
};
$('logKeypresses').onclick=()=>{
  const setLogging=async enabled=>{
    await call('/log/keypresses',{enabled});
    await refreshLog();
  };
  if($('logKeypresses').getAttribute('aria-pressed')==='true'){
    perform(()=>setLogging(false));
    return;
  }
  confirmAction('Log keypresses?', 'Key names can reveal passwords entered with individual keys. Logging stays on until you turn it off.', 'Log keypresses', ()=>setLogging(true));
};
$('logClear').onclick=()=>confirmAction('Clear activity log?', 'Remove the current in-memory activity entries?', 'Clear log', async()=>{
  await call('/log/clear',{});
  await refreshLog();
});
setInterval(()=>{ if(logFollowing && !document.hidden && !$('log').hidden) void refreshLog(); },2000);

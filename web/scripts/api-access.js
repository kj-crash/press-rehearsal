function apiBuild(){
  const action=$('apiAction').value;
  $('apiValueLabel').hidden=!['key','text'].includes(action);
  $('apiMacroLabel').hidden=action!=='macro';
  const paths={status:'/status',key:'/keys',text:'/text',power:'/power/on',boot:'/power/flow',halt:'/macros/stop'};
  const path=action==='macro'?'/macros/'+encodeURIComponent($('apiMacro').value)+'/run':paths[action];
  const body=action==='key'?{keys:[$('apiValue').value]}:action==='text'?{text:$('apiValue').value}:{};
  const quote=value=>"'"+value.replaceAll("'", "'\\''")+"'";
  const url=location.origin+'/api/v1'+path;
  $('apiCommand').value='curl '+(action==='status'?'':'-X POST ')+quote(url)+' \\\n  -H "Authorization: Bearer $PRKEY_TOKEN"'+(action==='status'?'':' \\\n  -H "Content-Type: application/json" \\\n  --data '+quote(JSON.stringify(body)));
}
['apiAction','apiValue','apiMacro'].forEach(id=>$(id).addEventListener('input',apiBuild));
$('apiGenerate').onclick=()=>confirmAction('Replace automation token?','Existing automations using the old generated token will stop working. Your web login remains unchanged.','Generate token',()=>perform(async()=>{const result=await call('/api-token',{action:'generate'});$('apiToken').value=result.token;$('apiToken').type='text';show('Automation token generated.');}));
$('apiReveal').onclick=()=>perform(async()=>{const result=await call('/api-token',{action:'reveal'});$('apiToken').value=result.token;$('apiToken').type='text';});
$('apiHide').onclick=()=>{ $('apiToken').type='password'; $('apiToken').value=''; };
apiBuild();

let remoteTextPending=false;
$('remoteTextForm').onsubmit=event=>{
  event.preventDefault();
  if(remoteTextPending) return;
  const text=$('typed').value, button=$('remoteTextForm').querySelector('button[type="submit"], button:not([type])');
  remoteTextPending=true; if(button) button.disabled=true;
  return perform(async()=>{
    try{
      if(recordingFinishing) throw Error('Finishing recording…');
      const result=await call('/text',{text});
      if($('typed').value===text) $('typed').value='';
      show('Text '+inputVerb(result).trim().toLowerCase());
    }finally{remoteTextPending=false; if(button) button.disabled=false;}
  });
};
call('/notifications').then(({enabled})=>{
  $('notifyPS5').disabled=!enabled;
  $('notifyOpen').hidden=!enabled;
  $('notifyState').textContent=enabled?'':'Notifications are not configured on this Press Rehearsal server.';
}).catch(()=>$('notifyState').textContent='Notification configuration is unavailable.');
$('notifyOpen').onclick=()=>$('notifyDialog').showModal();
$('notifyClose').onclick=()=>$('notifyDialog').close();
$('remoteNotifyForm').onsubmit=event=>{
  event.preventDefault();
  const button=$('notifyPS5');
  if(button.disabled)return;
  const title=$('notifyTitle').value, message=$('notifyMessage').value;
  button.disabled=true;
  $('notifyState').textContent='';
  return perform(async()=>{
    try{
      await call('/notifications',{title,message});
      if($('notifyMessage').value===message) $('notifyMessage').value='';
      $('notifyState').textContent='Sent to MQTT. Check the PS5 screen for the toast.';
    }finally{
      button.disabled=false;
    }
  });
};

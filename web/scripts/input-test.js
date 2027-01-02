keyPicker($('testKey'));
$('testKey').value='enter';
for(const key of ['enter','space','backspace','escape','tab','pause','up','down','left','right']){
  $('testQuick').append(button(labels[key],()=>sendKey(key)));
}
$('testSend').onclick=()=>sendKey($('testKey').value);
$('testTextForm').onsubmit=event=>{
  event.preventDefault();
  return perform(async()=>{
    if(recordingFinishing) throw Error('Finishing recording…');
    const result=await call('/text',{text:$('testText').value});
    lastSentKey=null;
    show('Test text '+inputVerb(result).trim().toLowerCase());
  });
};
$('testRun').onclick=()=>{
  const name=$('testFile').value;
  if(!name) return;
  runMacro(name);
};

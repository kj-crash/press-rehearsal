const keyFeedbackDuration = 800;
let feedbackTimer;
function show(message, duration=2000){
  clearTimeout(feedbackTimer);
  const feedback=$('feedback');
  feedback.removeAttribute('data-expired');
  feedback.textContent=message;
  if(duration) feedbackTimer=setTimeout(()=>{ feedback.dataset.expired=''; },duration);
}
function confirmAction(title, description, label, action){
  const dialog=$('confirmAction');
  if(dialog.open) return;
  $('confirmTitle').textContent=title;
  $('confirmDescription').textContent=description;
  $('confirmButton').textContent=label;
  dialog.returnValue='';
  dialog.addEventListener('close',()=>{
    if(dialog.returnValue==='confirm') perform(action);
  },{once:true});
  dialog.showModal();
}
function option(label,value){ return new Option(label,value); }
function button(label,action){ const element=document.createElement('button'); element.textContent=label; element.onclick=action; return element; }
function keyPicker(select,keys=orderedKeys){ select.replaceChildren(...keys.map(key => option(labels[key],key))); }

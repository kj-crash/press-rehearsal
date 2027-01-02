
$('toggleKeyboard').onclick=()=>{
  const drawer=$('keyboardDrawer');
  drawer.hidden=!drawer.hidden;
  $('toggleKeyboard').setAttribute('aria-expanded',!drawer.hidden);
  if(!drawer.hidden){
    show('');
    drawer.scrollIntoView({block:'nearest'});
  }
};
for(const name of ['Shift','Ctrl','Alt','Win']){
  const toggle=button(name,()=>{
    if(modifiers.has(name)) modifiers.delete(name); else modifiers.add(name);
    toggle.setAttribute('aria-pressed',modifiers.has(name));
  });
  toggle.setAttribute('aria-pressed','false');
  $('mods').append(toggle);
}
function renderKeys(){
  const term=$('search').value.trim().toLowerCase();
  const keys=term ? labels : groups[$('group').value];
  const common=!term && $('group').value==='Common';
  const elements=[];
  if(common){
    const pad=document.createElement('div'); pad.className='palette-arrows'; pad.setAttribute('role','group'); pad.setAttribute('aria-label','Arrow keys');
    for(const key of ['', 'up', '', 'left', '', 'right', '', 'down', '']){
      if(!key){pad.append(document.createElement('span'));continue;}
      const arrow=button({up:'↑',down:'↓',left:'←',right:'→'}[key],()=>sendKey(key));
      arrow.setAttribute('aria-label',labels[key]); pad.append(arrow);
    }
    elements.push(pad);
  }
  const displayed = new Set();
  for(const [key,label] of Object.entries(keys)){
    const caption=keyboardLabels[key]||label;
    const matches=key.includes(term)||label.toLowerCase().includes(term)||caption.toLowerCase().includes(term);
    if(!matches || displayed.has(caption) || (common && ['up','down','left','right'].includes(key))) continue;
    displayed.add(caption);
    elements.push(button(caption,()=>sendKey(key,caption)));
  }
  $('keys').replaceChildren(...elements);
}
$('group').append(...Object.keys(groups).map(name=>option(name,name)));
$('group').onchange=renderKeys;
$('search').oninput=renderKeys;
renderKeys();

const assert = require('node:assert/strict');
const renderConsole = require('./render_console');
const vm = require('node:vm');

class Element {
  constructor(tag = 'div') { this.tag = tag; this.children = []; this.dataset = {}; this.style = {}; this.attributes = {}; this.value = ''; this.hidden = false; }
  append(...items) { for (const item of items) { item.parentElement = this; this.children.push(item); } }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  setAttribute(key, value) { this.attributes[key] = value; }
  focus() {}
  addEventListener() {}
  querySelectorAll(selector) {
    const key = {'[data-power-option]': 'powerOption', '[data-power-shortcut]': 'powerShortcut'}[selector];
    return this.children.flatMap(child => [...(key && key in child.dataset ? [child] : []), ...child.querySelectorAll(selector)]);
  }
  closest(tag) { return this.tag === tag ? this : this.parentElement?.closest(tag); }
  get lastElementChild() { return this.children.at(-1); }
  querySelector(tag) { return this.children.find(child => child.tag === tag); }
}
const ids = ['remote','remotePower','remoteMacroRow','macroButtonSettings','clearMacroButtons','addMacroButton','remoteShortcuts','shortcutSettings','customizeRemote','remoteSettings','addShortcut','resetShortcuts'];
function harness(saved, storageKey = 'prkey-remote-shortcuts-v1') {
  const elements = Object.fromEntries(ids.map(id => [id, new Element()]));
  const storage = new Map();
  if (saved) storage.set(storageKey, JSON.stringify(saved));
  const calls = [];
  const context = {document:{createElement:tag=>new Element(tag)}, localStorage:{getItem:key=>storage.get(key)??null,setItem:(key,value)=>storage.set(key,value)},
    names:['boot','example'], orderedKeys:['escape','options','create'], labels:{}, $:id=>elements[id],
    option:(label,value)=>Object.assign(new Element('option'),{textContent:label,value}),
    button:(label,action)=>Object.assign(new Element('button'),{textContent:label,onclick:action}),
    bindKeyControl:()=>{}, show:()=>{}, runMacro:name=>calls.push(name), refreshPower:async()=>{}, powerShortcut:()=>{}};
  const html=renderConsole();
  const start=html.indexOf('const shortcutDefaults=');
  const end=html.indexOf("\n$('toggleKeyboard').onclick", start);
  assert.ok(start>=0 && end>start);
  const activation=html.slice(html.indexOf('function bindHoldAction('),html.indexOf('async function checkJob('));
  Object.assign(context,{performance:{now:()=>1000},setTimeout:fn=>fn(),clearTimeout:()=>{}});
  vm.runInNewContext(activation+'\n'+html.slice(start,end), context);
  return {elements,calls,stored:()=>JSON.parse(storage.get('prkey-remote-shortcuts-v1'))};
}
const fresh=harness();
assert.deepEqual(fresh.elements.remoteShortcuts.children.map(item=>item.textContent),['Esc','Options','Create']);
fresh.elements.addMacroButton.onclick();
assert.equal(fresh.elements.macroButtonSettings.children.length,1);
let row=fresh.elements.macroButtonSettings.children[0];
let macro=row.children[0].children[0];
assert.ok(macro.children.some(item=>item.value==='boot'));
macro.value='boot'; macro.onchange();
row=fresh.elements.macroButtonSettings.children[0];
let picker=row.children[1].children[0];
let icon=picker.children[1].children.find(item=>item.attributes['aria-label']==='Power'); icon.onclick();
assert.equal(fresh.stored().macro_buttons[0].macro,'boot');
assert.equal(fresh.stored().macro_buttons[0].icon,'power');
fresh.elements.remoteMacroRow.children[0].onclick();
assert.deepEqual(fresh.calls,['boot']);
const reloaded=harness(fresh.stored());
assert.equal(reloaded.elements.remoteMacroRow.children[0].attributes['aria-label'],'Run boot');
reloaded.elements.macroButtonSettings.children[0].children.find(item=>item.textContent==='Remove').onclick();
assert.equal(reloaded.elements.remoteMacroRow.hidden,true);
const spaced=harness({shortcuts:['','escape','']}, 'prkey-remote-shortcuts-v1');
assert.equal(spaced.elements.remoteShortcuts.children[0].className,'empty-shortcut-slot');
assert.equal(spaced.elements.remoteShortcuts.children[1].textContent,'Esc');
assert.equal(spaced.elements.remoteShortcuts.children[2].className,'empty-shortcut-slot');
spaced.elements.addMacroButton.onclick();
assert.deepEqual(spaced.stored().shortcuts,['','escape','']);
const legacy=harness(['escape','power_toggle_boot','power_only']);
legacy.elements.addMacroButton.onclick();
const migrated=legacy.stored();
assert.ok(migrated.power_slots.includes('power_toggle_boot'));
assert.ok(migrated.power_slots.includes('power_only'));
const migratedReload=harness(migrated);
migratedReload.elements.addMacroButton.onclick();
assert.deepEqual(migratedReload.stored().power_slots,migrated.power_slots);
console.log('Macro launchers and shortcut spacers persist and render correctly.');

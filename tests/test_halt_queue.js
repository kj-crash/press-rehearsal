const assert = require('node:assert/strict');
const renderConsole = require('./render_console');
const vm = require('node:vm');
const html = renderConsole();
function section(start, end) {
  const a=html.indexOf(start), b=html.indexOf(end,a);
  assert.ok(a>=0 && b>a);
  return html.slice(a,b);
}
const pending=[];
const calls=[];
const elements={stopMacro:{},runState:{textContent:''}};
const context={labels:{up:'Up',down:'Down'}, lastSentKey:null, reliabilityDraft:[], modifiers:new Set(), modifierCodes:{}, recordingFinishing:false, recordingActive:false, keyFeedbackDuration:800, activeJob:null,
  $:id=>elements[id], show:()=>{}, perform:fn=>fn(),
  call:(path,body)=>{calls.push({path,body}); if(path==='/keys') return new Promise(resolve=>pending.push(resolve)); return Promise.resolve({stopping:0,boot_stopping:true});}};
vm.runInNewContext(section('const keyQueue = [];','\nlet logFollowing')+'\n'+section("$('stopMacro').onclick=", "\n$('remoteTextForm').onsubmit"),context);
async function tick(){await new Promise(resolve=>setImmediate(resolve));}
(async()=>{
  context.sendKey('up'); context.sendKey('down');
  assert.equal(calls.filter(call=>call.path==='/keys').length,1);
  await elements.stopMacro.onclick();
  pending.shift()({}); await tick();
  assert.equal(calls.filter(call=>call.path==='/keys').length,1,'Halt must discard queued keys');
  context.sendKey('down');
  assert.equal(calls.filter(call=>call.path==='/keys').length,2,'new inputs after Halt should work');
  pending.shift()({}); await tick();
  console.log('Halt clears queued key presses and allows later input.');
})().catch(error=>{console.error(error);process.exitCode=1;});

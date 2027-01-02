const assert=require('node:assert/strict');
const renderConsole = require('./render_console');
const vm=require('node:vm');
const html=renderConsole();
function part(startMarker,endMarker){const a=html.indexOf(startMarker), b=html.indexOf(endMarker,a); assert.ok(a>=0 && b>a); return html.slice(a,b);}
const prompts=[], calls=[];
let seemsOn=false;
const context={current:'',macroSavePending:false,document:{addEventListener(){}},names:['power-off','boot2'],consoleSeemsOn:()=>seemsOn,
  confirmAction:(title,description,label,action)=>prompts.push({title,description,label,action}),
  call:(...args)=>{calls.push(args); return Promise.resolve({message:'ok',running:false});},show:()=>{}};
vm.runInNewContext(part('function macroOptionsPending(name){','\nasync function checkJob')+'\n'+part('function powerShortcut(','\nasync function watchBootFlow'),context);
context.powerShortcut('power_only');
context.powerShortcut('power_flow');
context.powerShortcut('power_off');
context.runMacro('boot2');
context.powerShortcut('power_toggle_boot');
seemsOn=true;
context.powerShortcut('power_toggle_boot');
context.macroSavePending=true;
context.macroSavingName='boot2';
context.current='other';
context.runMacro('boot2');
assert.equal(prompts.length,6,'switching editors cannot bypass a pending save');
assert.equal(calls.length,0,'nothing should run before confirmation');
assert.match(prompts[0].title,/Power on/);
assert.match(prompts[1].title,/boot flow/);
assert.match(prompts[2].description,/power-off/);
assert.match(prompts[3].description,/boot2/);
assert.match(prompts[4].title,/boot flow/);
assert.match(prompts[5].description,/power-off/);
(async()=>{
  await prompts[4].action();
  assert.equal(calls[0][0],'/power/flow');
  console.log('Power and macro actions require confirmation; automatic boot uses the boot flow.');
})().catch(error=>{console.error(error);process.exitCode=1;});

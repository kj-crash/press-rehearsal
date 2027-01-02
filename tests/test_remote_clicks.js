const assert = require('node:assert/strict');
const renderConsole = require('./render_console');
const vm = require('node:vm');

const html = renderConsole();
const start = html.indexOf('function bindKeyControl(');
const end = html.indexOf('\nasync function drainKeys', start);
assert.ok(start >= 0 && end > start, 'remote click handler must exist');
const sent = [];
const context = {sendKey: key => sent.push(key), labels: {}};
vm.runInNewContext(html.slice(start, end), context);
const control = {dataset: {key: 'down'}, getAttribute: () => null};
context.bindKeyControl(control);
for (let detail = 1; detail <= 4; detail++) control.onclick({detail});
assert.deepEqual(sent, ['down', 'down', 'down', 'down']);
console.log('Four consecutive remote clicks are queued.');

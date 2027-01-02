const {execFileSync} = require('node:child_process');
const {join} = require('node:path');

module.exports = () => execFileSync('python3', [join(__dirname, '..', 'web_panel.py')], {encoding: 'utf8'});

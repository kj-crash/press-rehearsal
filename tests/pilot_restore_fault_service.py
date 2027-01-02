"""Test-only service launcher that injects one documented restore write fault.

No macro/device action is invoked in this test. This is not an OS sandbox.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import keyboard_service as service

flag = Path(os.environ['PILOT_RESTORE_FAULT_FLAG'])
audit = Path(os.environ['PILOT_RESTORE_AUDIT'])
original = service._replace_file


def replace_with_one_fault(path, content):
    if flag.exists() and path.parent == service.DATA / 'macros':
        with audit.open('a', encoding='utf8') as log:
            log.write(path.name + '\n')
        if path.name == 'beta.json':
            flag.unlink()
            raise OSError('injected test failure for beta.json')
    return original(path, content)


service._replace_file = replace_with_one_fault
service.setup_ui.power = lambda config: 'unknown'
service.setup_ui.output = lambda *args: ''
service.main()

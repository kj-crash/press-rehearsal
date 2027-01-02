#!/usr/bin/env python3
"""Generate or install isolated systemd sockets for Press Rehearsal helpers."""
import argparse
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys


def units(root: Path, account: str, *, check_scripts=True):
    root = root.resolve(strict=check_scripts)
    if not re.fullmatch(r'[A-Za-z0-9_./-]+', str(root)):
        raise ValueError('The checkout path must contain only letters, numbers, /, ., _, and -.')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*\$?', account):
        raise ValueError('Invalid service account name.')
    for script in ('keyboard_setup.py', 'server_wake.py'):
        if check_scripts and not (root / script).is_file():
            raise ValueError('Missing helper: ' + script)
    output = {}
    for name, script, timeout in (('pair', 'keyboard_setup.py', 130), ('wake', 'server_wake.py', 35)):
        output[f'prkey-{name}.socket'] = f'''[Unit]
Description=Press Rehearsal {name} socket
After=bluetooth.service

[Socket]
ListenStream=/run/prkey-{name}.sock
SocketUser={account}
SocketMode=0600
Accept=yes
MaxConnections=1

[Install]
WantedBy=sockets.target
'''
        output[f'prkey-{name}@.service'] = f'''[Unit]
Description=Press Rehearsal {name} helper
After=bluetooth.service

[Service]
Type=simple
User=root
WorkingDirectory={root}
ExecStart=/usr/bin/flock --exclusive --timeout 5 /run/lock/press-rehearsal-bt.lock /usr/bin/python3 -B {root / script}
StandardInput=socket
StandardOutput=socket
StandardError=journal
TimeoutStartSec={timeout}
NoNewPrivileges=yes
'''
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', required=True, help='non-root account running the web service')
    parser.add_argument('--output', type=Path, help='write generated units into an existing empty directory')
    parser.add_argument('--install', action='store_true', help='install units and start sockets; requires root')
    args = parser.parse_args()
    if bool(args.output) == args.install:
        parser.error('choose exactly one of --output or --install')
    try:
        if args.user == 'root' or pwd.getpwnam(args.user).pw_uid == 0:
            raise ValueError('Use a non-root web-service account.')
        if args.install and os.geteuid() != 0:
            raise ValueError('--install requires root.')
        source = Path(__file__).resolve().parent.parent
        installed = Path('/usr/local/lib/press-rehearsal-helpers')
        if args.install and installed.exists():
            raise ValueError('The helper installation directory already exists; no files were changed.')
        # Validate the source before rendering the root-owned installed paths.
        units(source, args.user)
        files = units(installed, args.user, check_scripts=False) if args.install else units(source, args.user)
        directory = Path('/etc/systemd/system') if args.install else args.output
        if not directory.is_dir():
            raise ValueError('Output directory must already exist.')
        if any((directory / name).exists() for name in files):
            raise ValueError('A target unit already exists; no files were changed.')
        if args.install and any(Path('/run/prkey-' + n + '.sock').exists() for n in ('pair','wake')):
            raise ValueError('A helper socket already exists; no files were changed.')
        created = []
        try:
            if args.install:
                installed.mkdir(mode=0o755)
                created.append(installed)
                for name in ('keyboard_setup.py', 'server_wake.py'):
                    target = installed / name
                    with target.open('xb') as handle:
                        handle.write((source / name).read_bytes())
                    target.chmod(0o644)
            for name, content in files.items():
                target = directory / name
                with target.open('x', encoding='utf-8') as handle:
                    handle.write(content)
                target.chmod(0o644)
                created.append(target)
        except OSError:
            for target in reversed(created):
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)
            raise
        if args.install:
            subprocess.run(['systemd-analyze', 'verify', *(str(directory / name) for name in files)], check=True)
            subprocess.run(['systemctl', 'daemon-reload'], check=True)
            subprocess.run(['systemctl', 'enable', '--now', 'prkey-pair.socket', 'prkey-wake.socket'], check=True)
            print('Helper sockets installed. Configure hci0 as the dedicated Press Rehearsal adapter before pairing.')
        else:
            print('Generated helper units in', directory)
        return 0
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print('Helper installation failed:', exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())

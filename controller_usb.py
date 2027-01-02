"""Read the address published by Linux hid-playstation for USB input devices."""
from pathlib import Path
import re

MODELS = {'0ce6': 'DualSense', '0df2': 'DualSense Edge'}


def controllers(root=Path('/sys/class/input'), source='Bluetooth server'):
    found = {}
    for device in root.glob('input[0-9]*'):
        try:
            def field(key):
                return (device / key).read_text().strip().lower()

            if field('id/bustype') != '0003' or field('id/vendor') != '054c':
                continue
            model = MODELS.get(field('id/product'))
            if not model:
                continue
            address = field('uniq').upper()
        except (OSError, UnicodeError):
            continue
        if (re.fullmatch(r'(?:[A-F0-9]{2}:){5}[A-F0-9]{2}', address)
                and address not in ('00:00:00:00:00:00', 'FF:FF:FF:FF:FF:FF')):
            found[address] = dict(address=address, model=model, source=source)
    return list(found.values())

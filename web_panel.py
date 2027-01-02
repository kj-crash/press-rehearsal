"""Assemble the web panel from source fragments in template order."""

import base64
import re
import sys
from pathlib import Path


WEB = Path(__file__).resolve().parent / "web"
INCLUDE = re.compile(
    rb"^<!-- include: ((?:styles|views|scripts)/[a-z0-9-]+\.(?:css|html|js)) -->\n",
    re.MULTILINE,
)


def render_console() -> bytes:
    template = (WEB / "console.html").read_bytes()
    rendered = INCLUDE.sub(lambda match: (WEB / match[1].decode("ascii")).read_bytes(), template)
    for name in ("icon.svg", "favicon.ico"):
        encoded = base64.b64encode((WEB / "brand" / name).read_bytes())
        rendered = rendered.replace(("{{brand/" + name + "}}").encode(), encoded)
    return rendered


if __name__ == "__main__":
    sys.stdout.buffer.write(render_console())

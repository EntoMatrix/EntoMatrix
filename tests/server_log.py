"""What a test's own server wrote, without the noise that is no error of the app."""
import re
from pathlib import Path

# Windows only: asyncio complains when the browser closes a connection first.
_CLOSED_BY_THE_BROWSER = re.compile(
    r"Exception in callback _ProactorBasePipeTransport\._call_connection_lost.*?"
    r"^ConnectionResetError: [^\n]*\n?", re.S | re.M)


def read_log(path: Path) -> str:
    return _CLOSED_BY_THE_BROWSER.sub("", path.read_text(errors="replace"))

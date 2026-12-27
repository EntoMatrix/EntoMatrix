"""What a test's own server wrote, without the noise that is no error of the app."""
import re
from pathlib import Path

# Windows only: asyncio complains when the browser closes a connection first.
_CLOSED_BY_THE_BROWSER = re.compile(
    r"Exception in callback _ProactorBasePipeTransport\._call_connection_lost.*?"
    r"^ConnectionResetError: [^\n]*\n?", re.S | re.M)
# A timer whose part of the page was closed before its first tick (NiceGUI): there is nothing left for it to do.
_TIMER_OF_A_CLOSED_PART = re.compile(
    r"(?:^The parent slot of the element has been deleted\.\n)?^Traceback \(most recent call last\):\n"
    r"(?:^[ \t][^\n]*\n)*?^[^\n]*timer\.py\", line \d+, in _get_context\n(?:^[ \t][^\n]*\n)*"
    r"^RuntimeError: The parent slot of the element has been deleted\.\n?", re.M)


def read_log(path: Path) -> str:
    return _TIMER_OF_A_CLOSED_PART.sub("", _CLOSED_BY_THE_BROWSER.sub("", path.read_text(errors="replace")))

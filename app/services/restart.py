"""Start the app anew in place of this process."""
from __future__ import annotations

import os
import subprocess
import sys

from app.services import save_dialog


def restart() -> None:
    """The window that is open stays and connects to the new server by itself, so no other one is
    opened. On Windows a new process, because os.execv splits a path at its spaces there."""
    save_dialog.close()
    args = [sys.executable, *sys.argv] + ([] if "--no-browser" in sys.argv else ["--no-browser"])
    if sys.platform == "win32":
        subprocess.Popen(args)
        os._exit(0)
    os.execv(sys.executable, args)

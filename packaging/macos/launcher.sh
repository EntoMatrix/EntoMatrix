#!/bin/sh
# The program macOS starts in the .app. The variable is read only when a program starts, so it
# cannot be set in run.py; WeasyPrint finds the bundled Pango through it.
here="$(cd "$(dirname "$0")/../Resources" && pwd)"
export DYLD_FALLBACK_LIBRARY_PATH="$here/pango"
cd "$here" || exit 1
exec "$here/python/bin/python3" "$here/run.py" --auto-shutdown "$@"

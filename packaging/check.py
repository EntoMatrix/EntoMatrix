"""Does an installed app work? With its own Python, from anywhere:

    <app>/python/bin/python3 packaging/check.py <app> <folder for a test collection> [--again]

Prints a label sheet, starts the app with the collection and asks for its page. Downloads are
made to fail, for the first start must not need the internet. ``--again``: after an update, the
collection must be there still. Needs port 8080.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

root, data, again = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), "--again" in sys.argv
offline = {k: "http://127.0.0.1:9" for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")}
env = os.environ | offline | {"NO_PROXY": "127.0.0.1,localhost", "PYTHONIOENCODING": "utf-8"}

LABELS = """
import sys
sys.path.insert(0, '.')
from app import paths
paths.use_bundled()
from app.services import data_folder, labels
folder = paths.Path(sys.argv[1])
if not (folder / paths.DB_NAME).exists():
    data_folder.start_empty(folder)
    paths.choose(folder)
assert paths.data_dir() == folder, paths.data_dir()
assert labels._fits_one_line('Germany, Bavaria')
assert not labels._fits_one_line('Germany, Bavaria: a place with a name that is far too long')
group = labels.LabelGroup('check', [labels.SpecimenLabels(id_code=f'TST-{i:05d}') for i in range(40)])
pdf = labels.grouped_sheet([group], 'now', {'TST': 'Test collection'}, backend='chromium')
assert pdf.startswith(b'%PDF') and len(pdf) > 5000
"""


def ask(path: str = "") -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:8080/{path}", timeout=5) as r:
        return r.read().decode()


def specimens() -> int:
    with sqlite3.connect(data / "collection.db") as db:
        return db.execute("SELECT count(*) FROM person WHERE full_name = 'Jörg Müller'").fetchone()[0]


subprocess.run([sys.executable, "-c", LABELS, str(data)], cwd=root, env=env, check=True)
print("labels: ok")
app = subprocess.Popen([sys.executable, str(root / "run.py"), "--no-browser"], cwd=root.parent, env=env)
try:
    deadline = time.monotonic() + 120
    while True:
        try:
            page = ask()
            break
        except OSError:
            if app.poll() is not None or time.monotonic() > deadline:
                raise SystemExit(f"The app did not start (code {app.poll()})")
            time.sleep(0.5)
    assert "Specimen Digitization" in page, page[:2000]
finally:
    app.terminate()
    app.wait(timeout=30)
print("page: ok")
if again:
    assert specimens() == 1, "the collection is not the one from before the update"
else:
    with sqlite3.connect(data / "collection.db") as db:
        db.execute("INSERT INTO person (full_name, created_at, updated_at) VALUES ('Jörg Müller', 'x', 'x')")
print("collection: ok")

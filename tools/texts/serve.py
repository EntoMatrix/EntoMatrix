"""The page to edit the texts in: ``python tools/texts/serve.py export``. Only on this computer.
Edits are kept in ``edits/<page>.json``; the code is not touched (that is ``apply.py``)."""
from __future__ import annotations

import importlib
import json
import os
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
import extract  # noqa: E402

PORT = 8137
_lock = Lock()


def edits_file(name: str) -> Path:
    return HERE / "edits" / f"{name}.json"


def read_edits(name: str) -> dict:
    path = edits_file(name)
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def write_edit(name: str, ident: str, edit: dict | None) -> None:
    """Whole or not at all."""
    with _lock:
        edits = read_edits(name)
        edits.pop(ident, None)
        if edit:
            edits[ident] = edit
        path = edits_file(name)
        path.parent.mkdir(exist_ok=True)
        new = path.with_suffix(".new")
        new.write_text(json.dumps(edits, indent=1, ensure_ascii=False), "utf-8")
        os.replace(new, path)


def data(name: str) -> dict:
    config = importlib.import_module(f"pages.{name}")
    shots = json.loads((HERE / "shots" / name / "places.json").read_text("utf-8"))
    edits, texts = read_edits(name), config.texts()
    there = {t.id for t in texts}
    return {"title": config.TITLE, "scenes": shots["scenes"], "edits": {i: e for i, e in edits.items() if i in there},
            "lost": [e for i, e in edits.items() if i not in there],
            "texts": [{"id": t.id, "file": t.file, "line": t.line, "role": t.role, "text": t.text,
                       "parts": {n: s for n, s in t.parts.items()}, "hand": t.by_hand,
                       "when": extract.when(config, t), "place": shots["places"].get(t.id)} for t in texts]}


def handler(name: str, texts: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, body: bytes, kind: str, code: int = 200) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _ours(self) -> bool:                       # not another web page that writes here
            return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

        def do_GET(self):
            if not self._ours():
                return self._send(b"", "text/plain", 403)
            if self.path == "/":
                return self._send((HERE / "editor.html").read_bytes(), "text/html; charset=utf-8")
            if self.path == "/data":
                return self._send(json.dumps(data(name)).encode(), "application/json")
            image = HERE / "shots" / name / Path(self.path).name
            if self.path.startswith("/shots/") and image.suffix == ".png" and image.exists():
                return self._send(image.read_bytes(), "image/png")
            self._send(b"", "text/plain", 404)

        def do_POST(self):
            if not self._ours() or self.headers.get("Content-Type") != "application/json":
                return self._send(b"", "text/plain", 403)
            try:
                got = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                t = texts[got["id"]]
                new, note = got.get("new"), (got.get("note") or "").strip()
                edit = {"file": t.file, "old": t.text, "new": None if new == t.text else new, "note": note,
                        "ok": bool(got.get("ok"))}
                write_edit(name, t.id, edit if edit["new"] is not None or note or edit["ok"] else None)
            except Exception as e:
                return self._send(str(e).encode(), "text/plain; charset=utf-8", 500)
            self._send(b"{}", "application/json")
    return Handler


def main(name: str = "export") -> None:
    if not (HERE / "shots" / name / "places.json").exists():
        sys.exit(f"No pictures yet: python tools/texts/shoot.py {name}")
    texts = {t.id: t for t in importlib.import_module(f"pages.{name}").texts()}
    server = ThreadingHTTPServer(("127.0.0.1", PORT), handler(name, texts))
    print(f"http://127.0.0.1:{PORT}/   (Ctrl+C ends it; edits are in {edits_file(name)})", flush=True)
    if "--no-browser" not in sys.argv:
        webbrowser.open(f"http://127.0.0.1:{PORT}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main(*[a for a in sys.argv[1:] if not a.startswith("-")])

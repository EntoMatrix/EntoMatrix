"""The name at the top left is the default collection's, and follows a change."""
import socket
import subprocess
import sys
import time

from playwright.sync_api import expect, sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Repository

_SERVER = """
import sys
from nicegui import ui
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.ui.header_title import build_header_title
@ui.page("/")
def page():
    with ui.row().classes("w-full no-wrap"):
        build_header_title(sessionmaker(create_engine(sys.argv[2])))
ui.run(host="127.0.0.1", port=int(sys.argv[1]), show=False, reload=False)
"""


def test_the_title_is_the_own_collection(tmp_path):
    url = f"sqlite:///{tmp_path / 'test.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, str(port), url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 120
        while True:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert proc.poll() is None and time.monotonic() < deadline, "server did not start"
            time.sleep(0.1)
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chromium")
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/")
            title = page.locator(".ellipsis")
            expect(title).to_have_text("Collection")             # none chosen yet
            with Session(engine) as s, s.begin():
                s.add(Repository(collection_full_name="Museum X", collection_code="MX"))
                s.add(Repository(collection_full_name="My Beetles", collection_code="MB", is_default=1))
            expect(title).to_have_text("My Beetles", timeout=8000)
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        engine.dispose()

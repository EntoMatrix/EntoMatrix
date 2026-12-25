"""The startup guard: quits when no window opened, waits for one that is still loading."""
import asyncio

import pytest

from app.services import auto_shutdown


class _App:
    def __init__(self):
        self.startup, self.stopped = [], False

    def on_connect(self, fn): return fn
    def on_disconnect(self, fn): return fn
    def on_startup(self, fn): self.startup.append(fn)
    def shutdown(self): self.stopped = True


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(auto_shutdown._notify, "notify", lambda *a: None)
    monkeypatch.setattr(auto_shutdown._session_resume, "on_window_closed", lambda fn: None)
    monkeypatch.setattr(auto_shutdown, "_last_request", None)
    app = _App()
    auto_shutdown.register(app, startup_grace=0.4)
    return app


def test_quits_when_no_window_ever_asked(app):
    asyncio.run(asyncio.wait_for(app.startup[0](), 2))
    assert app.stopped


def test_a_window_still_loading_gets_its_time(app):
    async def go():
        guard = asyncio.create_task(app.startup[0]())
        await asyncio.sleep(0.25)
        auto_shutdown.page_requested()
        await asyncio.sleep(0.25)
        assert not app.stopped              # the first deadline has passed
        await asyncio.wait_for(guard, 2)
        assert app.stopped                  # it never connected
    asyncio.run(go())

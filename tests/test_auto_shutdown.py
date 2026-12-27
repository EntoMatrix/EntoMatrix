"""The startup guard: quits when no window opened, waits for one that is still loading."""
import asyncio

import pytest

from app.services import auto_shutdown


class _App:
    def __init__(self):
        self.startup, self.stopped = [], False

    def on_connect(self, fn):
        self.connect = fn
        return fn
    def on_disconnect(self, fn): return fn
    def on_startup(self, fn): self.startup.append(fn)
    def shutdown(self): self.stopped = True


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(auto_shutdown._notify, "notify", lambda *a: None)
    closed = []
    monkeypatch.setattr(auto_shutdown._session_resume, "on_window_closed", lambda fn: closed.append(fn))
    monkeypatch.setattr(auto_shutdown, "_last_request", None)
    monkeypatch.setattr(auto_shutdown.background_tasks, "create",
                        lambda coroutine, name: asyncio.create_task(coroutine))
    monkeypatch.setattr(auto_shutdown.Client, "instances", {})
    app = _App()
    app.closed = closed
    auto_shutdown.register(app, grace=0.1, startup_grace=0.4, lost=0.8)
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


class _Window:
    has_socket_connection = True

    def __init__(self, id):
        self.id = id
        auto_shutdown.Client.instances[id] = self


@pytest.mark.parametrize("connects", [True, False])
def test_a_window_opened_as_the_last_one_closes(app, connects):
    """It is still loading when the time after the close is over (seen 2026-12-27)."""
    async def go():
        auto_shutdown.page_requested()
        app.connect(_Window("old"))
        app.closed[0]("old")
        auto_shutdown.page_requested()
        await asyncio.sleep(0.25)
        assert not app.stopped
        if connects:
            app.connect(_Window("new"))
        await asyncio.sleep(1.2)
        assert app.stopped != connects
    asyncio.run(go())


def test_quits_soon_after_the_last_window(app):
    async def go():
        auto_shutdown.page_requested()
        app.connect(_Window("only"))
        app.closed[0]("only")
        await asyncio.sleep(0.2)
        assert app.stopped
    asyncio.run(go())


def test_silence_alone_never_quits(app):
    """Sleep, a frozen tab, a broken connection."""
    async def go():
        app.connect(window := _Window("asleep"))
        window.has_socket_connection = False
        await asyncio.sleep(1.5)
        assert not app.stopped
        for back in (True, False):                      # another one closes meanwhile
            app.connect(_Window("other"))
            app.closed[0]("other")
            await asyncio.sleep(0.4)
            assert not app.stopped
            window.has_socket_connection = back
            await asyncio.sleep(1.2)
            assert app.stopped != back                  # still silent long after: a browser that crashed
            window.has_socket_connection = False
    asyncio.run(go())

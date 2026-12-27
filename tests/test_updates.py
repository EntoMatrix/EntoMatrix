"""Looking for a newer version at GitHub, and the card in Overview."""
import asyncio
import json
import re
from datetime import datetime, timedelta

import httpx
import pytest

import app.config as config
from app import paths
from app.services import updates
from app.ui.version_card import when_checked

_ANSWER = {"tag_name": "v0.3.0", "html_url": updates.PROJECT + "/releases/tag/v0.3.0",
           "published_at": "2027-01-05T10:00:00Z", "body": "x"}


@pytest.fixture
def github(tmp_path, monkeypatch):
    """What GitHub answers, and what it was asked."""
    monkeypatch.setattr(config, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "_CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "_instance", config.AppConfig())
    monkeypatch.setattr(updates, "_failed_at", None)
    world = {"answer": lambda request: httpx.Response(200, json=_ANSWER), "asked": []}

    def handle(request):
        world["asked"].append(request)
        return world["answer"](request)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))
    return world


def test_own_version(tmp_path, monkeypatch):
    assert re.fullmatch(r"\d+\.\d+\.\d+", paths.version())
    (tmp_path / "installed.txt").write_text("0.9.1\n")
    monkeypatch.setattr(paths, "REPO", tmp_path)
    assert paths.version() == "0.9.1"


def test_newer_same_older(github):
    found = asyncio.run(updates.check())
    assert (found.version, found.published, found.url) == ("0.3.0", "2027-01-05", _ANSWER["html_url"])
    assert updates.last() == found
    assert [updates.compare(found, v) for v in ("0.2.9", "0.3.0", "0.10.0")] == [1, 0, -1]     # numbers, not text
    with pytest.raises(ValueError):
        updates.compare(found, "dev")


def test_nothing_personal_is_sent(github):
    asyncio.run(updates.check())
    (request,) = github["asked"]
    assert str(request.url) == "https://api.github.com/repos/EntoMatrix/EntoMatrix/releases/latest"
    assert set(request.headers) == {"host", "accept", "accept-encoding", "connection", "user-agent"}
    assert request.content == b""


def test_once_a_day_and_only_if_wanted(github):
    assert updates.is_due()
    asyncio.run(updates.check())
    assert not updates.is_due() and updates.is_due(datetime.now() + timedelta(days=1))
    config._instance = config.AppConfig(update_check=False)
    assert not updates.is_due(datetime.now() + timedelta(days=1))


def test_an_update_asks_anew(github, monkeypatch):
    asyncio.run(updates.check())
    monkeypatch.setattr(paths, "version", lambda: "0.4.0")
    assert updates.last() is None and updates.is_due()


@pytest.mark.parametrize("error", [ImportError("Using SOCKS proxy, but …"), ValueError("Unknown scheme for proxy")])
def test_a_proxy_that_cannot_be_used_is_named(github, monkeypatch, error):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _raise(error))
    with pytest.raises(updates.CheckFailed, match="proxy set on this computer.*" + str(error)[:10]):
        asyncio.run(updates.check())
    assert not updates.is_due()


def test_the_password_of_a_proxy_is_not_told(github, monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _raise(httpx.InvalidURL("Invalid port: 'secret'")))
    with pytest.raises(updates.CheckFailed, match="address is not valid") as caught:
        asyncio.run(updates.check())
    assert "secret" not in str(caught.value) and caught.value.__suppress_context__


def test_nothing_published_is_no_failure(github):
    github["answer"] = lambda request: httpx.Response(404)
    found = asyncio.run(updates.check())
    assert found.version == "" and updates.compare(found, "0.1.0") == -1 and updates.last() == found


def _raise(exc):
    raise exc


@pytest.mark.parametrize("answer, said", [
    (lambda r: _raise(httpx.ConnectError("x")), "internet connection"),
    (lambda r: _raise(httpx.ReadTimeout("x")), "in time"),
    (lambda r: httpx.Response(403), "in an hour"),
    (lambda r: httpx.Response(500), "(500)"),
    (lambda r: httpx.Response(200, text="<html>"), "could not be read"),
    (lambda r: httpx.Response(200, json=[1]), "could not be read"),
    (lambda r: httpx.Response(200, json={**_ANSWER, "tag_name": "nightly"}), "could not be read"),
    (lambda r: httpx.Response(200, json={**_ANSWER, "html_url": "https://evil.example/x"}), "could not be read"),
])
def test_a_failure_names_its_cause_and_keeps_the_last_answer(github, answer, said):
    before = asyncio.run(updates.check())
    github["answer"] = answer
    with pytest.raises(updates.CheckFailed, match=re.escape(said)):
        asyncio.run(updates.check())
    assert updates.last() == before
    assert not updates.is_due(datetime.now() + timedelta(days=1))       # not again at once


def test_a_broken_note_is_asked_for_again(github):
    for text in ("", "[]", '{"a": 1}', json.dumps({"checked_at": "2027-01-01T00:00:00", "version": "x",
                                                   "asked_by": paths.version()}),
                 '{"checked_at": "x", "version": "0.1.0"}', '{"checked_at": 5, "version": ""}'):
        config.update_check_path().write_text(text)
        assert updates.last() is None and updates.is_due()


def test_when_checked():
    now = datetime(2027, 1, 5, 8, 0)
    assert when_checked("2027-01-05T07:09:00", now) == "last checked today, 07:09"
    assert when_checked("2027-01-04T23:59:00", now) == "last checked yesterday"
    assert when_checked("2026-12-30T07:09:00", now) == "last checked 6 days ago"

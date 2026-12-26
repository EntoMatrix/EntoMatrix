"""Error messages are logged; how they are shown does not change."""
import logging

import pytest

from app.ui import error_notice


@pytest.fixture
def shown(monkeypatch):
    out = []
    monkeypatch.setattr(error_notice, "_notify", lambda message, **o: out.append((message, o)))
    return out


@pytest.mark.parametrize("kind", ["negative", "positive"])
def test_messages_are_shown_as_they_are(shown, kind):
    error_notice.notify("x", type=kind, timeout=8000)
    assert shown == [("x", {"type": kind, "timeout": 8000})]


def test_an_error_is_logged_without_a_token(shown, caplog):
    with caplog.at_level(logging.ERROR):
        error_notice.notify("HTTP 500 for 'https://x.org/a?project_token=SECRET&b=1'", type="negative")
    assert "HTTP 500" in caplog.text and "b=1" in caplog.text
    assert "SECRET" not in caplog.text

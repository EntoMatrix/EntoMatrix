"""Error messages stay, at the top, and are logged; the others are left alone."""
import logging

import pytest

from app.ui import error_notice


@pytest.fixture
def shown(monkeypatch):
    out = []
    monkeypatch.setattr(error_notice, "_notify", lambda message, **o: out.append((message, o)))
    return out


def test_an_error_stays_at_the_top_until_closed(shown):
    error_notice.notify("Not saved: x", type="negative", timeout=8000)
    assert shown == [("Not saved: x", {"type": "negative", "position": "top", "timeout": 0,
                                       "close_button": "Close"})]


def test_other_messages_are_unchanged(shown):
    error_notice.notify("Saved.", type="positive", timeout=8000)
    assert shown == [("Saved.", {"type": "positive", "timeout": 8000})]


def test_an_error_is_logged_without_a_token(shown, caplog):
    with caplog.at_level(logging.ERROR):
        error_notice.notify("HTTP 500 for 'https://x.org/a?project_token=SECRET&b=1'", type="negative")
    assert "HTTP 500" in caplog.text and "b=1" in caplog.text
    assert "SECRET" not in caplog.text

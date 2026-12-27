"""Windows: the browser with the app comes to the front. How Windows itself behaves was tried on a
Windows machine with Edge, 2026-12-27."""
import pytest

from app.services import launcher
from app.services import window_front as wf


@pytest.mark.parametrize("title, window_class, ours", [
    ("EntoMatrix - Profile 1 - Microsoft Edge", "Chrome_WidgetWin_1", True),
    ("EntoMatrix and 3 more pages - Microsoft Edge", "Chrome_WidgetWin_1", True),
    ("EntoMatrix — Mozilla Firefox", "MozillaWindowClass", True),
    ("EntoMatrix", "Chrome_WidgetWin_1", True),
    ("EntoMatrix/EntoMatrix: a collection - Google Chrome", "Chrome_WidgetWin_1", False),
    ("EntoMatrix 0.1.0 - Google Chrome", "Chrome_WidgetWin_1", False),
    ("EntoMatrix", "CabinetWClass", False),                       # a folder of this name
    ("Inbox - Google Chrome", "Chrome_WidgetWin_1", False)])
def test_which_window_is_the_app(title, window_class, ours):
    assert wf.is_ours(title, window_class, "EntoMatrix") is ours


class Fake:
    def __init__(self, *answers):
        self.answers, self.shown = list(answers), []

    def find(self, name):
        return self.answers.pop(0) if self.answers else []

    def show(self, window, maximised):
        self.shown.append(window)
        self.maximised = maximised


ONE, TWO, SEARCH = (7, "EntoMatrix - Edge"), (9, "EntoMatrix - Edge"), (5, "EntoMatrix - Search - Edge")


def test_waits_for_the_window_and_shows_the_uppermost_once():
    windows = Fake([], [], [ONE, TWO])
    assert wf.look(windows, "EntoMatrix", 5) and windows.shown == [7]
    assert not wf.look(Fake(), "EntoMatrix", 0.3)


def test_a_window_from_before_gives_way_to_a_new_one():
    windows = Fake([SEARCH], [SEARCH], [SEARCH, ONE])
    assert wf.look(windows, "EntoMatrix", 5, before={SEARCH}) and windows.shown == [7]
    windows = Fake(*[[ONE]] * 20)                       # opened beside another tab of it: the same title
    assert wf.look(windows, "EntoMatrix", 5, before={ONE}, new_within=0.5) and windows.shown == [7]


def test_the_app_window_is_maximised_a_browser_window_is_not():
    for maximised in (True, False):
        windows = Fake([ONE])
        assert wf.look(windows, "EntoMatrix", 5, maximised=maximised) and windows.maximised == maximised


def test_the_address_to_type():
    assert launcher._address("http://127.0.0.1:8080/start") == "http://127.0.0.1:8080/"

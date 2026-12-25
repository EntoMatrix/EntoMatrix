"""An unchanged list is never pushed again: NiceGUI drops the typed filter when it is."""
from app.ui.live_select import set_options_if_changed


class _Select:
    def __init__(self, options):
        self.options, self.pushed = options, 0

    def set_options(self, options):
        self.options, self.pushed = options, self.pushed + 1


def test_equal_options_are_not_pushed():
    sel = _Select({1: "a", 2: "b"})
    set_options_if_changed(sel, {1: "a", 2: "b"})
    assert sel.pushed == 0


def test_changed_text_membership_or_order_is_pushed():
    for new in ({1: "a", 2: "c"}, {1: "a"}, {2: "b", 1: "a"}):
        sel = _Select({1: "a", 2: "b"})
        set_options_if_changed(sel, new)
        assert sel.pushed == 1 and sel.options == new

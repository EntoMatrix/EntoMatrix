"""``python -m pytest tools/texts``: every text of a page can be replaced, and only it changes."""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import apply  # noqa: E402
import extract  # noqa: E402
from pages import export  # noqa: E402


def edit(t, new):
    return {t.id: {"file": t.file, "old": t.text, "new": new, "note": "", "ok": False}}


def test_every_text_can_be_replaced_and_is_found_again():
    texts = export.texts()
    assert len({t.id for t in texts}) == len(texts)
    edits = {}
    for t in texts:
        if not t.by_hand:
            edits |= edit(t, t.text + (" and more" if t.html else " “more”, a \"quote\", it's a \\ and a rather long tail " * 3).rstrip())
    files, said, refused = apply.plan("export", edits)
    assert not refused and len(said) == len(edits)
    for file, code in files.items():
        got = apply._strings(code)
        for t in texts:
            if t.file == file and t.id in edits and not t.parts and not t.html:
                assert edits[t.id]["new"] in got
        assert max(map(len, code.splitlines())) < 260


def test_a_changing_part_can_be_moved_but_not_lost():
    # Any text with one changing part: the wording is the user's to change.
    t, part = next((t, found[0]) for t in export.texts()
                   if not t.by_hand and len(found := re.findall(r"\{[^{}]+\}", t.text)) == 1)
    files, _, refused = apply.plan("export", edit(t, f"Moved to the end: {part}"))
    assert not refused and re.search(r'f"Moved to the end: \{[^{}]+\}"', files[t.file])
    for bad in ("Some left out.", f"{part} {part}", f"{{other}} {part}", f"{part} }}", " "):
        files, _, refused = apply.plan("export", edit(t, bad))
        assert refused and not files


def test_what_the_program_needs_or_no_longer_has_is_refused():
    t = next(t for t in export.texts() if t.by_hand and t.text == "Short list")
    assert apply.plan("export", edit(t, "Brief"))[2]
    assert apply.plan("export", {"gone": {"file": "x", "old": "a", "new": "b", "note": "", "ok": False}})[2]


def test_what_was_put_in_is_off_the_list():
    """Otherwise the next run would find its text no longer and refuse everything."""
    a, b, c = [t for t in export.texts() if not t.by_hand][:3]
    done = edit(a, b.text) | edit(c, "Gone for good")          # as if a had become what b says
    done[c.id]["note"] = "ask"
    later = edit(b, "typed meanwhile")
    left = apply.left_over(done | later, done, export.texts())
    assert left == later | {c.id: done[c.id] | {"new": None}}
    assert not apply.plan("export", {c.id: left[c.id]})[2]


@pytest.mark.parametrize("source, expected", [("f'{n:,} of {len(x)}'", "{number} of {number 2}"),
                                              ("f\"{'is' if n else 'are'} left\"", "{is/are} left")])
def test_names_of_changing_parts(source, expected):
    s = extract.Source("", source)
    assert extract._read(s.tree.body[0].value, s)[0] == expected

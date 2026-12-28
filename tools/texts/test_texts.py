"""``python -m pytest tools/texts``: every text of a page can be replaced, and only it changes."""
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
    t = next(t for t in export.texts() if t.text == "{left out} confidential left out.")
    files, _, refused = apply.plan("export", edit(t, "Left out, because confidential: {left out}"))
    assert not refused and 'f"Left out, because confidential: {selection.left_out:,}"' in files[t.file]
    for bad in ("Some left out.", "{left out} {left out}", "{other} {left out}", "{left out} }", " "):
        files, _, refused = apply.plan("export", edit(t, bad))
        assert refused and not files


def test_what_the_program_needs_or_no_longer_has_is_refused():
    t = next(t for t in export.texts() if t.by_hand and t.text == "Short list")
    assert apply.plan("export", edit(t, "Brief"))[2]
    assert apply.plan("export", {"gone": {"file": "x", "old": "a", "new": "b", "note": "", "ok": False}})[2]


@pytest.mark.parametrize("source, expected", [("f'{n:,} of {len(x)}'", "{number} of {number 2}"),
                                              ("f\"{'is' if n else 'are'} left\"", "{is/are} left")])
def test_names_of_changing_parts(source, expected):
    s = extract.Source("", source)
    assert extract._read(s.tree.body[0].value, s)[0] == expected

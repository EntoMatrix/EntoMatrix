"""Every colour of the app has a name in theme_tokens.THEMES, so that a theme is one set of values."""
import re
from pathlib import Path

import pytest

from app.ui.theme_tokens import THEMES

UI = Path(__file__).resolve().parents[1] / "app" / "ui"
FILES = [p for p in UI.glob("*.py") if p.name != "theme_tokens.py"]
COLOUR = re.compile(r"(?<![&\w#])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})\b|rgba?\(\s*[0-9][^)]*\)")
# Tailwind's and Quasar's own palettes, and black and white by name.
NAMED = re.compile(r"\b(?:text|bg|border)-(?:gray|grey|red|green|blue|orange|amber|slate|zinc)-[0-9]+\b"
                   r"|(?:color|background):\s*(?:white|black|red|green|orange|gr[ae]y)\b|\bdark:[a-z]")

# What looks the same in every theme, and why.
FIXED = {
    "main.py": {"rgba(3,105,161,.14)", "#fff7ed"},          # marks on the sheet of labels, which is paper
    "annotation_chips.py": {"#000", "#fff"},                # text on a colour the user chose
    "tw_vocab_section.py": {"#254d0d"},                     # an example of a colour to type
    "specimen_map.py": {"rgba(0,0,0,.6)"},                  # a dot's shadow on the map tiles
    "map_picker.py": {"#fff", "#111", "#999", "#aaa", "#f0f4f8", "#0369a1", "rgba(255,255,255,.75)",
                      "rgba(0,0,0,.3)", "rgba(0,0,0,.4)", "rgba(0,0,0,.55)"},   # controls and pins on the tiles
}
# Rules only for themes with dark surfaces: Quasar's own dark rules, pictures, map tiles.
DARK_RULES = {"main.py": 7, "specimen_map.py": 1}


def _code(path: Path) -> str:
    """Without the numbers of issues, which look like short colours."""
    return re.sub(r"\(#\d+(?:[,/ ]+(?:step )?#?[\d.]+)*[^)]*\)|(?<=[\s(/])#\d{2,3}\b(?!\d)", "", path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_no_colour_is_written_outside_the_themes(path):
    code = _code(path)
    found = {c for c in COLOUR.findall(code)} - FIXED.get(path.name, set())
    assert not found | set(NAMED.findall(code)), "give it a name in theme_tokens.py"
    assert len(re.findall(r"^\s*(?:[^\n{]*, )?\.dark ", code, re.M)) == DARK_RULES.get(path.name, 0)


def test_every_name_that_is_used_exists():
    known = {f"--tp-{name}" for name in THEMES[":root"]} | {"--tp-header-h"}
    for path in FILES:
        code = path.read_text(encoding="utf-8")
        own = set(re.findall(r"(--tp-[a-z0-9-]+):", code))
        used = set(re.findall(r"var\((--tp-[a-z0-9-]+)", code))
        assert used <= known | own, path.name


def test_every_theme_has_every_name():
    names = [set(theme) for theme in THEMES.values()]
    assert all(n == names[0] for n in names)


def _light(colour: str) -> float:
    if colour.startswith("#"):
        digits = colour[1:] if len(colour) == 7 else "".join(c * 2 for c in colour[1:])
        parts = [int(digits[i:i + 2], 16) for i in (0, 2, 4)]
    else:
        parts = [int(x) for x in re.findall(r"\d+", colour)[:3]]
    r, g, b = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in (p / 255 for p in parts))
    return .2126 * r + .7152 * g + .0722 * b


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_light(a), _light(b)), reverse=True)
    return (high + .05) / (low + .05)


@pytest.mark.parametrize("selector", THEMES)
def test_text_can_be_read_in_every_theme(selector):
    t = THEMES[selector]
    poor = [(text, surface, round(_contrast(t[text], t[surface]), 1))
            for text in ("heading", "base-content", "base-soft", "secondary", "link", "danger", "warning", "success")
            for surface in ("base-background", "base-foreground", "section")
            if _contrast(t[text], t[surface]) < 4]
    poor += [(fill, round(_contrast(t["on-fill"], t[fill]), 1))
             for fill in t if fill.startswith(("fill-", "mode-")) if _contrast(t["on-fill"], t[fill]) < 4.5]
    assert not poor
    assert t["base-muted"] not in (t["section"], t["base-foreground"])      # bars and pills stand on both

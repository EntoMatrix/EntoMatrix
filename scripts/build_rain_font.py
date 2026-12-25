"""Build app/static/fonts/WeevilRain-Italic.woff: the letters of the start screen's rain.

A small part of the label font (Fira Sans Compressed Italic), small enough to be written into
the splash page: Firefox does not let a page opened as a file load a font from another folder.
"Fira" is a reserved font name, so the changed font needs its own (SIL OFL 1.1, section 3).

    python scripts/build_rain_font.py
"""
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

FONTS = Path(__file__).resolve().parents[1] / "app" / "static" / "fonts"
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-äëïöüæœéèç"


def build(target: Path = FONTS / "WeevilRain-Italic.woff") -> Path:
    font = TTFont(FONTS / "FiraSansCompressed-Italic.ttf", recalcTimestamp=False)
    options = subset.Options(layout_features=["kern"], hinting=False, name_IDs=[0, 1, 2, 3, 4, 6, 13, 14])
    cut = subset.Subsetter(options)
    cut.populate(text=LETTERS)
    cut.subset(font)
    for name_id, text in {1: "Weevil Rain", 3: "WeevilRain-Italic", 4: "Weevil Rain Italic",
                          6: "WeevilRain-Italic"}.items():
        font["name"].setName(text, name_id, 3, 1, 0x409)
    font.flavor = "woff"
    font.save(target)
    return target


if __name__ == "__main__":
    out = build()
    print(out, out.stat().st_size, "bytes")

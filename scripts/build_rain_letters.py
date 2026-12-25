"""Build app/static/rain_letters.json: the letters of the start screen's rain as outlines.

From the label font (Fira Sans Compressed). Outlines instead of a font file, because a font
loads a moment late: the rain has to be complete in the very first frame of a page, or it
blinks when the browser switches from the splash to the app. {letter: [advance, SVG path]},
in thousandths of the font size, y upwards.

    python scripts/build_rain_letters.py
"""
import json
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-äëïöüæœéèç"


def outlines(face: str, letters: str) -> dict[str, list]:
    font = TTFont(STATIC / "fonts" / f"FiraSansCompressed-{face}.ttf")
    assert font["head"].unitsPerEm == 1000
    glyphs, names = font.getGlyphSet(), font.getBestCmap()
    out = {}
    for letter in letters:
        pen = SVGPathPen(glyphs, ntos=lambda v: str(round(v)))
        glyphs[names[ord(letter)]].draw(pen)
        out[letter] = [glyphs[names[ord(letter)]].width, pen.getCommands()]
    return out


if __name__ == "__main__":
    target = STATIC / "rain_letters.json"
    target.write_text(json.dumps({**outlines("Italic", LETTERS), **outlines("Bold", "01")},
                                 ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(target, target.stat().st_size, "bytes")

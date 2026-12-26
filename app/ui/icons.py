"""The app's own icons, for places where no Material icon says what is meant.

Written in Quasar's own form for a drawn icon, so a name from here goes wherever a Material
icon name does (`ui.icon`, `ui.tab(icon=...)`, `ui.button(icon=...)`) and takes the colour of
the text around it: `path@@style@@transform`, joined by `&&`, then `|viewBox`. Each path must
start with M. Drawn on 24 x 24, like the Material icons.
"""
from __future__ import annotations

_FILL = "fill:currentColor"


def _line(width: float) -> str:
    return (f"fill:none;stroke:currentColor;stroke-width:{width};"
            "stroke-linecap:round;stroke-linejoin:round")


_WEEVIL = (
    ("M11.45 10.6H8.5C7.2 12 6.8 14 7.2 16c.5 2.4 2.2 4.2 4.25 4.7z"             # wing cases
     "M12.55 10.6h2.95c1.3 1.4 1.7 3.4 1.3 5.4-.5 2.4-2.2 4.2-4.25 4.7z"
     "M9 9.6C9 7.6 10 6.2 12 6.2s3 1.4 3 3.4z", _FILL),                          # thorax
    ("M12 6.5V2.6", _line(1.9)),                                                 # snout
    ("M11.4 4.6 9 4 8 2M12.6 4.6 15 4 16 2", _line(1)),                          # antennae
    ("M9 8.6 6.3 7.6 5.2 5M7.3 13 4.6 12.6 3 14.6M7.7 17.2 5.2 18 4.4 21"        # legs; the
     "M15 8.6 17.7 7.6 18.8 5M16.7 13 19.4 12.6 21 14.6", _line(1.4)),           # plus is the 6th
)

# A weevil with a plus: enter a new specimen.
DIGITIZE = "&&".join(
    [f"{path}@@{style}@@translate(-2 -.6) scale(.95)" for path, style in _WEEVIL]
    + [f"M19.5 15.6v6.4M16.3 18.8h6.4@@{_line(2.2)}"]) + "|0 0 24 24"

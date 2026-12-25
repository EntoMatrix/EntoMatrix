"""Reading a coordinate as it was typed or pasted — the only owner of that question.

A decimal comma becomes a point, and "latitude, longitude" in one text becomes both. What
can be read in more than one way ("48,137,11"), or not at all, is None: the caller leaves
the text as typed, and the save refuses it. Never a guess (#62).
"""
from __future__ import annotations

import re

_NUMBER = r"[-+]?\d+(?:[.,]\d+)?"
_ONE = re.compile(rf"({_NUMBER})\s*°?\s*([NSEW]?)", re.I)
_TWO = re.compile(rf"({_NUMBER})\s*°?\s*([NS]?)(\s*[,;]\s*|\s+)({_NUMBER})\s*°?\s*([EW]?)"
                  r"(?:\t(\d+))?", re.I)       # the app's Copy buttons: lat, lon, radius, by tabs


def _signed(number: str, direction: str) -> str | None:
    """With a point; S and W are negative. None for a sign and a direction together."""
    number = number.replace(",", ".")
    if direction and number[0] in "+-":
        return None
    return ("-" if direction.upper() in ("S", "W") and direction else "") + number.lstrip("+")


def _one(text: str | None, directions: str) -> str | None:
    m = _ONE.fullmatch(str(text or "").strip())
    return _signed(*m.groups()) if m and m[2].upper() in ("", *directions) else None


def read_longitude(text: str | None) -> str | None:
    return _one(text, "EW")


def read_latitude(text: str | None) -> tuple[str, str | None, str | None] | None:
    """(latitude, longitude, uncertainty in m); the last two are None when not in the text.

    "48,1" is 48.1: whole degrees for both would be written "48, 1"."""
    single = _one(text, "NS")
    if single is not None:
        return single, None, None
    m = _TWO.fullmatch(str(text or "").strip().strip("()[]").strip())
    if m is None:
        return None
    lat, ns, separator, lon, ew, radius = m.groups()
    if separator == "," and "," in lat + lon:       # "48,137,11": which comma separates?
        return None
    lat, lon = _signed(lat, ns), _signed(lon, ew)
    if lat is None or lon is None or abs(float(lat)) > 90 or abs(float(lon)) > 180:
        return None
    return lat, lon, radius

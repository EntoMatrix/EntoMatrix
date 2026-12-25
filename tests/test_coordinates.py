"""Coordinates as people type and paste them (services/coordinates)."""
import pytest

from app.services.coordinates import read_latitude, read_longitude


@pytest.mark.parametrize("text, expected", [
    ("48.137", ("48.137", None)),
    ("48,1", ("48.1", None)),                    # a decimal comma, not latitude 48, longitude 1
    ("48,11", ("48.11", None)),
    ("-33,9 ", ("-33.9", None)),
    ("48.137, 11.575", ("48.137", "11.575")),
    ("48.137,11.575", ("48.137", "11.575")),
    ("48.137 -11.575", ("48.137", "-11.575")),
    ("48, 11", ("48", "11")),
    ("48,137 11,575", ("48.137", "11.575")),
    ("48,137; 11,575", ("48.137", "11.575")),
    ("48,137, 11,575", ("48.137", "11.575")),
    ("(48.137, 11.575)", ("48.137", "11.575")),
    ("33.9° S, 18.4° E", ("-33.9", "18.4")),
    ("33,9 S", ("-33.9", None)),
])
def test_read(text, expected):
    assert read_latitude(text) == (*expected, None)


def test_what_the_copy_buttons_copy():
    """map_picker and record_sheet: latitude, longitude and radius, separated by tabs."""
    assert read_latitude("48.137\t11.575\t250") == ("48.137", "11.575", "250")
    assert read_latitude("48.137\t-11.575\t") == ("48.137", "-11.575", None)


@pytest.mark.parametrize("text", [
    "", None, "48x", "48,", "48,137,11",         # 48.137 / 11 or 48 / 137.11
    "48,137,11,575", "91.5, 11.5", "48.1, 181",
    "48°08'14\"N 11°34'31\"E",                   # was read as 48 / 8
    "-33.9 S", "48.1 E", "48.1, 11.5, 12.5", "48.1 11.5 250",
])
def test_unclear_is_left_as_typed(text):
    assert read_latitude(text) is None


def test_longitude():
    assert read_longitude("11,575") == "11.575"
    assert read_longitude("70,5 W") == "-70.5"
    assert read_longitude("48.1, 11.5") is None
    assert read_longitude("70.5 N") is None

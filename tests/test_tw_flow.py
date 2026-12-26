"""The graph of the TaxonWorks page (pure)."""
import re
import xml.etree.ElementTree as ET

import pytest

from app.ui.tw_flow import H, flow_svg

FULL = {"total": 40, "not_eligible": 12, "eligible": 28, "leaked": 5, "not_uploaded": 10,
        "synced": 14, "diverged": 3, "not_fully_checked": 1}


def _boxes(svg):
    ET.fromstring(svg.replace("data-box", "data_box"))                   # well formed
    return re.findall(r'<rect x="([\d.-]+)" y="([\d.-]+)"', svg)


def _keys(svg):
    return re.findall(r'data-box="(\w+)"', svg)


def test_everything_is_there_and_uploaded_is_the_sum():
    svg = flow_svg(FULL)
    assert len(_boxes(svg)) == 9
    assert sorted(_keys(svg)) == sorted(set(FULL))                       # "Uploaded" is no list
    assert re.search(r">18</text><text[^>]*>Uploaded<", svg)


def test_a_box_with_nothing_is_left_out():
    svg = flow_svg({"total": 28, "eligible": 28, "synced": 28})
    assert _keys(svg) == ["eligible", "synced", "total"] and len(_boxes(svg)) == 4


def test_before_a_check_the_unknown_is_not_drawn_as_nothing():
    svg = flow_svg(FULL, checked=False)
    assert sorted(_keys(svg)) == ["check", "eligible", "not_eligible", "total"]
    assert "Uploaded" not in svg and "Leaked" not in svg


@pytest.mark.parametrize("counts", [{"total": 5, "not_eligible": 5}, {"total": 5, "eligible": 5}])
def test_a_first_check_can_always_be_started(counts):
    assert "check" in _keys(flow_svg(counts, checked=False))


def test_nothing_at_all():
    assert flow_svg({}) == ""


def test_the_chosen_box_is_marked():
    svg = flow_svg(FULL, selected="diverged")
    assert re.findall(r'fl-on"[^>]*data-box="(\w+)"', svg) == ["diverged"]


def test_only_results_are_filled():
    svg = flow_svg(FULL)
    assert sorted(re.findall(r'<g class="fl-result[^"]*" data-box="(\w+)"', svg)) == [
        "diverged", "leaked", "not_fully_checked", "not_uploaded", "synced"]


def test_no_two_boxes_touch_whatever_is_in_them():
    optional = ["not_eligible", "leaked", "not_uploaded", "synced", "diverged", "not_fully_checked"]
    for mask in range(1, 2 ** len(optional)):
        c = {k: 1 for i, k in enumerate(optional) if mask >> i & 1}
        c["eligible"] = sum(c.get(k, 0) for k in optional[2:])
        c["total"] = c["eligible"] + c.get("not_eligible", 0)
        if not c["total"] or ("leaked" in c and "not_eligible" not in c):
            continue
        svg = flow_svg(c)
        top, height = map(float, re.search(r'viewBox="0 ([\d.-]+) \d+ ([\d.-]+)"', svg).groups())
        columns = {}
        for x, y in _boxes(svg):
            columns.setdefault(x, []).append(float(y))
            assert top <= float(y) and float(y) + H <= top + height
        for ys in columns.values():
            ys.sort()
            assert all(b - a >= H + 8 for a, b in zip(ys, ys[1:])), c

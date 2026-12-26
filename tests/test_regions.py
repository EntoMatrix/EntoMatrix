"""Regions by name, and shapes drawn on the map (#188). Nothing goes over the network here."""
import asyncio
import json

import httpx
import pytest
import shapely
from shapely.geometry import box, mapping

from app.services import geocoding, regions
from app.services.permit_area import AreaError, count_inside, from_geometry, stored

SQUARE = box(10, 50, 11, 51)


@pytest.fixture
def net(monkeypatch, tmp_path):
    """A network made for the test: ``net(handler)``. The folder is empty."""
    real = httpx.AsyncClient
    monkeypatch.setattr(regions, "boundaries_dir", lambda: tmp_path)
    monkeypatch.setattr(geocoding, "_MIN_GAP_S", 0)
    monkeypatch.setattr(geocoding, "_RETRY_AFTER_S", 0)
    monkeypatch.setattr(geocoding, "_lock", asyncio.Lock())
    return lambda handler: monkeypatch.setattr(
        regions.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def _feature(geom, **p):
    return {"type": "Feature", "geometry": mapping(geom), "properties": p}


def _osm(*features):
    return lambda _r: httpx.Response(200, json={"type": "FeatureCollection", "features": list(features)})


def test_search_keeps_areas_only_and_names_the_source(net):
    crete = dict(type="administrative", addresstype="state", name="Region of Crete", display_name="x",
                 namedetails={"name": "Περιφέρεια Κρήτης", "name:en": "Region of Crete"},
                 address={"country": "Greece", "country_code": "gr"})
    park = dict(type="national_park", name="Harz National Park", display_name="x",
                namedetails={"name": "Nationalpark Harz"}, address={"country": "Germany", "country_code": "de"})
    net(_osm(_feature(SQUARE, **crete), _feature(SQUARE, **park), _feature(SQUARE, **park),
             _feature(SQUARE.centroid, type="city", name="Point", display_name="Point")))
    a, b = asyncio.run(regions.search("x"))
    assert (a.name, a.kind, a.country, a.country_code) == ("Region of Crete", "State", "Greece", "GR")
    assert (b.name, b.kind) == ("Nationalpark Harz", "National park")       # as written there
    assert "OpenStreetMap" in b.area.source and "ODbL" in b.area.source
    assert shapely.from_wkt(b.area.wkt).equals(SQUARE)


@pytest.mark.parametrize("answer", [httpx.Response(429), httpx.Response(200, json={"error": "x"}),
                                    httpx.Response(200, text="<html>")])
def test_a_failed_search_is_not_an_empty_one(net, answer):
    net(lambda _r: answer)
    with pytest.raises(regions.LookupFailed):
        asyncio.run(regions.search("x"))


def _gb(levels, status=200):
    def handler(request):
        url = str(request.url)
        if url.endswith("/DEU/ALL/"):
            return httpx.Response(200, json=[dict(
                boundaryType=k, boundaryYearRepresented="2021", boundarySource="An office",
                boundaryLicense="A licence", gjDownloadURL=f"https://x.test/{k}") for k in levels])
        level = url.rsplit("/", 1)[1]
        assert level in regions._LEVELS, "a level nobody needs was fetched"
        if level == "ADM2" and status != 200:
            return httpx.Response(status)
        return httpx.Response(200, json={"type": "FeatureCollection", "features": [
            _feature(SQUARE, shapeName=n) for n in levels[level]]})
    return handler


LEVELS = {"ADM0": ["Germany"], "ADM1": ["Thüringen", "Oberharz"], "ADM2": ["Harz", "Harzburg", ""],
          "ADM4": ["Harz village"]}


def test_a_country_is_loaded_once_and_searched_here(net):
    net(_gb(LEVELS))
    told = []
    asyncio.run(regions.load_country("de", told.append))
    assert regions.loaded_countries() == ["DE"] and told
    net(lambda _r: pytest.fail("searched over the network"))
    assert [r.name for r in regions.search_loaded("harz")] == ["Harz", "Harzburg", "Oberharz"]
    (hit,) = regions.search_loaded("THURINGEN")                  # no accent, no case
    assert (hit.name, hit.kind, hit.country, hit.source) == ("Thüringen", "Level 1", "Germany", "geoBoundaries 2021")
    assert hit.area.source == "geoBoundaries 2021 (An office; A licence)"
    assert shapely.from_wkt(hit.area.wkt).equals(SQUARE)
    assert regions.search_loaded("%") == regions.search_loaded(" ") == []


@pytest.mark.parametrize("handler", [_gb(LEVELS, status=500), lambda _r: httpx.Response(404),
                                     lambda _r: httpx.Response(200, text="<html>")])
def test_a_country_is_loaded_whole_or_not_at_all(net, handler, tmp_path):
    net(handler)
    with pytest.raises(regions.LookupFailed):
        asyncio.run(regions.load_country("DE"))
    assert regions.loaded_countries() == [] and list(tmp_path.iterdir()) == []


def test_drawing_adds_and_cuts_and_keeps_the_rest():
    first = regions.change(None, regions.drawn_polygon([(10, 50), (11, 50), (11, 51), (10, 51)]), cut=False)
    assert (first.name, first.source) == ("Drawn on the map", "drawn on the map")
    found = from_geometry(SQUARE, "Harz", "An office")
    less = regions.change(found, box(10.5, 49, 12, 52), cut=True)
    assert shapely.from_wkt(less.wkt).equals(box(10, 50, 10.5, 51))
    assert (less.name, less.source) == ("Harz", "An office; changed on the map")
    more = regions.change(less, box(20, 50, 21, 51), cut=False)
    assert more.n_polygons == 2 and more.source == "An office; changed on the map"     # said once


def test_drawing_refuses_what_it_cannot_mean():
    found = from_geometry(SQUARE, "Harz")
    for corners in ([(10, 50), (11, 51)], [(10, 50), (11, 51), (11, 50), (10, 51)]):
        with pytest.raises(AreaError):
            regions.drawn_polygon(corners)
    for shape_, cut in ((box(9, 49, 12, 52), True), (box(30, 50, 31, 51), True), (box(10.2, 50.2, 10.4, 50.4), False)):
        with pytest.raises(AreaError):
            regions.change(found, shape_, cut=cut)
    with pytest.raises(AreaError):
        regions.change(None, SQUARE, cut=True)


def test_across_the_180th_meridian_is_said():
    with pytest.raises(AreaError, match="180"):
        regions.drawn_polygon([(179, 0), (182, 0), (182, 2)])


def test_a_map_turned_round_the_world_gives_the_same_place():
    assert regions.drawn_polygon([(370, 50), (371, 50), (371, 51)]).equals(
        regions.drawn_polygon([(10, 50), (11, 50), (11, 51)]))


def test_inside_takes_latitude_first():
    assert count_inside(SQUARE.wkt, [(50.5, 10.5), (10.5, 50.5)]) == [True, False]
    assert count_inside(SQUARE.wkt, []) == []


def test_a_saved_area_is_not_rewritten():
    wkt = "POLYGON ((10 50, 11 50, 11 51, 10 51, 10 50))"
    assert stored(wkt, "a.gpkg", None).wkt == wkt and stored(wkt, "a.gpkg", None).source == ""

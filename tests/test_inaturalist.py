"""Reading iNaturalist observations for a collecting event (#193). No test asks the real site."""
import asyncio

import httpx
import pytest

import app.services.external_ids as ext_svc
import app.services.inaturalist as inat
from app.models import CollectingEvent
from tests.test_explore import _fixture, _taxon

# As answered for observation 2 on 2026-12-27, shortened.
RAW = {"id": 2, "uri": "http://www.inaturalist.org/observations/2", "observed_on": "2008-03-20",
       "time_observed_at": "2008-03-20T12:00:00-07:00", "location": "37.8734016418,-122.2649993896",
       "positional_accuracy": None, "public_positional_accuracy": None, "obscured": False,
       "taxon": {"name": "Schoenoplectus californicus", "rank": "species", "iconic_taxon_name": "Plantae"},
       "user": {"login": "kueda", "name": "Ken-ichi Ueda"}}


def test_links_as_they_are_pasted():
    text = """https://www.inaturalist.org/observations/12, inaturalist.org/observations/7
      https://mexico.inaturalist.org/observations/9?locale=de http://www.inaturalist.ca/observations/12#a
      https://spain.inaturalist.org/observations/5/  https://observation.org/observation/8/ Aus"""
    assert inat.read_links(text) == ([12, 7, 9, 5], ["https://observation.org/observation/8/", "Aus"])
    assert inat.read_links("https://www.inaturalist.org/observations?user=me")[0] == []
    assert inat.read_links("  ") == ([], [])


def test_the_answer_is_read():
    o = inat.parse(RAW)
    assert (o.id, o.name, o.code, o.day, o.time, o.observer) \
        == (2, "Schoenoplectus californicus", "ICN", "2008-03-20", "12:00", "Ken-ichi Ueda")
    assert (o.rank, o.rank_note) == ("species", "")
    assert (round(o.lat, 3), round(o.lon, 3), o.accuracy_m) == (37.873, -122.265, None)
    bare = inat.parse({"id": 3, "taxon": None, "user": None, "location": None})
    assert (bare.name, bare.code, bare.lat, bare.day) == ("", None, None, "")
    assert [inat.parse(RAW | {"user": u}).observer for u in (
        {"login": "kueda", "name": None}, {"login": "kueda", "name": " "}, {"login": "kueda", "name": "Ken-ichi  Ueda "})] \
        == ["kueda", "kueda", "Ken-ichi Ueda"]


def _answer(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_fetch_keeps_the_order_and_names_the_missing(monkeypatch):
    asked = []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={"results": [RAW, RAW | {"id": 1}]})
    _answer(monkeypatch, handler)
    found, missing = asyncio.run(inat.fetch([1, 99, 2]))
    assert ([o.id for o in found], missing) == ([1, 2], [99])
    assert asked == ["https://api.inaturalist.org/v1/observations/1,99,2?per_page=200"]


@pytest.mark.parametrize("handler, says", [
    (lambda r: httpx.Response(429), "too many requests"),
    (lambda r: httpx.Response(503), "503"),
    (lambda r: httpx.Response(200, text="<html>"), "could not be read"),
    (lambda r: httpx.Response(200, json={"error": "x"}), "could not be read"),
    (lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")), "internet"),
    (lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("x")), "in time"),
])
def test_a_failure_says_why(monkeypatch, handler, says):
    _answer(monkeypatch, handler)
    with pytest.raises(inat.LookupFailed, match=says):
        asyncio.run(inat.fetch([1]))


def test_a_name_is_only_taken_when_there_is_no_doubt(session):
    f = _fixture(session)

    def of(name, code="ICZN", rank="species"):
        return inat.local_taxon(session, inat.Observation(1, name, code, rank=rank))
    assert of("Otiorhynchus sulcatus") == f["sp1"]
    assert of("Otiorhynchus sulcatus", None) is None           # animal or plant? the user says
    assert of("Otiorhynchus sulcatus", "ICN") is None           # a plant of that name is not it
    assert of("Otiorhynchus sulcatus", rank="complex") is None  # spelled like the species, but wider
    assert of("Otiorhynchus", rank="subgenus") is None
    assert of("Otiorhynchus", rank="genus") == f["gen"] and of("") is None and of("Aus bus") is None
    sub = _taxon(session, "Carabus (Eucarabus) arvensis", "species", parent=f["gen"])
    assert of("Carabus arvensis") == sub
    _taxon(session, "Carabus (Aus) arvensis", "species", parent=f["gen"])
    assert of("Carabus arvensis") is None                       # two: the user decides


def test_recorded_already(session):
    from app.services.field_occurrence import create_field_occurrence
    f = _fixture(session)
    fo = create_field_occurrence(session, collecting_event_id=f["de"].id, taxon_id=f["sp1"].id)
    ext_svc.add_identifier(session, target_kind="field_occurrence", target_id=fo.id,
                           value="https://www.inaturalist.org/observations/123?x=1")
    assert inat.recorded_as(session, 123) == "a field occurrence"
    assert inat.recorded_as(session, 12) is None and inat.recorded_as(session, 1234) is None


@pytest.mark.parametrize("seen, event, expected", [
    ({}, {}, ("22 m away (±10 m)", "same day, 14:32", False, False)),
    ({"lat": 47.5}, {}, ("6.3 km away (±10 m)", "same day, 14:32", True, False)),
    ({"day": "2024-06-18", "time": ""}, {}, ("22 m away (±10 m)", "3 days later", False, True)),
    ({"day": "2024-06-14", "time": ""}, {}, ("22 m away (±10 m)", "1 day earlier", False, True)),
    ({"time": ""}, {"event_date": "2024-06-10/2024-06-20"},
     ("22 m away (±10 m)", "within the event's dates", False, False)),
    ({"time": ""}, {"event_date": "2024-06"}, ("22 m away (±10 m)", "within the event's dates", False, False)),
    ({"obscured": True}, {}, ("22 m away, place obscured on iNaturalist", "same day, 14:32", False, False)),
    ({"lat": None, "day": ""}, {}, ("no place on iNaturalist", "no date on iNaturalist", False, False)),
    ({"time": ""}, {"decimal_latitude": None, "event_date": None},
     ("the event has no coordinates", "2024-06-15, the event has no date", False, False)),
])
def test_how_far_off(seen, event, expected):
    o = inat.Observation(**({"id": 1, "name": "", "code": None, "day": "2024-06-15", "time": "14:32",
                             "lat": 47.4432, "lon": 11.264, "accuracy_m": 10} | seen))
    ev = CollectingEvent(**({"decimal_latitude": 47.443, "decimal_longitude": 11.264,
                             "coordinate_uncertainty_in_meters": 100, "event_date": "2024-06-15"} | event))
    got = inat.offset(o, ev)
    assert (got.place, got.time, got.far, got.other_day) == expected


def _photo(i, **more):
    return {"id": i, "license_code": "cc-by-nc", "hidden": False, "attribution": "(c) Ann Example, some rights reserved (CC BY-NC)",
            "url": f"https://inaturalist-open-data.s3.amazonaws.com/photos/{i}/square.jpg"} | more


def test_photos_and_sounds_are_read():
    o = inat.parse(RAW | {"photos": [
        _photo(1), _photo(2, license_code=None, attribution="(c) Bea Sample, all rights reserved",
                          url="https://static.inaturalist.org/photos/2/square.jpeg?1"),
        _photo(3, license_code="cc0", attribution="sin derechos reservados"), _photo(4, hidden=True),
        _photo(5, url="https://example.org/photos/5/square.jpg"), _photo(6, url="http://static.inaturalist.org/6/square.jpg")],
        "sounds": [{"id": 7, "license_code": "cc-by", "attribution": "x", "file_url": "https://static.inaturalist.org/sounds/7.wav?9"}]})
    assert [(f.kind, f.name, f.photographer, f.licence, f.open) for f in o.files] == [
        ("Image", "iNaturalist 1.jpg", "Ann Example", "CC BY-NC", True),
        ("Image", "iNaturalist 2.jpeg", "Bea Sample", "All rights reserved", False),
        ("Image", "iNaturalist 3.jpg", "Ken-ichi Ueda", "CC0", True),
        ("Sound", "iNaturalist 7.wav", "Ken-ichi Ueda", "CC BY", True)]
    assert o.files[0].url.endswith("/1/original.jpg") and o.files[0].preview.endswith("/1/small.jpg")
    assert o.files[0].page == "https://www.inaturalist.org/photos/1"
    assert inat.parse(RAW).files == ()


def test_the_licences_are_those_of_the_forms():
    from app.vocab import LICENSE_OPTIONS
    assert set(inat._LICENCES.values()) <= set(LICENSE_OPTIONS)


@pytest.mark.parametrize("answer, says", [
    (httpx.Response(200, content=b"\xff\xd8", headers={"content-type": "image/jpeg"}), None),
    (httpx.Response(200, text="<html>", headers={"content-type": "text/html"}), "did not send"),
    (httpx.Response(200, content=b"", headers={"content-type": "image/jpeg"}), "empty"),
    (httpx.Response(403), "403")])
def test_a_photo_is_fetched(monkeypatch, answer, says):
    _answer(monkeypatch, lambda request: answer)
    file = inat.parse(RAW | {"photos": [_photo(1)]}).files[0]
    if says is None:
        assert asyncio.run(inat.download(file)) == b"\xff\xd8"
    else:
        with pytest.raises(inat.LookupFailed, match=says):
            asyncio.run(inat.download(file))

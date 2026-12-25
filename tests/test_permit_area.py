"""The area of a permit: which files are taken, which refused, and distances to its border."""
import io
import json
import math
import zipfile

import geopandas
import pytest
from pyproj import Geod
from shapely.geometry import GeometryCollection, LineString, MultiPolygon, Point, Polygon, box

from app.services import permit_area as pa

SQUARE = box(11.0, 47.0, 11.2, 47.1)
geod = Geod(ellps="WGS84")


def _file(tmp_path, geoms, crs, name, **kw):
    path = tmp_path / name
    geopandas.GeoDataFrame({"n": range(len(geoms))}, geometry=geoms, crs=crs).to_file(path, **kw)
    return path


def _zipped(path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in path.parent.glob(path.stem + ".*"):
            z.write(f, f.name)
    return buf.getvalue()


def _same_place(info):
    import shapely
    got = shapely.from_wkt(info.wkt)
    return got.symmetric_difference(SQUARE).area < 1e-4 * SQUARE.area


@pytest.mark.parametrize("name, epsg", [
    ("a.gpkg", 4326), ("a.gpkg", 25832), ("a.gpkg", 31468), ("a.geojson", 4326), ("a.kml", 4326)])
def test_files_arrive_in_wgs84(tmp_path, name, epsg):
    geom = geopandas.GeoSeries([SQUARE.segmentize(0.01)], crs=4326).to_crs(epsg).iloc[0]
    kw = {"driver": "KML"} if name.endswith("kml") else {}
    info = pa.from_file(_file(tmp_path, [geom], epsg, name, **kw).read_bytes(), name)
    assert _same_place(info) and info.n_polygons == 1
    assert info.km2 == pytest.approx(169.1, rel=0.01) and "1 polygon, 169 km²" == info.summary


def test_zipped_shapefile_and_one_without_prj(tmp_path):
    path = _file(tmp_path, [SQUARE], 4326, "s.shp")
    assert _same_place(pa.from_file(_zipped(path), "s.zip"))
    path.with_suffix(".prj").unlink()
    with pytest.raises(pa.AreaError, match="which coordinate system"):
        pa.from_file(_zipped(path), "s.zip")


def test_a_geopackage_without_a_crs_is_refused(tmp_path):
    path = _file(tmp_path, [SQUARE], None, "n.gpkg")
    with pytest.raises(pa.AreaError, match="which coordinate system"):
        pa.from_file(path.read_bytes(), "n.gpkg")


@pytest.mark.parametrize("data, name, match", [
    (b"x", "area.docx", "use GeoPackage"), (b"x", "area.shp", "one .zip"),
    (b"not a file", "a.gpkg", "cannot be read"), (b"not a zip", "a.zip", "cannot be read")])
def test_unusable_files(data, name, match):
    with pytest.raises(pa.AreaError, match=match):
        pa.from_file(data, name)


def test_no_polygon_and_left_out_objects(tmp_path):
    points = _file(tmp_path, [Point(11, 47)], 4326, "p.geojson").read_bytes()
    with pytest.raises(pa.AreaError, match="no polygon"):
        pa.from_file(points, "p.geojson")
    mixed = _file(tmp_path, [SQUARE, Point(11, 47), LineString([(11, 47), (12, 48)])], 4326,
                  "m.geojson").read_bytes()
    assert "2 other objects (points, lines) left out" in pa.from_file(mixed, "m.geojson").summary


def test_two_layers_with_polygons_are_not_guessed(tmp_path):
    path = _file(tmp_path, [SQUARE], 4326, "two.gpkg", layer="north")
    _file(tmp_path, [SQUARE], 4326, "two.gpkg", layer="south", mode="a")
    with pytest.raises(pa.AreaError, match="north, south"):
        pa.from_file(path.read_bytes(), "two.gpkg")


def test_wkt():
    assert _same_place(pa.from_wkt(SQUARE.wkt))
    utm = geopandas.GeoSeries([SQUARE.segmentize(0.01)], crs=4326).to_crs(25832).iloc[0]
    assert _same_place(pa.from_wkt(f"SRID=25832; {utm.wkt}"))
    for text, match in ((utm.wkt, "not longitude and latitude"), ("POLYGON 1 2", "not valid WKT"),
                        ("", "not valid WKT"), ("SRID=1;" + SQUARE.wkt, "Unknown"),
                        ("POINT (11 47)", "no polygon")):
        with pytest.raises(pa.AreaError, match=match):
            pa.from_wkt(text)


@pytest.mark.parametrize("lat, lon, inside, to", [
    (47.05, 11.01, True, (47.05, 11.0)), (47.05, 10.9, False, (47.05, 11.0)),
    (47.2, 11.1, False, (47.1, 11.1)), (46.9, 10.9, False, (47.0, 11.0))])
def test_border_distance_is_the_geodesic_one(lat, lon, inside, to):
    want = geod.inv(lon, lat, to[1], to[0])[2]
    got_inside, got = pa.Area(SQUARE.wkt).border_distance(lat, lon, 1e6)
    assert got_inside is inside and got == pytest.approx(want, rel=2e-3)


def test_far_points_are_only_called_far_when_they_are():
    """The cheap box test must never claim more distance than there is."""
    for lat in (-60, 0, 46, 47.05, 48, 70):
        for lon in (-170, -20, 5, 10.9, 11.1, 12, 60, 179):
            if SQUARE.covers(Point(lon, lat)):
                continue
            near = pa.Area(SQUARE.wkt)
            true = near.border_distance(lat, lon, math.inf)[1]
            assert near._box_distance(lat, lon) <= true * 1.0001


def test_hole_and_parts():
    ring = Polygon(box(10, 46, 12, 48).exterior, [SQUARE.exterior])
    area = pa.Area(MultiPolygon([ring, box(20, 46, 21, 47)]).wkt)
    assert area.border_distance(47.05, 11.1, 1e6)[0] is False          # in the hole
    assert area.border_distance(46.5, 20.5, 1e6)[0] is True


def test_geojson_text_with_z(tmp_path):
    data = {"type": "Polygon", "coordinates": [[[11, 47, 5], [11.2, 47, 5], [11.2, 47.1, 5],
                                                [11, 47.1, 5], [11, 47, 5]]]}
    info = pa.from_file(json.dumps(data).encode(), "z.geojson")
    assert _same_place(info) and "Z" not in info.wkt


def test_an_area_across_the_180_degree_meridian_is_refused(tmp_path):
    fiji = _file(tmp_path, [box(2.9e6, -2.0e6, 3.6e6, -1.6e6)], 3832, "fiji.gpkg").read_bytes()
    with pytest.raises(pa.AreaError, match="180° meridian"):
        pa.from_file(fiji, "fiji.gpkg")
    assert pa.from_wkt("POLYGON((-180 -80, 180 -80, 180 80, -180 80, -180 -80))").n_polygons == 1


def test_a_polygon_collected_with_a_label_point(tmp_path):
    both = GeometryCollection([SQUARE, Point(11.1, 47.05)])
    info = pa.from_file(_file(tmp_path, [both], 4326, "c.geojson").read_bytes(), "c.geojson")
    assert _same_place(info) and "1 other object" in info.summary


def test_a_border_on_180_and_the_whole_world_are_fine(tmp_path):
    import shapely
    info = pa.from_wkt("SRID=3832;" + shapely.to_wkt(shapely.transform(
        box(170, -20, 180, -10), lambda c: pa._xy(pa.Transformer.from_crs(4326, 3832, always_xy=True), c))))
    assert shapely.from_wkt(info.wkt).bounds == pytest.approx((170, -20, 180, -10), abs=1e-5)
    edge = 20037508.342789244
    world = pa.from_file(_file(tmp_path, [box(-edge, -1e7, edge, 1e7)], 3857, "w.gpkg").read_bytes(), "w.gpkg")
    west, _, east, _ = shapely.from_wkt(world.wkt).bounds
    assert (west, east) == pytest.approx((-180, 180), abs=1e-5)


def test_coordinates_that_do_not_fit_the_system():
    with pytest.raises(pa.AreaError, match="do not fit|not longitude"):
        pa.from_wkt("SRID=25832;POLYGON((1e30 1e30, 2e30 1e30, 2e30 2e30, 1e30 1e30))")

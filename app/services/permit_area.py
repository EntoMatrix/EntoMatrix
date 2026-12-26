"""The area of a permit: read from a file or pasted WKT, and how a specimen's place lies to it.

Stored as WKT in WGS 84 (longitude latitude), whatever the file used. A file that does not say
its coordinate system is refused: guessing one can shift an area by hundreds of metres or put
it into another country.
"""
from __future__ import annotations

import math
import re
import tempfile
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import shapely
from pyproj import CRS, Geod, Transformer
from shapely.geometry import MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry

SUFFIXES = (".gpkg", ".zip", ".geojson", ".json", ".kml")
_WGS84 = CRS.from_epsg(4326)
_EARTH_M = 6371008.8


class AreaError(ValueError):
    """The area cannot be used; the text says why and what to do."""


@dataclass(frozen=True)
class AreaInfo:
    wkt: str
    name: str
    n_polygons: int
    km2: float
    notes: tuple[str, ...] = ()        # e.g. points that were left out
    source: str = ""                   # whose boundary, of when, under which licence

    @property
    def summary(self) -> str:
        n = "1 polygon" if self.n_polygons == 1 else f"{self.n_polygons} polygons"
        km2 = f"{self.km2:,.0f}" if self.km2 >= 10 else f"{self.km2:.2g}"
        return ", ".join([n, f"{km2} km²", *self.notes])


def from_file(data: bytes, filename: str) -> AreaInfo:
    """Read a GeoPackage, zipped Shapefile, GeoJSON or KML."""
    import geopandas
    import pyogrio

    suffix = Path(filename).suffix.lower()
    if suffix == ".shp":
        raise AreaError("A Shapefile consists of several files. Put them into one .zip file.")
    if suffix not in SUFFIXES:
        raise AreaError(f"{filename}: use GeoPackage, Shapefile (.zip), GeoJSON or KML.")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"area{suffix}"
        path.write_bytes(data)
        try:
            layers = [str(n) for n, _ in pyogrio.list_layers(path)]
            frames = {n: geopandas.read_file(path, layer=n) for n in layers}
        except Exception as exc:
            raise AreaError(f"{filename} cannot be read: {exc}") from exc
    frames = {n: f for n, f in frames.items()
              if getattr(f, "geometry", None) is not None
              and any(isinstance(p, Polygon) for g in f.geometry for p in _pieces(g))} \
        if frames else {}
    if not frames:
        raise AreaError(f"{filename} contains no polygon.")
    if len(frames) > 1:
        raise AreaError(f"{filename} contains several layers with polygons "
                        f"({', '.join(frames)}). Export the one you mean into its own file.")
    frame = next(iter(frames.values()))
    if frame.crs is None or "undefined" in frame.crs.name.lower() \
            or "unknown" in frame.crs.name.lower():
        raise AreaError(f"{filename} does not say which coordinate system it uses. "
                        "A Shapefile needs its .prj file; or export it again as GeoPackage.")
    converted = not frame.crs.equals(_WGS84, ignore_axis_order=True)
    try:
        frame = frame.to_crs(_WGS84)
    except Exception as exc:
        raise AreaError(f"{filename}: its coordinate system cannot be converted ({exc}).") from exc
    return _finish(list(frame.geometry), filename, converted=converted)


def from_geometry(geom: BaseGeometry, name: str, source: str = "") -> AreaInfo:
    """An area in WGS 84 that did not come from the user's own file."""
    return replace(_finish([geom], name, converted=False), source=source)


def stored(wkt: str, name: str, source: str | None) -> AreaInfo:
    """A saved area as it was, with its size."""
    return replace(from_wkt(wkt), wkt=wkt, name=name, source=source or "")


def count_inside(wkt: str, points: list[tuple[float, float]]) -> list[bool]:
    """Which (latitude, longitude) lie in the area, by position alone: no uncertainty."""
    if not points:
        return []
    geom = area_for(wkt).geom
    shapely.prepare(geom)
    lats, lons = zip(*points)
    return shapely.intersects_xy(geom, lons, lats).tolist()


def from_wkt(text: str) -> AreaInfo:
    """Pasted WKT: longitude latitude in WGS 84, or any system named by ``SRID=…;`` before it."""
    match = re.match(r"\s*SRID\s*=\s*(\d+)\s*;", text, re.I)
    try:
        geom = shapely.from_wkt(text[match.end():] if match else text)
    except shapely.errors.GEOSException as exc:
        raise AreaError("This is not valid WKT. It starts like: "
                        "POLYGON ((11.2 47.4, 11.4 47.4, 11.3 47.6, 11.2 47.4))") from exc
    if match:
        try:
            to_wgs = Transformer.from_crs(CRS.from_epsg(int(match[1])), _WGS84, always_xy=True)
        except Exception as exc:
            raise AreaError(f"Unknown coordinate system SRID={match[1]}.") from exc
        geom = shapely.transform(geom, lambda c: _xy(to_wgs, c))
    return _finish([geom], "pasted WKT", converted=bool(match))


def _pieces(geom: BaseGeometry | None) -> list[BaseGeometry]:
    """The single polygons, lines and points of a geometry, however deeply collected."""
    if geom is None:
        return []
    return [p for g in geom.geoms for p in _pieces(g)] if hasattr(geom, "geoms") else [geom]


def _check_converted(polygon: Polygon, name: str) -> None:
    """Converting goes corner by corner, so an area across the 180° meridian turns into a band
    around the rest of the world: its longitudes jump from one corner to the next. Refused, never
    repaired: which side was meant cannot be told from the corners."""
    if not np.isfinite(shapely.get_coordinates(polygon)).all():
        raise AreaError(f"{name}: the coordinates do not fit the coordinate system given.")
    for ring in (polygon.exterior, *polygon.interiors):
        lons = [c[0] for c in ring.coords]
        if any(abs(b - a) > 180 and min(abs(a), abs(b)) < 180 - 1e-6     # not the whole world
               for a, b in zip(lons, lons[1:])):
            raise AreaError(f"{name}: the area touches or crosses the 180° meridian, or has a side "
                            "longer than half the world. Export it in WGS 84, cut at the meridian.")


def _finish(geoms: list[BaseGeometry], name: str, *, converted: bool) -> AreaInfo:
    parts, others = [], 0
    for piece in (p for g in geoms for p in _pieces(g)):
        if isinstance(piece, Polygon):
            if converted:
                _check_converted(piece, name)
            parts.append(piece if piece.is_valid else shapely.make_valid(piece))
        else:
            others += 1
    merged = shapely.union_all(parts) if parts else Polygon()
    polygons = [p for p in getattr(merged, "geoms", [merged])
                if isinstance(p, Polygon) and not p.is_empty]
    if not polygons:
        raise AreaError(f"{name} contains no polygon.")
    area = shapely.force_2d(MultiPolygon(polygons) if len(polygons) > 1 else polygons[0])
    west, south, east, north = area.bounds
    if not (math.isfinite(west + south + east + north)
            and west >= -180 and east <= 180 and south >= -90 and north <= 90):
        raise AreaError(f"{name}: these are not longitude and latitude in degrees. "
                        "Put the coordinate system in front, e.g. SRID=25832;POLYGON (…)")
    km2 = abs(Geod(ellps="WGS84").geometry_area_perimeter(shapely.orient_polygons(area))[0]) / 1e6
    notes = (f"{others} other object{'s' * (others > 1)} (points, lines) left out",) if others else ()
    return AreaInfo(shapely.to_wkt(area, rounding_precision=7), name, len(polygons), km2, notes)


@dataclass
class Area:
    """A stored area, ready to be asked. Asking for the same point again costs nothing."""
    wkt: str
    _known: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.geom = shapely.from_wkt(self.wkt)
        # Long straight edges bend in the local projection below; short ones do not.
        self._border = self.geom.segmentize(0.05).boundary

    def border_distance(self, lat: float, lon: float, reach_m: float) -> tuple[bool, float]:
        """(inside, metres to the border). A point outside whose distance is certainly more
        than ``reach_m`` gets infinity: how far exactly does not matter to anybody."""
        key = (lat, lon)
        if key in self._known:
            return self._known[key]
        if self._box_distance(lat, lon) > reach_m:
            return False, math.inf                   # not remembered: depends on reach_m
        local = CRS.from_proj4(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m")
        to_local = Transformer.from_crs(_WGS84, local, always_xy=True)
        border = shapely.transform(self._border, lambda c: _xy(to_local, c))
        self._known[key] = (bool(self.geom.covers(Point(lon, lat))),
                            float(border.distance(Point(0, 0))))
        return self._known[key]

    def _box_distance(self, lat: float, lon: float) -> float:
        """A lower bound of the distance to the area, from its bounding box alone."""
        west, south, east, north = self.geom.bounds
        d_lat = math.radians(max(south - lat, lat - north, 0.0)) * _EARTH_M * 0.99
        d_lon = 0.0 if west <= lon <= east else min(
            abs((lon - edge + 180) % 360 - 180) for edge in (west, east))
        across = _EARTH_M * 0.99 * math.asin(math.sin(math.radians(min(d_lon, 90)))
                                             * math.cos(math.radians(lat)))
        return max(d_lat, across)


@lru_cache(maxsize=64)
def area_for(wkt: str) -> Area:
    return Area(wkt)


def _xy(transformer, coords):
    import numpy as np
    x, y = transformer.transform(coords[:, 0], coords[:, 1])
    return np.column_stack([x, y])


def outline(wkt: str) -> dict:
    """The area as GeoJSON for the map. A very detailed border is thinned out by about 10 m,
    for the drawing only: judging always uses the full one."""
    geom = shapely.from_wkt(wkt)
    if shapely.get_num_coordinates(geom) > 5000:
        geom = shapely.simplify(geom, 0.0001)
    return shapely.geometry.mapping(geom)

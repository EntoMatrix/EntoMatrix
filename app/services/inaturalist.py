"""Reading observations from iNaturalist, to attach them to a collecting event or to enter one (#193).

Only on the user's click and only by observation number: `GET /v1/observations/<ids>`
(api.inaturalist.org/v1/docs, no login). The policy asks for at most 60 requests a minute; one
request takes up to 200 observations, so a pasted list is one.

The answer is only proposed. At an event: a name, and how far the observation is from it in metres
and days. In Digitize: also the date, the place and the observer of the new event.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import urlsplit
from datetime import date

import httpx
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models import CollectingEvent, ExternalIdentifier, Taxon
from app.services import taxa as taxa_svc
from app.services.dates import day_span
from app.services.events import _haversine_m
from app.services.geocoding import USER_AGENT

_API = "https://api.inaturalist.org/v1/observations/"
_TIMEOUT_S = 15.0
MAX_AT_ONCE = 200
# inaturalist.org and its national sites (inaturalist.ca, .lu, .mma.gob.cl …), naturalista.mx.
_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)*(?:inaturalist|naturalista)(?:\.[a-z]+)+/observations/(\d+)"
                   r"(?:[/?#]\S*)?$", re.I)
_CODES = {"Plantae": "ICN", "Fungi": "ICN", "Animalia": "ICZN"} | dict.fromkeys(
    ("Insecta", "Arachnida", "Mollusca", "Aves", "Mammalia", "Reptilia", "Amphibia", "Actinopterygii"), "ICZN")


class LookupFailed(Exception):
    """No usable answer; the message says why, for the user."""


# iNaturalist's licence codes as `vocab.LICENSE_OPTIONS` spells them. No code: all rights reserved.
_LICENCES = {"cc0": "CC0", "cc-by": "CC BY", "cc-by-sa": "CC BY-SA", "cc-by-nc": "CC BY-NC",
             "cc-by-nc-sa": "CC BY-NC-SA", "cc-by-nd": "CC BY-ND", "cc-by-nc-nd": "CC BY-NC-ND",
             "pd": "Public domain"}
_FILE_HOSTS = re.compile(r"(?:[\w-]+\.)*inaturalist\.org|inaturalist-open-data\.s3\.amazonaws\.com", re.I)
MAX_FILE = 60_000_000


@dataclass(frozen=True)
class File:
    """A photo or a sound of an observation."""
    kind: str                       # "Image" | "Sound", as in media.category
    url: str                        # the largest there is
    preview: str                    # a small picture, "" for a sound
    photographer: str
    licence: str
    page: str                       # where it is shown
    name: str                       # with the right ending

    @property
    def open(self) -> bool:
        """May be copied under its licence; otherwise only by its owner or with permission."""
        return self.licence in _LICENCES.values()


@dataclass(frozen=True)
class Observation:
    id: int
    name: str                       # "" = not identified there
    code: str | None                # nomenclatural code, None where iNaturalist's group does not tell
    day: str = ""                   # observed on, local date there
    time: str = ""                  # HH:MM, local
    lat: float | None = None
    lon: float | None = None
    accuracy_m: float | None = None
    obscured: bool = False          # the place is blurred by up to about 25 km
    observer: str = ""
    rank: str = ""                  # iNaturalist's; the names of the ranks we have are the same
    files: tuple[File, ...] = field(default=(), compare=False)

    @property
    def rank_note(self) -> str:
        """" (complex)" behind a name that would be taken for a species; "" for a species."""
        return f" ({self.rank})" if self.rank not in ("", "species") else ""

    @property
    def url(self) -> str:
        return f"https://www.inaturalist.org/observations/{self.id}"


def read_links(text: str) -> tuple[list[int], list[str]]:
    """(observation numbers in order without repeats, the pieces that are no such link)."""
    ids, wrong = [], []
    for piece in re.split(r"[\s,;]+", text.strip()):
        if not piece:
            continue
        found = _LINK.fullmatch(piece)
        ids.append(int(found.group(1))) if found else wrong.append(piece)
    return list(dict.fromkeys(ids)), wrong


async def fetch(ids: list[int]) -> tuple[list[Observation], list[int]]:
    """(the observations in the order asked, the numbers iNaturalist does not know)."""
    if len(ids) > MAX_AT_ONCE:
        raise LookupFailed(f"At most {MAX_AT_ONCE} links at once.")
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S, headers=USER_AGENT) as client:
            answer = await client.get(_API + ",".join(map(str, ids)), params={"per_page": MAX_AT_ONCE})
        if answer.status_code == 429:
            raise LookupFailed("iNaturalist asks to wait: too many requests. Try again in a minute.")
        answer.raise_for_status()
        found = {o.id: o for o in map(parse, answer.json()["results"])}
    except httpx.TimeoutException:
        raise LookupFailed("iNaturalist did not answer in time. Try again.") from None
    except httpx.HTTPStatusError as exc:
        raise LookupFailed(f"iNaturalist answered with an error ({exc.response.status_code}). "
                           "Try again later.") from None
    except httpx.HTTPError:
        raise LookupFailed("iNaturalist cannot be reached. Is there an internet connection?") from None
    except (KeyError, TypeError, ValueError) as exc:
        raise LookupFailed(f"iNaturalist's answer could not be read ({exc}).") from None
    return [found[i] for i in ids if i in found], [i for i in ids if i not in found]


def _observer(user: dict) -> str:
    """The name the user gives on iNaturalist, else the user name (#199)."""
    return " ".join((user.get("name") or "").split()) or user.get("login") or ""


def parse(raw: dict) -> Observation:
    taxon, observer = raw.get("taxon") or {}, _observer(raw.get("user") or {})
    lat = lon = None
    if raw.get("location"):
        lat, lon = (float(x) for x in raw["location"].split(","))
    clock = re.search(r"T(\d\d:\d\d)", raw.get("time_observed_at") or "")
    return Observation(
        id=int(raw["id"]), name=taxon.get("name") or "", code=_CODES.get(taxon.get("iconic_taxon_name")),
        day=raw.get("observed_on") or "", time=clock.group(1) if clock else "", lat=lat, lon=lon,
        accuracy_m=raw.get("public_positional_accuracy") or raw.get("positional_accuracy"),
        obscured=bool(raw.get("obscured")), observer=observer,
        rank=taxon.get("rank") or "", files=_files(raw, observer))


def _files(raw: dict, observer: str) -> tuple[File, ...]:
    out = []
    for kind, one in [("Image", p) for p in raw.get("photos") or ()] + [("Sound", x) for x in raw.get("sounds") or ()]:
        url = one.get("url" if kind == "Image" else "file_url") or ""
        parts = urlsplit(url)
        if one.get("hidden") or parts.scheme != "https" or not _FILE_HOSTS.fullmatch(parts.hostname or ""):
            continue
        # "(c) Ann Example, some rights reserved (CC BY)"; in other languages the observer stands for it.
        by = re.match(r"(?:\(.\)\s*)?(.+?), (?:some|no|all) rights", one.get("attribution") or "")
        code = one.get("license_code")
        ending = PurePosixPath(parts.path).suffix.lower()
        out.append(File(
            kind, url.replace("/square.", "/original.") if kind == "Image" else url,
            url.replace("/square.", "/small.") if kind == "Image" else "", by.group(1) if by else observer,
            _LICENCES.get(code.lower(), code) if code else "All rights reserved",
            f"https://www.inaturalist.org/photos/{one['id']}" if kind == "Image"
            else f"https://www.inaturalist.org/observations/{raw['id']}",
            f"iNaturalist {one['id']}{ending or ('.jpg' if kind == 'Image' else '')}"))
    return tuple(out)


async def download(file: File) -> bytes:
    """The photo or sound itself."""
    wanted = "image/" if file.kind == "Image" else ("audio/", "video/", "application/ogg", "application/octet-stream",
                                                    "binary/octet-stream")
    try:
        async with httpx.AsyncClient(timeout=60, headers=USER_AGENT) as client:
            async with client.stream("GET", file.url) as answer:
                answer.raise_for_status()
                if not answer.headers.get("content-type", "").lower().startswith(wanted):
                    raise LookupFailed("iNaturalist did not send the file")
                data = bytearray()
                async for piece in answer.aiter_bytes():
                    data += piece
                    if len(data) > MAX_FILE:
                        raise LookupFailed(f"The file is larger than {MAX_FILE // 10**6} MB")
    except httpx.HTTPStatusError as exc:
        raise LookupFailed(f"iNaturalist answered with an error ({exc.response.status_code})") from None
    except httpx.HTTPError:
        raise LookupFailed("iNaturalist did not send the file") from None
    if not data:
        raise LookupFailed("iNaturalist sent an empty file")
    return bytes(data)


def local_taxon(session: Session, observation: Observation) -> Taxon | None:
    """The accepted name of the database that iNaturalist's name means beyond doubt; None if there
    is none, or several, or if its code is unknown (fungi-like groups, algae): the same name
    may belong to an animal and a plant. The rank must agree: the complex "Bombus lucorum" and the
    subgenus "Bombus" are spelled like the species and the genus."""
    if not observation.name or not observation.code:
        return None
    found = session.query(Taxon).filter(Taxon.accepted_name_usage_id.is_(None),
                                        Taxon.scientific_name == observation.name).all() \
        or taxa_svc.find_species_ignoring_subgenus(session, observation.name)
    found = [t for t in found if t.nomenclatural_code == observation.code and t.taxon_rank == observation.rank]
    return found[0] if len(found) == 1 else None


def recorded_as(session: Session, observation_id: int) -> str | None:
    """What this observation is linked to already ("a specimen", "an observation", …), or None."""
    links = session.query(ExternalIdentifier).filter(or_(
        ExternalIdentifier.value.like(f"%/observations/{observation_id}"),
        ExternalIdentifier.value.like(f"%/observations/{observation_id}_%")))
    for link in links:
        if read_links(link.value)[0] == [observation_id]:
            return "a collection object" if link.collection_object_id else \
                "a field occurrence" if link.field_occurrence_id else "an association"
    return None


@dataclass(frozen=True)
class Offset:
    """How far an observation is from its event, for the user to judge."""
    place: str
    time: str
    far: bool = False       # further than the uncertainties of both allow
    other_day: bool = False


def offset(observation: Observation, event: CollectingEvent) -> Offset:
    lat, lon = event.decimal_latitude, event.decimal_longitude
    far = False
    if observation.lat is None:
        place = "no place on iNaturalist"
    elif lat is None or lon is None:
        place = "the event has no coordinates"
    else:
        metres = _haversine_m(lat, lon, observation.lat, observation.lon)
        place = (f"{metres:.0f} m away" if metres < 1000 else f"{metres / 1000:.1f} km away") \
            + (f" (±{observation.accuracy_m:.0f} m)" if observation.accuracy_m and not observation.obscured else "")
        far = metres > (event.coordinate_uncertainty_in_meters or 0) + (observation.accuracy_m or 0)
    if observation.obscured:
        place += ", place obscured on iNaturalist"
    span = day_span(event.event_date)
    other_day = False
    if not observation.day:
        when = "no date on iNaturalist"
    elif span is None:
        when = f"{observation.day}, the event has no date"
    else:
        seen, first, last = (date.fromisoformat(x) for x in (observation.day, *span))
        days = (seen - first).days if seen < first else max(0, (seen - last).days)
        other_day = days != 0
        when = f"{abs(days)} day{'s' * (abs(days) != 1)} {'earlier' if days < 0 else 'later'}" if days \
            else "same day" if first == last else "within the event's dates"
        if observation.time:
            when += f", {observation.time}"
    return Offset(place, when, far, other_day)

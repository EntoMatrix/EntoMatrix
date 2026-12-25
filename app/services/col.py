"""Plant and fungus names from the Catalogue of Life (#183), online, through ChecklistBank.

The alternative to the offline WCVP index (``AppConfig.plant_source``), and the source
TaxonWorks itself creates names from: dataset ``3LR``, the latest release
(lib/vendor/colrapi.rb and lib/autoselect/taxon_name/col_creator.rb @ 897f385). Name and
authorship are taken over as they are; ranks we do not have are refused, not skipped.

Requests go out only while somebody searches or picks a name. The API was checked on
2026-12-25: https://api.checklistbank.org. See docs/plant_names.md.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import wraps

import httpx

from app.services.wcvp import INFRA_CONNECTORS, SUPPORTED_RANKS, species_name_of

DATASET_URL = "https://api.checklistbank.org/dataset/3LR"
SOURCE = "Catalogue of Life"
CODE = "ICN"
_TIMEOUT = httpx.Timeout(8.0)

# Our model knows an accepted name and a synonym of ONE accepted name.
_REFUSED = {
    "ambiguous synonym": "a synonym of more than one name",
    "misapplied": "the name is a misapplication of another name",
    "provisionally accepted": "accepted only provisionally",
}


class ColError(RuntimeError):
    """No answer, or a name this database cannot hold. The text says which."""


@dataclass(frozen=True)
class ColName:
    """One suggestion."""
    id: str
    name: str
    authorship: str | None
    rank: str
    status: str
    family: str | None = None
    accepted: str | None = None         # name of the accepted name, for a synonym

    @property
    def rank_unsupported(self) -> bool:
        return self.rank not in SUPPORTED_RANKS

    @property
    def refusal(self) -> str:
        if self.rank_unsupported:
            return f"this database does not model the rank “{self.rank}”"
        if "×" in self.name.split() or _hybrid_rank(self.name):     # stored without the mark
            return "the hybrid mark × cannot be recorded in this database yet"
        if self.status in ("accepted", "synonym"):
            return ""
        return "in the Catalogue of Life " + _REFUSED.get(self.status, f"“{self.status}”")

    @property
    def is_refused(self) -> bool:
        return bool(self.refusal)

    @property
    def label(self) -> str:
        return " ".join(filter(None, (self.name, self.authorship)))


def _hybrid_rank(name: str) -> bool:
    """"nothosubsp.", "nothovar." … A plain epithet can begin like that too ("nothofagi")."""
    return any(w.startswith("notho") and w.endswith(".") for w in name.split())


def _client() -> httpx.AsyncClient:
    """Tests put an httpx.MockTransport here."""
    return httpx.AsyncClient(timeout=_TIMEOUT)


async def _get(client: httpx.AsyncClient, path: str, **params):
    try:
        response = await client.get(DATASET_URL + path, params=params)
        response.raise_for_status()
        return response.json()
    except httpx.TimeoutException as exc:
        raise ColError(f"The {SOURCE} did not answer in time.") from exc
    except httpx.HTTPStatusError as exc:
        raise ColError(f"The {SOURCE} answered with error {exc.response.status_code}.") from exc
    except httpx.HTTPError as exc:
        raise ColError(f"The {SOURCE} cannot be reached. Are you online?") from exc
    except ValueError as exc:
        raise ColError(f"The {SOURCE} sent an answer that cannot be read.") from exc


def split_name(label: str, rank: str) -> tuple[str, str | None]:
    """("Quercus × rosacea", "Bechst.") of a suggestion, which comes in one piece. For
    display only; an import takes both from the full record."""
    words = label.split()
    n = 0 if rank == "genus" else 1
    if n < len(words) and words[n] in ("×", "x", "+"):
        n += 1
    if rank not in ("genus", "species"):
        # "Quercus robur subsp. robur": up to the epithet behind the last rank marker
        marks = [i for i, w in enumerate(words[:-1]) if w.removeprefix("notho") in INFRA_CONNECTORS]
        n = marks[-1] + 1 if marks else n
    return " ".join(words[:n + 1]), " ".join(words[n + 1:]) or None


def _readable(fetch):
    """An answer without a field that must be there is an unreadable one, not a crash that
    leaves the search field waiting."""
    @wraps(fetch)
    async def wrapped(*args, **kwargs):
        try:
            return await fetch(*args, **kwargs)
        except (KeyError, TypeError, AttributeError, IndexError) as exc:
            raise ColError(f"The {SOURCE} sent an answer that cannot be read.") from exc
    return wrapped


@_readable
async def search(term: str, limit: int = 8) -> list[ColName]:
    """Names under the botanical code (plants, fungi, algae) that fit what is typed."""
    async with _client() as client:
        rows = await _get(client, "/nameusage/suggest", q=term, limit=limit, nomCode="botanical")
    out = []
    for r in rows or []:
        if r.get("nomCode") != "botanical":
            continue
        rank = (r.get("rank") or "").lower()
        name, authorship = split_name(r["match"], rank)
        out.append(ColName(
            id=r["usageId"], name=name, authorship=authorship, rank=rank,
            status=(r.get("status") or "").lower(), family=r.get("context"),
            accepted=r.get("acceptedName")))
    return out


@_readable
async def fields_for(name_id: str) -> dict:
    """What ``taxa.get_or_create_from_wcvp_data`` takes, for a picked name: its own genus and
    species, the family, and the accepted name if it is a synonym. ColError when the database
    cannot hold it."""
    async with _client() as client:
        usage = await _get(client, f"/nameusage/{name_id}")
        accepted = usage.get("accepted")
        if usage["status"] == "synonym" and not accepted:
            raise ColError(f"{usage['label']}: a synonym without an accepted name in the {SOURCE}.")
        above = await _get(client, f"/taxon/{(accepted or usage)['id']}/classification")
        family = next((a["name"] for a in above if a.get("rank") == "family"), None)
        authors = {a["name"]: a.get("authorship") for a in above if a.get("rank") == "genus"}
        genus, own_family = usage["name"].get("genus"), family
        if usage["name"]["rank"].lower() == "genus":
            genus = usage["name"]["scientificName"]
        if accepted and genus and genus not in authors:     # a synonym in another genus, which
            authors[genus], own_family = await _genus_record(client, genus)  # may be elsewhere
    fields = _fields(usage, own_family, authors)
    if accepted:
        fields |= {"is_synonym": True, "accepted": _fields(accepted, family, authors)}
    return fields


async def _genus_record(client: httpx.AsyncClient, genus: str) -> tuple[str | None, str | None]:
    """(authorship, family) of a genus. Both None when several genera of that name exist:
    left empty rather than guessed."""
    found = await _get(client, "/nameusage/search", q=genus, type="EXACT", rank="genus",
                       content="SCIENTIFIC_NAME", nomCode="botanical", limit=5)
    rows = [r for r in found.get("result") or [] if r["usage"]["name"]["scientificName"] == genus]
    if len(rows) != 1:
        return None, None
    return (rows[0]["usage"]["name"].get("authorship"),
            next((a["name"] for a in rows[0].get("classification") or [] if a.get("rank") == "family"), None))


def _fields(usage: dict, family: str | None, genus_authors: dict) -> dict:
    name = usage["name"]
    rank = name["rank"].lower()
    as_shown = ColName(usage["id"], name["scientificName"], name.get("authorship"), rank,
                       usage["status"].lower())
    if as_shown.refusal:
        raise ColError(f"{as_shown.label}: {as_shown.refusal}.")
    if name.get("code") != "botanical":
        raise ColError(f"{as_shown.label}: not a name under the botanical code.")
    genus = None if rank == "genus" else name.get("genus")
    if rank != "genus" and not genus:
        raise ColError(f"{as_shown.label}: the {SOURCE} does not say its genus.")
    species = species_name_of(as_shown.name) if rank not in ("genus", "species") else None
    if name.get("notho") or (rank not in ("genus", "species") and not species):
        raise ColError(f"{as_shown.label}: this name cannot be recorded in this database.")
    return {
        "scientific_name": as_shown.name,
        "taxon_rank": rank,
        "scientific_name_authorship": as_shown.authorship,
        "nomenclatural_code": CODE,
        "ipni_id": None,
        "family": family,
        "genus": genus,
        "genus_authorship": genus_authors.get(genus),
        "genus_ipni_id": None,
        "species_name": species,
        "is_synonym": False,
        "accepted": None,
    }

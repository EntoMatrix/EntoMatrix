"""How a picture or file is called when it leaves the app (#200, docs/export.md "File names"): the user puts
the name together from pieces, like the columns of a table. No database and no disk here."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from app.services.record_values import reserved_name

# What the files belong to. In this order one that belongs to several is named.
SOURCES = {"collection_object": "Collection objects", "association": "Associated organisms",
           "collecting_event": "Collecting events", "field_occurrence": "Field occurrences"}
FIELDS = ("catalogNumber", "scientificName", "eventDate", "locality", "collectionName", "relationship",
          "associatedOrganism")
SPACES = {"_": "_", "-": "-", ".": ".", " ": "space"}
WITHOUT_NUMBER = {"leave_out": "Leave out", "taxon": "Use the taxon name"}
_FORBIDDEN = r'\\/:*?"<>|\x00-\x1f'
_LONGEST = 220                  # bytes; Linux allows a name 255, and a Georgian letter takes three


@dataclass(frozen=True)
class Piece:
    """One part of the name. ``field``: a value of the record (``value`` of FIELDS). ``text``: always. ``between``: text only
    between two pieces that are there and no text themselves. ``only``: text for files of one kind (``of`` of SOURCES).
    ``others``: "and 2 more", for a file of several records. ``increment``: 1, 2 … where names would be the same."""
    kind: str
    value: str = ""
    of: str = ""

    def __post_init__(self):
        if self.kind not in ("field", "text", "between", "only", "others", "increment") \
                or (self.kind == "field" and self.value not in FIELDS) or (self.kind == "only") != (self.of in SOURCES):
            raise ValueError(f"No such piece of a file name: {self}")


@dataclass(frozen=True)
class Names:
    pieces: tuple[Piece, ...]
    spaces: str = "_"                   # in place of the spaces in a value
    without_number: str = "taxon"

    def __post_init__(self):
        if self.spaces not in SPACES or self.without_number not in WITHOUT_NUMBER:
            raise ValueError(f"No such way to name files: {self}")

    def uses(self, field: str) -> bool:
        return any(p.kind == "field" and p.value == field for p in self.pieces)


def _ready(*fields: str) -> Names:
    gap = Piece("between", "_")
    parts = [*(Piece("field", f) for f in (*fields, "relationship", "associatedOrganism")),
             Piece("only", "event", "collecting_event"), Piece("others"), Piece("increment")]
    return Names(tuple(p for part in parts for p in (gap, part))[1:])


READY_MADE = {"Catalog number": _ready("catalogNumber"), "Taxon name": _ready("scientificName"),
              "Taxon name and catalog number": _ready("scientificName", "catalogNumber")}
USUAL = READY_MADE["Catalog number"]


def dumps(names: Names) -> str:
    if reason := problem(names):
        raise ValueError(reason)
    return json.dumps(asdict(names))


def loads(text: str) -> Names:
    saved = json.loads(text)
    return Names(**saved | {"pieces": tuple(Piece(**p) for p in saved["pieces"])})


def problem(names: Names) -> str | None:
    """Why files cannot be named so."""
    if not any(p.kind == "field" for p in names.pieces):
        return "Add at least one field to the file name."
    for p in names.pieces:
        if bad := re.search(f"[{_FORBIDDEN}]", p.value):
            return f"“{bad[0]}” cannot stand in a file name."
        if p.kind == "only" and not p.value.strip():
            return "A text is missing in the file name."
    return None


# ── one name ─────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Facts:
    """What a name can say of one file and record."""
    of: str
    number: str = ""
    taxon: str = ""             # as words: "cf. Polydrusus formosus"
    date: str = ""
    locality: str = ""
    collection: str = ""
    relationship: str = ""
    organism: str = ""
    others: int = 0             # records it belongs to, besides
    record: str = ""            # "#12", where there is nothing else to call it


def clean(text: str, spaces: str | None = None) -> str:
    """``text`` as a part of a file name for every system. ``spaces``: put in place of the spaces."""
    text = re.sub(f"[{_FORBIDDEN}]+", "-", text)
    if spaces is not None:
        text = spaces.join(re.sub(r"[().\[\]]", " ", text).split())
    return " ".join(text.split()).strip(". ")


def _shares(sizes: list[int], room: int) -> list[int]:
    """How long each text may be so that all fit into ``room``: short ones stay whole, long ones share what is left."""
    out = [0] * len(sizes)
    for left, i in zip(range(len(sizes), 0, -1), sorted(range(len(sizes)), key=sizes.__getitem__)):
        out[i] = min(sizes[i], max(8, room // left))
        room -= out[i]
    return out


# REVIEW 0.2.1: Catalog numbers and dates are never cut; other parts give way. Can a long name lead to a cut
# number, or to two files with one name?
def _cut(text: str, size: int) -> str:
    return text.encode()[:size].decode(errors="ignore").strip(". ")


def _own_words(f: Facts, names: Names) -> list[str]:
    """What it is called where the name has nothing to say: only what does not stand there anyway."""
    at = {"scientificName": f.taxon, "eventDate": f.date, "locality": f.locality}
    order = {"collecting_event": ("eventDate", "locality"), "field_occurrence": ("scientificName", "eventDate")}
    return [at[name] for name in order.get(f.of, ("scientificName",)) if at[name] and not names.uses(name)]


def values(f: Facts, names: Names) -> list[str] | None:
    """The text of each piece, the increment empty; None: left out for want of a catalog number."""
    own = {"catalogNumber": f.number, "scientificName": f.taxon, "eventDate": f.date, "locality": f.locality,
           "collectionName": f.collection, "relationship": f.relationship, "associatedOrganism": f.organism}
    if names.uses("catalogNumber") and not f.number.strip():
        if f.of in ("collection_object", "association"):
            if names.without_number == "leave_out":
                return None
        own["catalogNumber"] = " ".join(_own_words(f, names))
    out = []
    for p in names.pieces:
        if p.kind == "field":
            # A number keeps its spaces and points: it is looked for as it is.
            as_it_is = p.value == "catalogNumber" and f.number.strip()
            out.append(clean(own[p.value], None if as_it_is else names.spaces))
        elif p.kind == "only":
            out.append(p.value if p.of == f.of else "")
        elif p.kind == "others":
            out.append(names.spaces.join(("and", str(f.others), "more")) if f.others else "")
        else:
            out.append("" if p.kind == "increment" else p.value)
    if not any(text for p, text in zip(names.pieces, out) if p.kind == "field"):
        first = next(i for i, p in enumerate(names.pieces) if p.kind == "field")
        rest = replace(names, pieces=())
        out[first] = clean(" ".join(_own_words(f, rest)) or f.number or f.record or "unidentified", names.spaces)
    # A number or a date is never cut, it would be another one; nor is what the user typed. If it is too long then, that is said.
    long = [i for i, p in enumerate(names.pieces) if p.kind == "field"
            and not (p.value == "catalogNumber" and f.number.strip() or p.value == "eventDate" and f.date)]
    room = _LONGEST - sum(len(text.encode()) for i, text in enumerate(out) if i not in long)
    for i, size in zip(long, _shares([len(out[i].encode()) for i in long], room)):
        out[i] = _cut(out[i], size)
    return out


def join(pieces: tuple[Piece, ...], texts: list[str], number: str = "") -> str:
    """The name without its ending."""
    texts = [number if p.kind == "increment" else t for p, t in zip(pieces, texts)]
    out, gap, before = "", None, None           # before: the kind of the last piece that is there
    for p, text in zip(pieces, texts):
        if p.kind == "between":
            gap = text if gap is None else gap
        elif text:
            if gap is not None and before not in (None, "text") and p.kind != "text":
                out += gap
            out, before, gap = out + text, p.kind, None
    out = out.strip().lstrip(".") or "file"
    return f"_{out}" if reserved_name(out) else out


# ── many names ───────────────────────────────────────────────────────────────

# REVIEW 0.2.1: Names must be unique on Windows and macOS too (capitals, composed and decomposed umlauts,
# reserved names, trailing dots) and must never overwrite a file that is already there.
def all_names(files: list[tuple[Facts, str]], names: Names, taken: set[str] = frozenset()) -> list[str | None]:
    """The file names for (facts, ending) in the given order; None: left out. One file of a name has just that,
    several are numbered 1, 2 … (01, 02 … from ten on, to sort well), whatever their ending is. No name
    stands twice, also where the system does not tell capitals apart. Without a piece for it the number comes at the end."""
    pieces, extra = names.pieces, 0
    if not any(p.kind == "increment" for p in pieces):
        pieces, extra = (*pieces, Piece("between", names.spaces), Piece("increment")), 2
    texts = [None if (v := values(f, names)) is None else v + [names.spaces, ""][:extra] for f, _ in files]
    keys = [None if t is None else join(pieces, t).casefold() for t in texts]
    count = Counter(keys)
    used, out = {t.casefold() for t in taken}, [None] * len(files)
    for i, t in enumerate(texts):               # these first: their name cannot give way
        if t is not None and count[keys[i]] == 1 and (name := f"{join(pieces, t)}{files[i][1]}").casefold() not in used:
            out[i] = name
            used.add(name.casefold())
    at: dict[str, int] = defaultdict(int)
    for i, t in enumerate(texts):
        while t is not None and out[i] is None:
            at[keys[i]] += 1
            name = f"{join(pieces, t, str(at[keys[i]]).zfill(len(str(count[keys[i]]))))}{files[i][1]}"
            if name.casefold() not in used:
                out[i] = name
                used.add(name.casefold())
    for name in out:
        refuse_too_long(name or "")
    return out


def refuse_too_long(name: str) -> str:
    if len(name.encode()) > _LONGEST + 20:
        raise ValueError(f"This file name would be too long: {name[:60]} …")
    return name


def file_name(name: str) -> str:
    """A name a file came with, allowed on every system."""
    out = clean(Path(name).stem)[:120].rstrip(". ") or "document"
    ending = clean(Path(name).suffix)
    return f"{'_' if reserved_name(out) else ''}{out}{'.' if ending else ''}{ending}"

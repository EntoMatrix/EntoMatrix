"""The check panel's part about permits & projects (#180): "Covered by …", what is to check,
and limits these specimens fill. Computed only when something they depend on has changed."""
from __future__ import annotations

from sqlalchemy import func

from app.models import Permit
from app.services.permits import PROJECT, Checker, Facts, people_ids
from app.ui.permit_field import KINDS

GROUP = "Permits & Projects"


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None                     # still being typed; the form reports a malformed one


class PermitFindings:
    def __init__(self, session_factory):
        self._factory = session_factory
        self._checker: Checker | None = None
        self._key = self._permits = None
        self._findings: list[dict] = []

    def forget(self) -> None:
        """Something was saved: read the database again at the next question."""
        self._checker = self._key = None

    def findings(self, rows: list[dict], chosen: list[int]) -> list[dict]:
        """``rows``: per specimen lat, lon, uncertainty_m, event_date, people (text), count,
        taxon_id, qualifier, as the form holds them."""
        with self._factory() as s:
            # Permits may also change in another window.
            permits = s.query(func.count(Permit.id), func.max(Permit.updated_at)).one()._tuple()
            if permits != self._permits:
                self.forget()
                self._permits = permits
            if not permits[0]:
                return []
            key = repr((rows, chosen))
            if key != self._key:
                facts = [self._facts(s, r) for r in rows]
                if self._checker is None or not all(self._checker.knows(f.taxon_id) for f in facts):
                    self._checker = Checker(s)
                self._findings = _rows(self._checker.check(facts, chosen), len(facts))
                self._key = key
        return self._findings

    @staticmethod
    def _facts(session, r: dict) -> Facts:
        taxon_id = r.get("taxon_id")
        return Facts(
            count=int(_number(r.get("count")) or 1),
            taxon_id=taxon_id if taxon_id and taxon_id > 0 else None,        # -1: importing
            qualifier=r.get("qualifier") or None,
            lat=_number(r["lat"]), lon=_number(r["lon"]), uncertainty_m=_number(r["uncertainty_m"]),
            event_date=(r["event_date"] or "").strip() or None, people=people_ids(session, r["people"]))


def _rows(matches, n_rows: int) -> list[dict]:
    out = []

    def add(m, key: str, text: str, **more) -> None:
        out.append({"group": KINDS[m.kind][1] if m.kind else GROUP,
                    "key": f"permit-{key}-{m.title}-{text}", "text": text, **more})

    for m in matches:
        # Chosen by hand and something speaks against it: only that is said, not "covered".
        if m.covered and not (m.chosen and m.reasons):
            some = f" ({m.covered} of {n_rows} rows)" if m.covered < n_rows else ""
            says = "Part of" if m.kind == PROJECT else "Covered by"
            add(m, "in", f"{says}: {m.title}{some}", good=True)
        for text in m.room:
            add(m, "room", f"{m.title}: {text}", good=True, icon="speed")
        for text in m.full:
            add(m, "full", f"{m.title}: limit reached, {text}")
        for text in m.reasons:
            add(m, "check", f"{m.title}: {text}" if m.chosen else f"{m.title}, to check: {text}")
    # Matches come permits first, so each group stays together.
    return out

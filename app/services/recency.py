"""When was a vocabulary entry last used? — the order of an empty dropdown.

"Used" is read from the records themselves, never stored: the latest ``updated_at`` among
the rows whose FK column points at the entry (the same clock the event picker sorts by,
#145). ``refs`` names those columns, so one table can be ordered per field: a person's
last use as recordedBy says nothing about their last use as identifiedBy.
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session


def last_used(session: Session, refs) -> dict[int, tuple[str, int]]:
    """{entry id: (updated_at, row id)} of its latest use in ``refs`` = [(table, column)].

    The row id settles equal timestamps (rows written by one bulk update)."""
    out: dict[int, tuple[str, int]] = {}
    for table, col in refs:
        for entry_id, at, row_id in session.execute(text(
            f'SELECT "{col}", updated_at, MAX(id) FROM "{table}" AS t '
            f'WHERE "{col}" IS NOT NULL AND updated_at = '
            f'(SELECT MAX(updated_at) FROM "{table}" WHERE "{col}" = t."{col}") '
            f'GROUP BY "{col}"'
        )):
            out[entry_id] = max(out.get(entry_id, ("", 0)), (at, row_id))
    return out


def by_recency(rows, used: dict[int, tuple[str, int]]) -> list:
    """``rows`` (alphabetical, each with an ``id``) with the most recently used first;
    entries never used follow in the order they came."""
    recent = sorted((r for r in rows if r.id in used), key=lambda r: used[r.id], reverse=True)
    return recent + [r for r in rows if r.id not in used]

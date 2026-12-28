"""Finding a name whatever its capitals. SQLite's lower() knows only a to z: it leaves "Österreich" as it is, so
compared with Python's lower() that row was never found again, and the next save with it failed."""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Query


# REVIEW 0.2.1: Names with umlauts must be found whatever their capitals, never merged with a different name.
# Is there still a comparison elsewhere that uses SQLite's lower() or LIKE against Python's lower()?
def by_name(query: Query, column, name: str) -> Query:
    """``query``, only the rows with this name in ``column``; the one written exactly so first."""
    name = name.strip()
    if name.isascii():
        found = query.filter(func.lower(column) == name.lower())
    else:
        written = [n for (n,) in query.session.query(column).distinct() if n and n.lower() == name.lower()]
        found = query.filter(column.in_(written))
    return found.order_by(column != name)

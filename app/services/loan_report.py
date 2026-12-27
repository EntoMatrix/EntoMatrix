"""The list of a loan's specimens as an Excel file, to go with the parcel (#186).

Built from the same rows as the report of a permit; confidential specimens are left out unless
asked for, and the file says so.
"""
from __future__ import annotations

from datetime import datetime
from io import BytesIO

from sqlalchemy.orm import Session

from app.models import CollectionObject, Loan, Taxon
from app.services import loans
from app.services import permit_report as report
from app.services.taxa import confidential_taxa


def _load(session: Session, loan_id: int) -> tuple[Loan, list[tuple[CollectionObject, str | None]]]:
    loan = session.get(Loan, loan_id)
    if loan is None:
        raise ValueError("This loan no longer exists.")
    return loan, [(session.get(CollectionObject, i), back)
                  for i, _, back in loans.specimens(session, loan_id)]


def confidential_count(session: Session, loan_id: int) -> int:
    """How many specimens of the loan (rows) are confidential."""
    taxa_hidden = confidential_taxa(session)
    return sum(report.is_confidential(co, taxa_hidden) for co, _ in _load(session, loan_id)[1])


def confidential_hosts(session: Session, loan_id: int) -> int:
    """How many confidential taxa the list would name as hosts."""
    return len(report.confidential_hosts(session, [co for co, _ in _load(session, loan_id)[1]],
                                         confidential_taxa(session)))


def build(session: Session, loan_id: int, *, include_confidential: bool = False) -> bytes:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError as exc:
        raise RuntimeError(report.INSTALL_HINT) from exc
    loan, rows = _load(session, loan_id)
    taxa_hidden = confidential_taxa(session)
    hidden = [co for co, _ in rows if report.is_confidential(co, taxa_hidden)]
    shown = rows if include_confidential else [r for r in rows if r[0] not in hidden]
    index = {t.id: t for t in session.query(Taxon)}
    v = loans.view(session, loan_id)
    n = lambda cos: (f"{sum(co.individual_count for co in cos)} in {len(cos)} "    # noqa: E731
                     f"row{'s' * (len(cos) != 1)}")

    wb = Workbook()
    sheet = wb.active
    sheet.title = "Loan"
    out = loan.direction == loans.OUT
    for label, value in (
            ("loan", "outgoing" if out else "incoming"), ("to" if out else "from", v.name),
            ("contact person", v.person if v.person != v.name else None),
            ("loan no.", loan.reference_number), ("purpose", loan.purpose),
            ("sent" if out else "received", loan.date_start), ("due back", loan.date_due),
            ("remarks", loan.remarks), ("collection objects", n([co for co, _ in shown])),
            ("confidential", "no confidential collection objects" if not hidden else
             f"INCLUDED in this file: {n(hidden)}" if include_confidential else
             f"left out: {n(hidden)}"),
            ("list made", f"{datetime.now():%Y-%m-%d %H:%M}")):
        if value is not None:
            report.append_row(sheet, [label, value])
            sheet.cell(sheet.max_row, 1).font = Font(bold=True)
    sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 20, 80
    unnamed = frozenset() if include_confidential else frozenset(taxa_hidden)
    table = []
    for co, back in shown:
        row = report.record_row(session, co, index, unnamed)
        table.append([*(row.get(c) for c in report.COLUMNS), back])
    report._table(wb.create_sheet("Collection objects"),
                  [*map(report._heading, report.COLUMNS), "returned"], table)
    data = BytesIO()
    wb.save(data)
    return data.getvalue()

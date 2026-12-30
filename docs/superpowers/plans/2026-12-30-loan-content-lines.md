# Loan content lines: plan

> Executed natively with superpowers:executing-plans (user: "yes as described").

**Spec:** `docs/superpowers/specs/2026-12-30-loan-content-lines-design.md`
**Goal:** an incoming loan holds any number of content lines; the total is their sum.
**Constraints:** STRICT + CHECKs; total never stored; no new dependency; UI from shared parts.

## Task 1: storage and service
Files: `alembic/versions/0094_loan_content.py`, `app/models/loan.py`, `app/services/loans.py`,
`tests/test_loans.py`, `tests/test_loan_content_migration.py`, `tests/test_schema_integrity.py`.

- `loan_content(id, loan_id FK CASCADE, specimen_count INTEGER NOT NULL CHECK > 0, description, stamps)`.
- `loan.specimen_count` / `description` go. Both sit in a table CHECK, so `loan` is rebuilt;
  foreign keys are on in migrations, so `loan_specimen` / `loan_document` are stashed and rebuilt
  too, triggers created after the rows are back (a moved specimen would be refused by the insert trigger).
- `LoanInput.contents: list[tuple[float | None, str | None]]`; `LoanView.expected` = sum or None.
- Tests: sum; empty line ignored; text without number, 0, -1, 1.5 refused; outgoing keeps none;
  migration keeps every loan, specimen (also a moved one), document, trigger and index; number +
  text becomes a line; text without number is appended to remarks; downgrade refuses with loans.

## Task 2: form, loan page, docs
Files: `app/ui/loan_form.py`, `app/ui/loan_page.py`, `tests/test_loans_tab.py`, `docs/loans.md`.

- Form: rows of number + description + remove, "Add line", total below; one empty row to start;
  unsaved changes and switching direction keep the rows.
- Page: Contents card lists the lines under the bar.
- Tests (browser): two lines, total 87, reopen shows both, remove one; text without number refused.

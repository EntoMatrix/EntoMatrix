# Loans (#186)

What you lent to others (**outgoing**) and what others lent to you (**incoming**). A third section
of the tab *Permits/Projects/Loans*, beside permits and projects (`docs/permits.md`).

| Topic | Where |
|---|---|
| Rules, status, returns | `app/services/loans.py` (the only owner) |
| Tables (`loan*`, migration 0080) | `app/models/`, the migrations |
| Page, form, field in Digitize | `app/ui/loan_page.py`, `loan_form.py`, `loan_field.py` |
| List to go with the parcel | the Export page with the loan chosen, see `export.md` |

## Rules

- **Status is computed, never stored:** *returned*, else *overdue* (due date passed), else *open*.
  Without a due date a loan is never overdue.
- **Outgoing** is returned when it has specimens and all of them are back: only
  `loan_specimen.date_returned` counts. It needs a person or a collection.
- **Incoming** is returned when somebody says so (`loan.date_returned`): that every *digitized*
  specimen went back says nothing about the rest. It needs a **collection** (never the own one),
  because its specimens are recorded under it; a private one without a code is fine.
- **A specimen is out on one loan at a time,** and an incoming loan holds only specimens of its own
  collection. Triggers refuse anything else; the service says why, and names the other borrower.
  A specimen given to you later stays in the past loan.
- The direction never changes. The collection of an incoming loan is fixed once specimens are in it.
- **"Undo return"** takes back the last action (one specimen, or "All returned"); what was marked
  before stays returned. For an incoming loan: the loan and what went back that day.
- Counts are individuals (`individualCount`), as with permits.
- **Contents of an incoming loan** are lines (`loan_content`: number, required; description, free
  text, no taxon link). The total is their sum, never stored; a description without a number is
  refused. Progress is one bar for the whole loan.
- Deleting a loan, or taking a specimen out of it, touches no specimen.

## Digitizing a loan

Not a mode of its own: it is *Digitize other Collection* with the field **loan**, shown while an
incoming loan is open. Choosing a loan brings its collection; locking it locks both; every saved
specimen joins the loan in the same transaction (`specimens.finalize_specimen(loan_id=…)`). Another
collection lets go of the loan. Locking the collection, or "+1", locks the chosen loan too: otherwise
the specimens after the first would silently miss it. "Digitize this loan" on the loan's
page opens Digitize with both locked. The bar compares with the total of the content lines;
without any line only the count is shown.

## Elsewhere

Records shows the loans of a specimen. Many are added at once on the page of the loan, with "Add from Explore";
Batch tools no longer does it (user, 2026-12-28).

## Decided against

Nothing uses `disposition`, there are no containers, and nothing is sent to TaxonWorks.

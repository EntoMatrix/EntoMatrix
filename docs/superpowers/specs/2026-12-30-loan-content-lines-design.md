# Incoming loan: several content lines

**Why:** a loan may hold e.g. "86 unidentified beetles, 1 Pachycerus echii". One number and one
description cannot say that. The total is added up from all lines.

**Decided (user, 2026-12-30):**
- Any number of lines: number (required, at least 1) + description (optional, free text, no taxon link).
- The total is computed, never stored. Progress stays one bar for the whole loan.
- The loan page's Contents card lists the lines and the total.
- Empty lines are ignored; a description without a number is refused on Save.
- No lines is allowed: then only the digitized count shows.
- Existing loans: number + description become the first line; a description without a number
  moves to the end of the remarks.

**Approaches:** (a) a table `loan_content`, constraints in the database: chosen. (b) numbers inside
one text field or JSON: cannot be added up reliably or checked. Only (a) is sensible.

**Not wanted:** linking lines to taxa, ticking off single lines, contents for outgoing loans.

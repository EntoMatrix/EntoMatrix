# Export (planned, not built)

Design of 2026-12-27, for the version after 0.1.0. Pictures: `data/mockups/export_*.png` (not in git).

**Import** becomes **Import / Export**, with **Export** as its third page. It writes a CSV file, one row per
specimen, with the columns the user chooses, their headings and their order. Nothing in the database is changed.
It is not the TaxonWorks export, which has its own fixed columns and rules (`taxonworks.md` §5c).

## What the user does

1. **Specimens:** those filtered in Explore, or all there are. Unlike Batch tools the page keeps no set: it only
   reads, so it takes what is filtered at the moment of exporting, and the count is that of the moment the page
   was opened. "Filtered in Explore" is off while nothing is filtered there (`specimen_ids()` is None).
2. **Fields:** ticked in groups named like the cards of the forms, with a search. "All" / "None" per group.
3. **Columns in the file:** the ticked fields, with a heading each (the field's own name at first), dragged into
   order, or moved with Alt+↑ / Alt+↓. A newly ticked field comes last.
4. **Preview:** the first rows, as they will be in the file.
5. **Export CSV:** saved in `exports/` of the data folder under the template's name and the date, never over another
   file, then shown in the file manager.

**Refused, with the reason beside the button:** no column, a column without a heading, two with the same heading
(upper and lower case do not count).

## Fields

- One registry in the service (`app/services/table_export.py`): key, group, heading, and how the value is read. The
  page, the preview and the file all read it, so a new field is one entry.
- Headings are the Darwin Core terms. What has none (`collectionName`, `externalLinks`, `disposition`, `tags`) says so
  behind its "?".
- `scientificName` is the name **as determined**, never resolved to the accepted one; that is `acceptedNameUsage`.
  Sex, type status and the like come from the current identification.
- `countryCode`, `taxonomicStatus`, `family` … are derived, as everywhere.
- **One row per specimen.** Several values are joined with ` | `, as collectors are. No row per host or per
  identification, no free joining of tables.
- `associatedTaxa`: "relationship: name", one entry per association.
- Every data attribute of the vocabulary is a field of its own, all tags together are one. Those on the specimen and
  on its event count, not those on an association: it would not be clear which one.
- Not built from `dwc_export.occurrence_row`: that serves TaxonWorks and changes values for it (`verbatimLocality`).
- The name in a CSV cannot be italic; it is written plainly.

## Privacy

- "Leave out confidential records" is on at every opening, also with a template that was saved with it off: a record
  must not leave because of a setting made long ago. The number left out is always said.
- What is confidential: rules 1 to 3b of `dwc_export.export_decision` (specimen, event, collector, taxon), taken out
  into a function of their own that both use. Its `privacy_reasons` will not do: with "do not export" as the
  TaxonWorks setting they also hold people who were merely not asked yet.
- Collectors without consent are named in the file: it goes where the user sends it, not to a public site.
- Switched off, the file has the confidential records, and the page says how many.

## Templates

- A template is the columns: fields, headings, order. **Not** the specimens; those are a favorite in Explore.
- The list on the right is the favorites rail of Explore: a click uses one, ⋮ has Set as default, Rename, Delete; the
  default is chosen when Export opens. "Save as a new template" is below. After a change the name says "changed", and
  "Save the changes" appears; nothing is saved by itself.
- **The rail is taken out of `explore.py` and shared**, not copied; so is the service behind it.
- **Ready-made** ones (in the code, without ⋮): Short list, For bulk import, Everything. To change one, save it
  under a new name.
- Table `export_template`, built like `saved_search` (STRICT, unique name, one default by a partial unique index). In
  the database and not in `config.json`, because it refers to data attributes by id.
- A data attribute that was deleted is dropped when the template is used, and this is said, as with favorites. Exactly
  the same for a field that no longer exists.

## Back into bulk import

"For bulk import" has the columns `bulk_import.OCCURRENCE_TEMPLATE_CSV` has. As soon as a heading is not the
field's own or `catalogNumber` or `scientificName` is missing, the page says that bulk import cannot read the file.
A test exports made-up specimens and imports them into an empty database.

## Decided against, for now

Fixed extra columns, several fields in one column, converting values (date formats, units), Excel files: a
spreadsheet program does it in a minute. The CSV is UTF-8 with a mark that lets Excel read umlauts.

## Open, for the user

- Does the CSV button in Explore go? Proposed: yes, once Export is there, as "Send to Batch tools" did.
- Field observations as rows of the same file, off at first? Proposed: yes; `basisOfRecord` tells them apart.

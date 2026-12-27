# Export (planned, not built)

Design of 2026-12-27, for the version after 0.1.0. Pictures: `data/mockups/export_*.png` (not in git).

**Import** becomes **Import / Export**, with **Export** as its third page. It writes a table, one row per
specimen, with the columns the user chooses, their headings and their order. Nothing in the database is changed.
It is not the TaxonWorks export, which has its own fixed columns and rules (`taxonworks.md` §5c), and not a way to
move data between two databases (last section).

## What the user does

1. **Specimens:** those filtered in Explore, or all there are. Unlike Batch tools the page keeps no set, for it only
   reads. Counts and preview are renewed whenever the page is shown and once more on Export; if they changed then, it
   says so and waits for a second click. "Filtered in Explore" is off while nothing is filtered (`specimen_ids()` is
   None), and None is never read as "all".
2. **Fields:** ticked in groups named like the cards of the forms, with a search. "All" / "None" per group.
3. **Columns in the file:** the ticked fields, with a heading each (the field's own name at first), dragged into
   order, or moved with Alt+↑ / Alt+↓. A newly ticked field comes last.
4. **Preview:** the first rows, as they will be in the file.
5. **Export:** as **Excel** (.xlsx, at first) or **CSV**. Saved in `exports/` of the data folder under the template's
   name and the date, never over another file, then shown in the file manager. The message gives the number of rows
   written and the file name.

**Refused, with the reason beside the button:** no column, a column without a heading, two with the same heading
(compared without case, spaces and punctuation, `bulk_import._norm`).

**File name:** a template's name is free text. Characters a file system does not allow, trailing dots, the reserved
names of Windows and an excessive length are taken out in one tested function.

**Excel and CSV:** the workbook is written with openpyxl like the permit report, numbers as numbers, everything else
as text, so nothing is read as a formula and no decimal point is lost. The CSV is for other programs: comma, decimal
point, UTF-8 with a mark. The "?" says so: a German Excel does not split it by itself.

## Fields

- One registry in the service (`app/services/table_export.py`): key, group, heading, and how the value is read. The
  page, the preview and the file all read it, so a new field is one entry.
- Headings are the Darwin Core terms. What has none (`collectionName`, `externalLinks`, `disposition`, `tags`) says so
  behind its "?".
- `scientificName` is the name **as determined**, never resolved to the accepted one; that is `acceptedNameUsage`.
  Sex, qualifier and the like come from the current identification.
- **`typeStatus` does not:** a type status is permanent and may stand on an earlier identification
  (`type_status.type_status_text`: "Holotype of <name>").
- **Reared specimens:** `eventDate` is the day the larva was found, `lifeStage` the preserved adult. `lifeStageHistory`
  tells the stages with their dates (`data_model.md`). The preview says so if the file has `eventDate` and reared
  specimens, but not that field.
- `countryCode`, `taxonomicStatus`, `family` … are derived, as everywhere.
- **One row per specimen.** Several values are joined with ` | `, as collectors are. No row per host or per
  identification, no free joining of tables.
- `associatedTaxa`: "relationship: name", one entry per association.
- Every data attribute of the vocabulary is a field of its own, headed "attribute: <name>" at first, so that it cannot
  be taken for a Darwin Core term of that name; all tags together are one. Those on the specimen and on its event
  count, not those on an association: it would not be clear which one.
- Not built from `dwc_export.occurrence_row`: that serves TaxonWorks and changes values for it (`verbatimLocality`).

## Privacy

- "Leave out confidential records" is on at every opening, and no template stores it: a record must not leave because
  of a setting made long ago. The number left out is always said.
- What is confidential: rules 1 to 3b of `dwc_export.export_decision` (specimen, event, collector, taxon), taken out
  into a function of their own that both use. Its `privacy_reasons` will not do: with "do not export" as the
  TaxonWorks setting they also hold people who were merely not asked yet.
- **`associatedTaxa` can tell what the row does not:** the other side of an association may be a confidential taxon,
  observation or specimen. Then the whole record is left out if that column is in the file, never the entry alone:
  the record is dropped, not obscured. Without the column it stays.
- Collectors without consent are named in the file: it goes where the user sends it, not to a public site.
- Switched off, the file has a last column `confidential` with the reason, which cannot be taken out, and the page says
  how many there are. The exception to "drop the record" is then also noted in `data_model.md`, which owns the rule.

## Templates

- A template is the columns: fields, headings, order. **Not** the specimens; those are a favorite in Explore.
- The list on the right is the favorites rail of Explore: a click uses one, ⋮ has Set as default, Rename, Delete; the
  default is chosen when Export opens. "Save as a new template" is below. After a change the name says "changed", and
  "Save the changes" appears; nothing is saved by itself.
- **The rail is taken out of `explore.py` and shared**, not copied; so is the service behind it.
- **Ready-made** ones (in the code, without ⋮): Short list, Everything. To change one, save it under a new name.
- Table `export_template`, built like `saved_search` (STRICT, unique name, one default by a partial unique index). In
  the database and not in `config.json`, because it refers to data attributes.
- A data attribute is stored with its id **and** its name: SQLite may give a deleted id to the next new term. If they no
  longer belong together, or the term or field is gone, the column is dropped when the template is used, and this is
  said. Renaming and merging terms (`annotations.merge_terms`) carry the templates along.

## Decided against, for now

Fixed extra columns, several fields in one column, converting values (date formats, units): a spreadsheet program does
it in a minute.

## Later, on its own: moving data between two databases

An exported table read by bulk import would lose or change things today, so the page does not offer it. It would need:
the nomenclatural code and every rank per row; the collection always by its name; the ISO code of the state (a name
alone finds any country's); one event for all its specimens (bulk import makes one per row); the confidential marks;
hosts, tags and links; basisOfRecord; and a test that compares every value after the round trip. Whoever wants to move
a whole collection copies the data folder.

## Open, for the user

- Does the CSV button in Explore go? Proposed: yes, once Export is there, as "Send to Batch tools" did.
- Field observations as rows of the same file, off at first? Proposed: yes; `basisOfRecord` tells them apart.

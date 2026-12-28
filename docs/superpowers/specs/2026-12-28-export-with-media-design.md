# Export: one path for the table and the media

**Why.** The Export page has two sides, "Table" and "Pictures and files". The second writes a list with fixed
columns, but a user may want more about the records in it (user, 2026-12-28). So there is one path: always the
table of chosen columns, and the media with it if wanted.

**Goals.** One page without the switch. One template for all of it. The details of each file (caption, photographer,
licence) are kept.
**Not goals.** No choice of columns for the list of files. No media without a table. No change to what is
confidential, to how file names are put together, or to "Save a copy" in Records.

Mockup, agreed on: `data/mockups/export_with_media.png`.

## Approaches

How table and files fit together:
1. *One row per record, with the file names in `associatedMedia`, and a second sheet with one row per file (chosen).*
2. Only the first table. Caption, photographer and licence of each file would be lost.
3. One row per file. A record with three pictures would stand there three times, and counts would be wrong.

Templates:
1. *One for everything (chosen).* It stands for a purpose; nobody has to remember which two belong together.
2. One for the table and one for file names, to combine. More to manage.

## The page

Records, Privacy, Table, Add a field, **Media**, then the message and the button. The switch at the top goes.

- **Media** is one line with "Export media", not ticked. Ticked, it unfolds: files of, kinds, file name (dropdown, cells,
  what can be added, spaces, without a catalog number), examples. Files are read only while it is ticked.
- **`associatedMedia`** comes into the table as its last column when "Export media" is ticked and goes when it is
  unticked; its alias and place come back with the next tick. It can be moved, renamed and left out like any other, and is then
  offered under "Associations, links and tags", only while media are exported. It holds the names of all exported
  files of the record, joined with ` | `, also those of its event and its associated organisms.
- **The message** is one: rows, files and size, then each reason once. A record left out is counted as a record; a file
  left out for a reason of its own (its photographer or rights holder is confidential) is counted as a file.
- Ticked, but no file to export: Export is off, and the reason stands beside it.
- **For TaxonWorks** as the file name sets Privacy as in Settings and locks it, for the table too, and says so. After another
  choice it is unlocked and stays as in Settings until changed.

## What is saved

**The rule (user, 2026-12-28): an export of more than one file always makes a folder of its own** where the user saves it;
loose files would make a mess there. Only a single file is saved without one.

- **Without media:** one file, as now.
- **With media:** a new folder in the place the user chooses, named like the table file (template, permit, project or loan, and
  date), never one that exists. In it the files and the table.
- **Excel:** sheets "Table" and "Media". **CSV:** the table, and `media.csv` beside it.
- "Media" has the columns of today's `media.xlsx`, also with the files left out or missing and why. `media.xlsx` itself
  is no longer written.
- Every sheet or file with something confidential in it gets its own last column `confidential`.
- No exported file may take the name of the table or of `media.csv`.
- Whole or not at all. Records and files are read in one step and compared with the numbers on the page; if one differs,
  nothing is written until the second click.

## Templates

- The template on the right holds the columns with aliases and order, the header, and media: ticked or not, which files and
  kinds, and **a copy** of the file name. So changing or deleting a saved file name changes no template.
- **Never** the records and Privacy.
- No migration: `export_template.payload` is JSON and gets a further key `media`. A template saved before has none
  and leaves the Media card as it is; so do "Short list" and "Everything".
- The default template decides whether "Export media" is ticked when the page opens; without one it is not.
- A template with "For TaxonWorks" while TaxonWorks is switched off in Settings: this is said, and a file name has to be
  chosen before Export. None is put in its place.
- **File names** keep their table and their default, which "Save a copy" uses. In the card: a dropdown with the saved ones
  and the ready-made ones, and ⋮ with "Save this file name", Rename, Delete, Set as default.
- "Rename" in the shared ⋮ menu (`saved_rail.py`) opens its window only when the menu is opened again. This is
  fixed first, as the menu is used again here.

## Building

- `media_export` makes the rows of the list and copies the files; `table_export` writes the workbook or the CSV. The page
  brings them together; no writer is there twice.
- `associatedMedia` is one more entry in the registry of fields; its definition comes from TDWG's list into `dwc_terms.json`.
- Order: `main` into the branch; the Rename fault; service and templates; the page; `docs/export.md` and CLAUDE.md;
  the pictures and texts of the editing page (`tools/texts`).
- **Tests:** the saved folder read back, for Excel and CSV; a file of several records; nothing chosen; privacy on both
  sheets; "For TaxonWorks" never with anything Settings keep back; old templates; a change between counting and writing; a
  failure leaves no folder. The page is driven in a browser, on an invented collection.

## My calls, to be checked by the user

1. Records without files stay in the table.
2. The first sheet is called "Table"; until now it was "Export".
3. With nothing to export as media, Export is off instead of writing only the table.

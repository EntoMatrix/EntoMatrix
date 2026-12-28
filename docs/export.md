# Export

Since version 0.2.0. Page: `app/ui/export_tab.py`; what is written: `app/services/table_export.py`; templates:
`app/services/export_templates.py`.

Media: `app/ui/export_media.py`, `app/services/media_export.py`.

**Export** is the third page of **Import / Export**: always a table of specimens, one row each, with
the fields the user chooses, and with it the pictures and files of these records if "Export media" is ticked (user, 2026-12-28; until
then these were two sides of the page, and the files had a list with fixed columns only). Nothing in the database is changed. It is not the TaxonWorks export (`taxonworks.md`
§5c), and bulk import is not promised to read the file back: today it would lose or change things. Whoever wants to
move a whole collection copies the data folder.

## The page

1. **Specimens:** those filtered in Explore, or all there are. "Filtered in Explore" is off while nothing is filtered
   (`specimen_ids()` is None), and None is never read as "all". The count is renewed whenever the page is shown and
   once more on Export; if it changed then, the page says so and waits for a second click.
2. **Table:** the header of the file is the editor (user, 2026-12-27). One cell per column, in the order of the file,
   wrapped over as many lines as needed: the field name, below it the alias (a visible input box, user), below that an
   example value. Dragged into
   order, or moved with Alt+← / Alt+→; ✕ takes one out.
3. **Add a field:** those not in the table yet, grouped like the cards of the forms, with a search. A click puts one
   last. "?" shows the Darwin Core definition of every field, here and in the table (`dwc_help`); the text comes
   from `dwc_terms.json`, or from `export_tab._OWN_TEXT` for what is no Darwin Core term.
4. **Header in the file:** *Alias* (the field name where there is none), *Field name and alias* (two rows), or *Field
   name (Darwin Core)*.
5. **Media:** "Export media" is not ticked at first, unless the default template says so. Ticked, the card unfolds (see "Media").
6. **Export** as **Excel** (.xlsx, at first) or **CSV**: saved where the user says ("Where exports go"), suggested
   under the template's name and the date, then shown in the file manager; the message gives the number of rows.

What is to be known (left out, confidential, without names) is said once, below the cards, for table and files together: a record left out
is counted as a record; a file left out for a reason of its own (its photographer, a confidential host) as a file.

**Refused, with the reason beside the button:** no column, or two with the same heading in the chosen kind of header
(trimmed, without case). `confidential` is reserved for the column below.

**File name:** what a file system does not allow (characters, trailing dots, names reserved by Windows, length) is taken
out of the template's name in one tested function.

**Excel and CSV:** the workbook is written with openpyxl like the permit report, numbers as numbers and everything else
as text, so nothing is read as a formula and no decimal point is lost. The CSV is for other programs (comma, decimal
point, UTF-8 with a mark); a German Excel does not split it by itself, which its "?" says.

## Fields

- One registry in the service (`app/services/table_export.py`): key, group, and how the value is read. Page and file
  both read it, so a new field is one entry.
- The names are Darwin Core terms, checked against TDWG's `term_versions.csv` (2026-12-27). Only `collectionName`,
  `lifeStageHistory`, `externalLinks`, `tags` and the data attributes are not; the page marks them, for they stay in the
  file also with the Darwin Core header.
- `scientificName` is the name **as determined**; the accepted one is `acceptedNameUsage`. Sex, qualifier and the like
  come from the current identification. **`typeStatus` does not:** it is permanent and may stand on an earlier one
  (`type_status.type_status_text`: "Holotype of <name>").
- **Reared specimens:** `eventDate` is the day the larva was found, `lifeStage` the preserved adult;
  `lifeStageHistory` tells the stages with their dates (`data_model.md`).
- **One row per specimen.** Several values are joined with ` | `. No row per host or identification, no joining of tables.
- **Worked out from what is stored** (user, 2026-12-27), never stored themselves and empty where the data does not
  say: `previousIdentifications` (the older determinations, newest first: name as determined with its qualifier, by
  whom, when; joined with ` | `; a confidential taxon is not named), `year` / `month` / `day` (only the parts the
  date has; empty where an interval spans several), `higherClassification`, the single ranks from `kingdom` to
  `subgenus`, `specificEpithet`, `infraspecificEpithet`, `taxonomicStatus`, `higherGeography`.
  Nothing is worked out that would have to be guessed or looked up elsewhere.
- Every data attribute is a field of its own, named "attribute: <name>", so that it cannot be taken for a term of that
  name. Those on the specimen and on its event count, not those on an association.
- Not built from `dwc_export.occurrence_row`: that serves TaxonWorks and changes values for it (`verbatimLocality`).

## Privacy

Decided by the user, 2026-12-27.

- What is confidential: rules 1 to 3b of `dwc_export.export_decision` (specimen, event, collector, taxon), one is
  enough; taken out into a function of their own that both exports use.
- **Chosen for each export** (user, 2026-12-28: "everything should be possible, perhaps an export is for own private use
  only"): the card Privacy on the Export page holds for the table and the media (`table_export.Privacy`): confidential
  collection objects, field occurrences and events; confidential taxa; confidential collectors; collectors without a recorded consent to be named (never
  asked, or said no: the app keeps only the consent). Persons
  have three answers: not exported, without the name (`recordedBy` is empty, nothing else), with the name. "Everything" sets all of
  it, "As in Settings" sets it back. It begins as in Settings at every opening and is stored in no template, so that no
  file holds more than one thinks. What is kept out for one reason stays out, whatever the others say. The numbers are always said.
- **TaxonWorks is not part of this choice:** Settings alone decide there. With files named "For TaxonWorks" the card is set as in
  Settings and locked, for the table too (`export_tab._choice` enforces it, whatever stands on the page).
- Without the name empties `recordedBy` only. If the last name stands in another text of the record (`record_values.still_named`:
  label, georeferencedBy, remarks …), the Export page and the TaxonWorks page say so with the columns and numbers; nothing is changed or
  held back (user, 2026-12-28).
- While confidential taxa are left out, one in `associatedTaxa` or `previousIdentifications` is written as "(a
  confidential taxon, not named)" (`record_values._associated`); a host whose own
  field occurrence is confidential likewise, while confidential records are not exported.
- With anything confidential in it, the file gets a last column `confidential` with the reason, also where only an
  earlier identification or a host is confidential, as nobody may pass it on unawares.
- Export writes only what was said on the page: the numbers (rows, left out, confidential, without names) are taken
  again, and if one differs, nothing is written until the second click.

- **The overview in Settings** ("Privacy: what is not exported", asked for by the user) shows these rules as steps, with the number of
  collection objects at each (`table_export.privacy_steps`: each once, at the first step that applies). The two steps
  about collectors are a choice, "Not exported" or "Without the collector’s name". They hold for TaxonWorks, and an export begins with them.

## Templates

- **One template for all of it** (user, 2026-12-28), as it stands for a purpose: the columns, their aliases, their order, the kind of
  header, and the media: ticked or not, which, and how they are named. **Not** the specimens; those are a
  favorite in Explore. **Never** the privacy.
- Of a file name it holds a **copy**: changing or deleting a saved file name changes no template.
- One saved before 2026-12-28 has no `media` in its payload; it and the ready-made ones leave the Media card as it is.
- "For TaxonWorks" in a template while TaxonWorks is switched off: this is said, and a file name has to be chosen first.
- The list on the right is the favorites rail of Explore, shared (`app/ui/saved_rail.py`): a click uses one; ⋮ has Set as default, Rename, Delete. After a change "Save the changes" appears.
- **Ready-made** (in the code, without ⋮): Short list, Everything.
- Table `export_template`, built like `saved_search`. In the database, because it refers to data attributes: by id
  **and** name, as SQLite may give a deleted id to the next new term. What no longer fits is dropped when the template is
  used, and this is said.

## Media

Mockup agreed on by the user, 2026-12-28 (`data/mockups/export_with_media.png`).

- **How table and files fit together:** one row per record, with the names of its files in `associatedMedia` (its own, those of its
  event and of its associated organisms, joined with ` | `), and a list with one row per file. Not one row per file in the table: a record with three
  pictures would be counted three times. The column comes and goes with "Export media" and keeps its place and alias meanwhile; it can be left out.
  Records without files stay in the table. A file missing in the media folder is not named in the table, only in the list.
- **More than one file always goes into a new folder** (user, 2026-12-28: "otherwise it can create a mess"), called like the table (template, or permit,
  project, loan, and the date), never into one that exists.
- **The list:** the sheet "Media" of the Excel file, or `media.csv` beside the CSV. No file may take the name of the table or of the list.
- **Too much for a cell of Excel** (32,767 characters, some hundred file names): refused with the reason, never cut; CSV has no such limit.
- **Nothing to export as media:** Export is off and says why; it does not quietly write only the table.

- **Which:** of the chosen records, ticked each: the files of the collection objects themselves (at first only these), of
  their associated organisms, of their collecting events, and of the field occurrences where these are chosen above.
  The kinds that are there can be ticked off. Documents of permits, projects and loans are not among them: they have
  "Save a copy" at their own entry.
- **Every file once,** however many records it belongs to; the list has one row for each file and record.
- The files are copied as
  they are. Whole or not at all: what fails takes its folder with it, and too little space is said before.
- **What an association shows is judged like a record of its own** (`table_export.judge_beside`): the host or the other
  collection object can stand at another event, so its event, collector and their consent count for the pictures, too.
- **The list** tells of every file what it belongs to, catalog number, name, relationship and associated
  organism, date and place, caption, photographer, licence, source; also of those left out and those missing in the media folder.
- **Privacy** as for the table: the same choice. A file whose rights holder or photographer is confidential is left out unless
  confidential collectors are exported with the name. A collector whose name the table leaves out is not named as the
  photographer either; other photographers are, as their licences ask for it. Confidential ones left out are only counted, never listed.

### File names

Asked for in #200 (2026-12-28): put together like the columns of the table, from the same cells and pills
(`app/ui/pill_cells.py`; the names: `app/services/file_names.py`, without database or disk).

- **Pieces:** fields; a *separator* (any text, always there); a *separator if needed* (only between two parts that are there and are
  no separators); *if collection object / associated organism / collecting event / field occurrence* (any text, only for files of that kind);
  *and … more* (a file of several records); the *increment* (1, 2 …, 01, 02 … from ten on, only where names would be the same).
  "catalogNumber, separator `_`, if collecting event `Habitat`, increment" gives `JJPC-23344_1.jpg` and `JJPC-23344_Habitat1.jpg`.
- **No two files ever get one name,** also where capitals make no difference (Windows, macOS): without an increment the number
  comes at the end. The main picture comes first.
- A file of a collecting event has the smallest catalog number of its collection objects that are exported. **What has no value
  for any field** is called after what it is: taxon, or date and locality, so a name is never empty. Without a catalog number: named after
  the taxon (at first), or left out and named in the list.
- The taxon is the name as determined now, without author and subgenus, but with its doubt ("cf_Polydrusus_formosus"): a
  file must not say more than the identification. Characters no system allows are refused in a text and replaced in a value.
- **A catalog number or a date is never cut,** nor is typed text: a name too long for a file system is refused. Other long values share the room. On a
  sheet in Records such a template gives way to the catalog number, for the sheet has to open.
- **Saved file names** (table `file_name_template`, 0090; `template_store.py` holds the rules of both) are chosen in a dropdown on the card, whose ⋮
  menu saves, renames and deletes them. Ready-made: Catalog number, Taxon name, Taxon name and catalog number, For TaxonWorks.
- **"Save a copy"** and "Save all" on the sheets in Records name files by the default file name, else by "Catalog number"
  (`media_export.sheet_names`): there also the files of the event ("EXC-1_event.jpg") and the hosts ("EXC-1_feeds_on_Quercus_robur.jpg"). One goes where
  the user says, several into a new folder of their own there. There is no "open in folder" for the media
  store: its files are named by checksum and must not be changed.

### For TaxonWorks

For its task "New filename depicting image", only offered with TaxonWorks switched on. What it expects (@ 897f385):

- The file name without its ending is exactly the catalog number of a collection object that is there already, with prefix
  and capitals (`stub_depiction`, `app/models/image.rb:113-135`). "EXC-00012_1.jpg" is refused. So the 2nd, 3rd … picture
  of an object lie in the folders `2`, `3` …, to be dropped there one after the other.
- Pictures only, of collection objects only. No caption, photographer or licence is taken over.
- A picture the project has already gets no second depiction (`deduplicate_create`, `image.rb:139`): one of several
  objects is shown with the first only. The list says at the others that they are to be added by hand.
- TaxonWorks calls it a prototype, not for day-to-day work (`config/interface/task_descriptions.yml:993-1001`).

Privacy is as in Settings (above). Left out and named in the list: no number, a number that stands in
two collections (it would get to the wrong object) or that cannot be a file name.

## Where exports go

Nothing exported lands in the data folder by itself (user, 2026-12-27); it is for the database, the media store, settings
and backups. `app/ui/save_to.py` asks each time and is the only way for every export: table, media, reports of
permits, lists of loans, the TaxonWorks file, CSV. One file: "Save as" with a name suggested; several: a folder,
in which the app makes a new one. It opens where something was saved last (`export_folder` in `config.json`).

- **The dialog is the system's** (`app/services/save_dialog.py`), opened by the app, not by the browser. Linux: `kdialog`
  on KDE, else `zenity`; neither is needed. Where there is none or it fails (also: ends within a second, as nobody
  cancels that fast) the question comes in the page. While it is open the page says so, with "Choose here
  instead" for one that hangs or lies behind the window. Closing the app closes it.
- A handler that asks is wrapped in `save_to.on_page`: its button may have been drawn anew meanwhile, and a message
  from there would be an error.
- **Refused, and asked again:** the data folder and what is in it; the program's folder, which an update empties.
- A file is written beside its place and then swapped in: whole or not at all. Cancel saves nothing.
- Tests and scripts set `ENTOMATRIX_SAVE_TO=<folder>`: saved there without asking, and not shown.
- Files saved by earlier versions in `data/exports`, `permit_reports`, `loan_lists` and `taxonworks_exports` stay there.
- The PDFs of printed labels are no export: they stay in their folder (its own setting).

## Not planned

Kept exports, links to permits, projects and loans, "only what was not exported yet", fixed extra columns, merged fields,
converted values (user, 2026-12-27: feature creep).

## Field occurrences

"Also the field occurrences" adds them as rows, off at first; `basisOfRecord` tells them apart, and `occurrenceID`
is their number (empty for collection objects, which have a catalog number).

## Where the records come from

An export is always the table of chosen columns and aliases, with or without media; only the source differs (user, 2026-12-27):
what is filtered in Explore, a **permit, project or loan** (`table_export.sources`), or all. "Export" on the page of a permit,
project or loan opens Export with it chosen (`export_tab.take`). Of a permit or project what belongs to it
(`permits.record_ids`; what is still to check and field occurrences not ticked are left out, and the page says how many), of a loan all it holds, returned ones too. They are read in the same step
as they are counted or written. The choice stays until another is made; the file has the name of the permit or loan.

## No export button in Explore and Batch tools

Their CSV buttons are gone (user, 2026-12-27), as "Send to Batch tools" was before: the Export page takes the
collection objects filtered in Explore, and leaves out what is confidential, which those buttons did not.

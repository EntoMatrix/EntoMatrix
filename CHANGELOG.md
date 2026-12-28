# Changelog

What is new for users of EntoMatrix, newest version first. The installers are on the
[releases page](https://github.com/EntoMatrix/EntoMatrix/releases).

## 0.2.1

**New**

- **Permits, projects and loans:** *Add from Explore* adds the records you have filtered in Explore. Permits and projects can use the filter itself instead of single conditions; it stays with them as it was taken. The time frame of a permit still holds beside it. Loans have no filters, because a loan holds what really left.
- Their pages are rearranged: adding records is at the top, and what was called conditions is one card, *Filters*. Each taxon there is included or excluded with a click.
- A permit shows which of its records are covered: blue, to check: orange, not covered: red, in the list and on the map. Each record says whether the filters found it or you added it, and which filter does not fit. Records that are not covered can be removed one by one, on the map or all at once, and no longer count towards a limit.
- **Batch tools:** put a set together from Explore, from a permit, project or loan and by searching, then exclude single ones. One list shows everything that will be changed. Every change asks first and says what it would replace or leave out. *Show in Explore* shows the set on the map and in the dashboard; your filters there come back afterwards. Adding to a permit, project or loan is now done on their own pages.
- **Export** takes its records from the filter in Explore, from a permit, project or loan, or takes all. The permit report, the loan list and the CSV buttons in Explore and Batch tools are gone; the Export page does their work.
- **Privacy** is chosen for each export and begins as in Settings. A confidential collector can be left out, exported without the name or with it. Settings show step by step what stays out of an export, with the numbers.
- **Names of exported pictures and files** are put together from fields and your own text, like the columns of a table, and kept as templates ([#200](https://github.com/EntoMatrix/EntoMatrix/issues/200)).
- **Import from iNaturalist** fills in recordedBy with the name of the observer, or the user name if there is none. A new person is added to People when you save ([#199](https://github.com/EntoMatrix/EntoMatrix/issues/199)).
- **Explore:** a link from Overview, Taxonomy or TaxonWorks no longer replaces your filters for good. It opens as a temporary filter, and yours come back when you remove it.
- **Overview:** when there is a newer version, the card *Version* reminds you to back up the data folder first, and opens it.
- Favorites remember whether past identifications are searched.
- *Clear all* in Explore also resets which identifications are searched.

**Repaired**

- A country, province, habitat or other entry that begins with Ä, Ö, Ü or another accented capital could be saved only once; the next record with it was refused.
- Bulk import: one row that cannot be imported no longer takes back the rows before it, and the import always comes to an end ([#201](https://github.com/EntoMatrix/EntoMatrix/issues/201), also the next points). An individualCount that is not a number is reported, no longer read as 1.
- Merging people: if one of them is confidential, the one that is kept becomes confidential. Pictures that name the photographer follow a new name.
- New catalog numbers continue after imported ones, too.
- A collection object is always at least 1 individual; 0, none seen, is only possible for a field occurrence.
- Merging the default preparation into another one makes that the default.
- An unknown country code without a country, and a coordinate that is no number, are refused instead of left out.
- A taxon cannot be placed under one that belongs to it.
- Explore: a date filter finds events of several days that begin on that day or in that month.
- Explore: a filter follows when a person is renamed, or names are merged. A favorite of a deleted taxon no longer shows another one.
- Explore: the field occurrences are shown again after a link had hidden them.
- Export keeps *All collection objects* when you come back to the page.
- Permits, projects and loans: a click anywhere on the box for the PDF or scan opens the file dialog.
- Field occurrences are exported with their occurrenceID.

## 0.2.0 (2026-12-27)

**New**

- **Export**: a new page under Import / Export. Tables with the fields you choose, named as you like or in Darwin Core, kept as templates. Pictures and other files are copied under readable names, by catalog number or taxon, also as TaxonWorks expects them for loading pictures in bulk.
- Exports ask where to save, with the dialog of your system. Nothing is put into the data folder any more.
- Records, permits, projects and loans: a button saves a copy of a picture or document.
- Photos and sounds come along with an observation from iNaturalist.
- Permits, projects and loans: records are added with a search for number, taxon, place, date or person. Permits and projects can also hold field occurrences.
- The page the app opens on shows the version and looks for a newer one.
- The pages use the words of TaxonWorks: *collection object* and *field occurrence*. The tabs are in a new order.

**Repaired** (not tested on Windows and macOS before the release)

- Windows: a name could not always be chosen from its list with the mouse, and only the typed text was left in the field.
- Windows: the app no longer stops when the computer sleeps. Only closing the window stops it.
- If the app hangs for a while, nothing typed in the meantime gets lost, and the page is not loaded anew.
- Windows: the app window opens maximized.

## 0.1.1 (2026-12-27)

Repairs for the first release:

- The first taxon of a new collection can be created. In 0.1.0 it was refused.
- Windows: At the end of the installation "Open EntoMatrix now" should bring the app to the front when it starts (hopefully)
- If TaxonWorks does not answer while OTU ids are looked up, this is said, and nothing is marked as wrong because of it.

## 0.1.0 (2026-12-27)

The first release.

# Changelog

What is new for users of EntoMatrix, newest version first. The installers are on the
[releases page](https://github.com/EntoMatrix/EntoMatrix/releases).

## 0.2.2

**New**

- **Offline maps for *Detect location*:** download them for each continent in Settings → General. Country, state, county, municipality and island then come from your own computer in under a second, without internet. Nominatim, the online service used until now, is asked only where none of your maps reaches, and the message says so. You can also stay with Nominatim only.

**Changed**

- **Documents** of permits, projects and loans can be named. They are listed under *Details* on a loan and in their own card on a permit or project.
- **Incoming loans** can list their contents in several lines, such as 86 unidentified beetles and 1 *Pachycerus echii*. The total is added up from the lines. What you had entered for a loan becomes its first line; a description without a number moves to the remarks.
- **Detect location with Nominatim** knows for 138 countries which level is the county and which the municipality. In other countries it leaves both empty and says so; these are mostly countries from Q to Z outside Europe. The offline maps have their own rules for every country.
- *Detect location* no longer fills in admin. region: Nominatim has no Regierungsbezirk, and what came instead was something else in every country. You can still enter it yourself.

**Repaired**

- **Identifications:** the pencil turns the form for a new identification into the one for editing. Until now a second form opened below the first. A new identification you have started has to be added or cleared first, with the new button *Clear entry*. For a saved identification a warning says that a new one is usually better, because it keeps the history.
  - verbatimIdentification is filled in for editing only if it differs from the name of the taxon.
- **qualifier and typeStatus** say so when typed text was not taken over because nothing was chosen from the list, as identifiedBy already did.
- Nominatim: *Detect location* fills in the municipality of a town that is its own county or state, such as Reading, Augsburg or Vienna. In Belgium, Hungary and Romania it no longer takes a group of municipalities for the municipality.
- The map in Digitization always shows the coordinates of the form. Until now it could still show the point, or the uncertainty, of the collecting event before when these fields were empty.
- A stateProvince without an ISO code is no longer saved as the one of the same name in another country.

## 0.2.1

**Changed**

- **Permits, projects and loans:** *Add from Explore* adds the records you have filtered in Explore. Permits and projects can use the filter itself instead of single conditions; it stays with them as it was taken. The time frame of a permit still holds beside it. Loans have no filters, because a loan holds a fixed set of specimens.
  - Pages are rearranged: adding records is at the top, and what was called conditions is one card, *Filters*. Each taxon there is included or excluded with a click.
  - A permit shows which of its records are covered: blue, to check: orange, not covered: red, in the list and on the map. Each record says whether the filters found it or you added it, and which filter does not fit. Records that are not covered can be removed one by one, on the map or all at once, and no longer count towards a limit.
- **Batch tools:** put a set together from Explore, from a permit, project or loan and by searching, then exclude single records manually. One list shows everything that will be changed. Every change asks first and says what it would replace or leave out. *Show in Explore* shows the set on the map and in the dashboard; your filters there come back afterwards. Adding to a permit, project or loan is now done on their own pages.
- **Export** takes its records from the filter in Explore, from a permit, project or loan, or takes all. The permit report, the loan list and the CSV buttons in Explore and Batch tools are gone; the Export page does their work.
  - **Privacy** is chosen for each export and begins as in the settings for TaxonWorks. A confidential collector can be left out, exported without the name or with it. Settings show step by step what stays out of an export, with the numbers.
  - If the name of a collector is left out of an export, the page says when it may still be in another text, such as the label or the remarks.
  - **Pictures and files go along with the table:** tick *Export media* on the Export page. Table and files are saved together into a new folder, with a list that says which file belongs to which record. One template keeps the columns, the choice of files and their names.
  - **Names of exported pictures and files** are put together from fields and your own text, like the columns of a table, and can be saved for the next time ([#200](https://github.com/EntoMatrix/EntoMatrix/issues/200)).
- **Records:** every card of a collection object has its own button to edit just that part, in a window. A card that is still empty has a button to add something. When you remove an association, you are asked whether its field occurrence should be deleted, too.
- **Add collection objects to a collecting event:** its page in Records has a button that opens Digitization with this event already chosen ([#203](https://github.com/EntoMatrix/EntoMatrix/issues/203)).
- **Digitization:** *Reuse locality* also works when an event is already chosen or copied. You get a new event with only the place filled in.
- **Import from iNaturalist** fills in recordedBy with the name of the observer, or the user name if there is none. A new person is added to People when you save ([#199](https://github.com/EntoMatrix/EntoMatrix/issues/199)).
- **Explore:**
  - A link from Overview, Taxonomy or TaxonWorks no longer replaces your filters for good. It opens as a temporary filter, and yours come back when you remove it.
  - The search field suggests dispositions.
  - Favorites remember whether past identifications are searched.
  - *Clear all* also resets which identifications are searched.
- **Overview:**
  - When there is a newer version, the card *Version* reminds you to back up the data folder first, and opens it.
  - The card *Orphaned records* lists collecting events that no record belongs to, and pictures and files that nothing uses. These can be deleted there.
- **Deleting:** collection objects, and collecting events without records, have a *Delete* button in Records. The question says what is deleted with them and, if TaxonWorks is set up, whether the object is there.
- **Catalog numbers belong to a namespace**, as in TaxonWorks. A collection object keeps its number when it moves to another collection and can get one there, too. Exports write the number of its collection as catalogNumber and the others as otherCatalogNumbers; the search finds it by any of them. With *Add catalog number* you enter a number it had elsewhere, with its namespace. Each collection has its namespace by itself. Two collections can share one: choose it when you add the collection, or merge them in Controlled Vocabularies.
  - **A namespace can have a prefix**, for example "MHC-". Every new number begins with it: it stands in front of the field, and you type only the rest. The numbers you have stay as they are. Your own collection always has one, at first its collection code and "-".
  - **A catalog number is never used twice** in its namespace, also not after its collection object was deleted.

**Repaired**

- A country, province, habitat or other entry that begins with Ä, Ö, Ü or another accented capital could be saved only once; the next record with it was refused.
- Bulk import: one row that cannot be imported no longer takes back the rows before it, and the import always comes to an end ([#201](https://github.com/EntoMatrix/EntoMatrix/issues/201), also the next points). An individualCount that is not a number is reported, no longer read as 1.
- Merging people: if one of them is confidential, the one that is kept becomes confidential. Pictures that name the photographer follow a new name.
- New catalog numbers continue after imported ones, too.
- A collection object is always at least 1 individual; 0, none seen, is only possible for a field occurrence.
- Merging the default preparation into another one makes that the default.
- An unknown country code without a country, and a coordinate that is no number, are refused instead of left out.
- A taxon cannot be placed under one that belongs to it.
- Explore:
  - A date filter finds events of several days that begin on that day or in that month.
  - A filter follows when a person is renamed, or names are merged. A favorite of a deleted taxon no longer shows another one.
  - The field occurrences are shown again after a link had hidden them.
- Export keeps *All collection objects* when you come back to the page.
- Permits, projects and loans: a click anywhere on the box for the PDF or scan opens the file dialog.
- Digitization: the map of a chosen event is locked like the rest of it. The point could be moved there, which made a copy of the event unnoticed.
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

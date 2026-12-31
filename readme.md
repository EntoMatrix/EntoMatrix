<img width="1280" height="220" alt="EntoMatrix: a collection management system for personal insect collections" src="docs/images/banner.webp" />

# Purpose
Local database system to capture and edit specimen data for a personal entomological collection.  
Main goal is close integration with the [weevil project on TaxonWorks](https://catalog.curculionoidea.org), with the aim to export specimen data to TaxonWorks and to track subsequent diversions in the datasets via regular API comparison. This will highlight e.g. cases when a specimen was reidentified and needs updating in the other database.

Based on python, user interface in an internet browser.
## Key features

https://github.com/user-attachments/assets/2bf362fd-44c4-4875-a368-1127c056c4e2

Data structure designed around [Darwin Core](https://dwc.tdwg.org/) and the [Darwin Core Batch Importer on TaxonWorks](https://docs.taxonworks.org/guide/import.html)
#### Taxonomy Import
Search taxon names, import them with synonymy status, authorship and their parent taxa if not already present in the local database.
- For weevils from [weevil project on TaxonWorks](https://catalog.curculionoidea.org)
- For plants also from [weevil project on TaxonWorks](https://catalog.curculionoidea.org) (compatibility, more taxonomic ranks possible) or the [World Checklist of Vascular Plants](https://powo.science.kew.org/about-wcvp), whose archive is downloaded once from within the app and then searched offline. Or Catalogue of Life.
#### Unique Identifiers
- unique identifiers for collection objects
    - streamlined workflow to assign unique identifiers for collections (such as my own) which have been digitized without unique identifiers
#### Georeferencing
- georeference using the point-radius method, by drawing a circle on a map.
- Based on the coordinates: Automatic retrieval of country, province, county, municipality and island from [offline maps](https://github.com/EntoMatrix/entomatrix-maps) you download for each continent, or via [Nominatim](https://nominatim.org/) (OpenStreetMap), for the administrative areas containing the point. The locality is entered by hand.
- A warning when the uncertainty circle reaches across an administrative boundary.
#### Biological Associations
- Using the definitions for Biological Relationships (e.g. "collected from" or "feeding observed in the wild on") that we defined for TaxonWorks. The definitions get updated live from TaxonWorks via the API.
#### Data Integrity
- Controlled vocabularies (persons, collections, preparations, dispositions, habitats, sampling protocols, and the geography levels country, province, region, county and island): Helping to keep data consistent. If you made a mistake (like adding both P Müller and Peter Müller), you can merge them and all data is re-linked to the remaining name.
- Countries and provinces additionally carry their ISO code, so two places that share a name (like Limburg in Belgium and in the Netherlands) stay apart.
- The database is snapshotted at every launch and checked for corruption before the app serves a page. A warning appears whenever a form holds unsaved data.
#### Workflows
- **Specimen Digitization**: Digitize Specimens based on the Darwin Core Format
    - Standard: For specimens that have labels but are not databased yet. Can use pre-printed catalog number labels.
    - Mounting session: For specimens that have no labels, labels will be sent to print queue. Aimed at workflows that involve several specimens from one collecting event.
    - Digitize other collection: For specimens at other collections, or loaned material. Can use any catalog number format.
- **Records**: View and edit records 
- **Explore**: Browse the collection, or filter your dataset based on sets of AND/OR/NOT filters. View/compare the filtered results in various formats or download a spreadsheet. You can also open specimens or events in "Records".
- **Import & Assign**: Assign unique identifier labels to a collection that was digitized without unique identifiers for specimens
- **Batch tools**: Apply one change (e.g. a disposition, or a move to another collection) to many specimens at once
- **Labels**: Print labels and generate catalogue numbers
#### Media and other attachments
- Add media files (images, sound, video, documents, sequences) to collecting events, specimens and biological associations. Files are copied into a managed folder, so the original may be moved or deleted afterwards.
- Link a specimen to an external resource, e.g. an iNaturalist observation.
- Specimens that were reared: The preserved beetle keeps its own record, and the earlier life stages it was collected in (e.g. a larva, observed May 2 2020) are recorded on it as a life-stage history rather than as duplicate specimens.
#### Printing
- Print Queue: all staged labels are printed together on one sheet, with the data, identifier and determination label of a specimen aligned in a column.
- A label can be edited before printing without changing the record it was composed from.
#### Micro-Features
- Notifications about errors, fading by themselves unless you hover with mouse cursor above them

## Planned features:
- Enrich collecting events with a habitat classification, by intersecting the coordinates with a habitat map. More metadata, e.g. plant lists for localities etc etc
- Better georeferencing: [Ortus](https://github.com/jobrunner/ortus) or a similar approach built into EntoMatrix

# Get started
## DISCLAIMER
This program comes with absolutely no warranty. It was vibe-coded by me for my personal collection. I trust it enough to manage my own collection with it, but I cannot take responsibility for other peoples data.

## How to get it running
Developed and tested mostly on Linux. On Windows, only the setup was tested, it was never tested on macOS.

### Where is the data folder?
The installed app asks at its first start where to keep the collection. You can change that in *Settings → Data folder*. Updating or removing the app never touches that folder. Choose one on your own disk: the database can be damaged in a folder that is synchronised with the cloud, or on a network drive.

### Windows (limited testing)
Download `EntoMatrix-…-Windows-Setup.exe` from the [releases](https://github.com/EntoMatrix/EntoMatrix/releases) and run it. It needs no administrator rights and brings everything along. Windows may say that it does not know the program: *More info* → *Run anyway*. Then start *EntoMatrix* from the Start menu.

### macOS (Apple silicon, not tested at all)
Not tested: Download `EntoMatrix-…-macOS.dmg` from the [releases](https://github.com/EntoMatrix/EntoMatrix/releases), open it and drag the app to *Applications*. The app has no signature by Apple, so the first start is refused: go to *System Settings → Privacy & Security* and press *Open Anyway*.

### Linux, or from the source (thats how I run it)
You need git, [uv](https://docs.astral.sh/uv/getting-started/installation/) and Pango, which most desktops have already:

| System | Pango |
|--------|-------|
| Debian, Ubuntu | `sudo apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0` |
| Fedora | `sudo dnf install pango` |
| Arch, Manjaro | `sudo pacman -S pango` |
| macOS | `brew install pango` |

```bash
git clone https://github.com/EntoMatrix/EntoMatrix
cd EntoMatrix
uv run run.py        # installs the packages at the first start, then opens the app
```

The app creates its database at the first start and migrates it at every later one. Its data is in the folder `data`, unless you choose another one in the settings.

**On Linux, start it from your application menu** from then on: the first start adds an entry there. Launched that way the app runs without a terminal, and closing its window stops it. In a terminal, `uv run run.py` shows the log.

With conda instead of uv: `conda env create -f environment.yml`, `conda activate collection`, `python run.py`.

## First steps
At the first start an assistant asks for your name, your collection with its abbreviation (every catalog number begins with it), and whether you want to connect to TaxonWorks. All of it can be changed later.

## Licence
[MIT](LICENSE): everyone may use, change and pass on EntoMatrix. The weevil in the icon is by Marc Hoffmann and not covered by it; see [NOTICE.md](NOTICE.md).

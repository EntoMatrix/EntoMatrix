# Editing all texts of the app, with pictures

**Why.** Many texts sound odd because they were generated. The user wants to read all of them and rewrite
them, each beside a picture of where it appears. Approved 2026-12-28; the Export page comes first, to try it out.

**Goals.** Every text of a page is listed, also those that rarely appear (errors, dialogs) and the texts behind
the "?". Edits are kept while typing. Nothing in the app changes until the edits are applied.
**Not goals.** No translation, no texts moved out of the code, no feature of the app itself. The definitions of
Darwin Core terms are the standard's own and are not offered.

**Approaches.**
1. *A local page beside the app (chosen).* Shows hidden texts too, does not touch the app.
2. Clicking texts in the running app. Hidden messages are never seen, and it changes the app.
3. A spreadsheet. No pictures beside the field, easy to break the changing parts.

**How (`tools/texts/`).**
- `extract.py` reads the texts from the Python files of a page. What changes in a text is shown as `{name}`.
- `shoot.py` runs the page on an invented collection in a temporary folder, brings it into its states, and takes
  a picture of each with the place of every text in it. It never opens the user's database.
- `serve.py` is the page to edit in, on 127.0.0.1 only. Edits go to `edits/<page>.json`.
- `apply.py` writes the edits into the code. It refuses an edit that loses a changing part and one whose text
  is no longer in the code, lists the tests with the old wording, and writes all or nothing. A text that the
  program also compares with is left to be changed by hand.
- `pages/<page>.py` says which files belong to a page and which states to photograph.

**Order.** Editing first, applying on one branch once the other work on `main` is merged.

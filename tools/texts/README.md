# Editing the texts of the app

    python tools/texts/serve.py export            # the page to edit in; opens in the browser
    python tools/texts/apply.py export            # says what the edits would change
    python tools/texts/apply.py export --write    # changes the code, all or nothing
    python tools/texts/shoot.py export            # new pictures, after the page has changed

Use the Python of the conda env `collection`. Edits are in `edits/export.json`; those put into
the code are taken off it, notes stay. The pictures show an invented
collection in a temporary folder; the user's database is never opened.

Not listed: field names and definitions of Darwin Core (the standard's own), bare counts ("5 rows."), the words
"row", "file" and "template" where they are filled into another text, the reasons in the column "confidential"
(the program compares with them), and what belongs to another page (the folder list when saving).

A new page: `pages/<page>.py`, like `pages/export.py`. `shoot.py` lists what has no picture ("SAY WHEN": no word
yet on when it appears) and what was seen but is in no text. Design: `docs/superpowers/specs/2026-12-28-text-editor-design.md`.

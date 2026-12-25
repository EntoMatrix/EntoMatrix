"""Rebuild app/static/dwc_terms.json, the Darwin Core texts of the header's help mode.

    curl -o term_versions.csv https://raw.githubusercontent.com/tdwg/dwc/master/vocabulary/term_versions.csv
    python -m scripts.build_dwc_terms term_versions.csv

Takes the recommended version of every term app/ui/dwc_help.py uses; refuses if one is absent.
"""
import csv
import json
import sys
from pathlib import Path

from app.ui.dwc_help import USED

OUT = Path(__file__).parents[1] / "app" / "static" / "dwc_terms.json"
NAMESPACES = {"dwc": "http://rs.tdwg.org/dwc/terms/", "dcterms": "http://purl.org/dc/terms/"}


def build(csv_path: str) -> dict:
    terms = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = row["term_localName"]
            prefix = next((p for p, ns in NAMESPACES.items() if row["term_iri"] == ns + name), None)
            if name in USED and row["status"] == "recommended" and prefix:
                terms[name] = {"prefix": prefix, "definition": row["definition"], "examples": row["examples"],
                               "issued": row["issued"]}
    if USED - set(terms):
        sys.exit(f"not in Darwin Core: {sorted(USED - set(terms))}")
    return {"source": "https://github.com/tdwg/dwc vocabulary/term_versions.csv, CC BY 4.0",
            "terms": dict(sorted(terms.items()))}


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(sys.argv[1]), indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")

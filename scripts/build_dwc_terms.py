"""Rebuild app/static/dwc_terms.json, the Darwin Core texts of the header's help mode.

    curl -o term_versions.csv https://raw.githubusercontent.com/tdwg/dwc/master/vocabulary/term_versions.csv
    python -m scripts.build_dwc_terms term_versions.csv

Takes the recommended version of every term app/ui/dwc_help.py uses; refuses if one is absent.
"""
import csv
import json
import sys
from pathlib import Path

from app.ui.dwc_help import LABELS

OUT = Path(__file__).parents[1] / "app" / "static" / "dwc_terms.json"
NAMESPACE = "http://rs.tdwg.org/dwc/terms/"


def build(csv_path: str) -> dict:
    needed = {*LABELS.values(), "scientificName"}
    terms = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            name = row["term_localName"]
            if (name in needed and row["status"] == "recommended"
                    and row["term_iri"] == NAMESPACE + name):
                terms[name] = {"definition": row["definition"], "examples": row["examples"],
                               "issued": row["issued"]}
    if needed - set(terms):
        sys.exit(f"not in Darwin Core: {sorted(needed - set(terms))}")
    return {"source": "https://github.com/tdwg/dwc vocabulary/term_versions.csv, CC BY 4.0",
            "terms": dict(sorted(terms.items()))}


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(sys.argv[1]), indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")

"""Writes the edits into the code: ``python tools/texts/apply.py export`` only says what it would do, with
``--write`` it does. All or nothing."""
from __future__ import annotations

import ast
import importlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(HERE)]
import extract  # noqa: E402

WIDTH = 120


def problem(old: str, new: str, parts) -> str | None:
    """Why this edit cannot be used."""
    if not new.strip():
        return "it is empty; to remove a text, say so in the note"
    used = re.findall(r"\{([^{}]*)\}", new)
    if missing := [p for p in parts if p not in used]:
        return "a changing part is missing: " + ", ".join(f"{{{p}}}" for p in missing)
    if unknown := [p for p in used if p not in parts]:
        return "no such changing part: " + ", ".join(f"{{{p}}}" for p in unknown)
    if len(used) != len(parts):
        return "a changing part stands there twice"
    if re.search(r"[{}]", re.sub(r"\{[^{}]*\}", "", new)):
        return "a single { or }"
    return None


def literal(text: str, parts: dict[str, str], column: int, was: str) -> str:
    """The text as Python, in lines that are not too long. ``was``: how it stood there."""
    inner = "".join(parts.values())
    quote = next((q for q in "\"'" if q not in inner), None)
    if quote is None:                              # both are used within: as it was, quoted anew (Python 3.12)
        quote = '"'
    pieces = re.split(r"(\{[^{}]*\}|\s+)", text) if parts else re.split(r"(\s+)", text)
    lines, line = [], ""
    room = WIDTH - column - 5
    for raw in filter(None, pieces):
        if parts and raw.startswith("{"):
            raw = parts[raw[1:-1]]
        else:
            raw = raw.replace("\\", "\\\\").replace(quote, "\\" + quote).replace("\n", "\\n").replace("\t", "\\t")
        if line and not raw.isspace() and len(line) + len(raw) > room and line.endswith(" "):
            lines.append(line)
            line = ""
        line += raw
    lines.append(line)
    out = [f"{'f' if any(p in x for p in parts.values()) else ''}{quote}{x}{quote}" for x in lines]
    if len(out) == 1:
        return out[0]
    body = ("\n" + " " * column).join(out)
    return body if "\n" in was else "(" + ("\n" + " " * (column + 1)).join(out) + ")"


def plan(name: str, edits: dict) -> tuple[dict[str, str], list[str], list[str]]:
    """(file → its new content, what was changed, what is refused)."""
    texts = {t.id: t for t in importlib.import_module(f"pages.{name}").texts()}
    by_file, said, refused = {}, [], []
    for ident, e in edits.items():
        if e["new"] is None:
            continue
        t = texts.get(ident)
        why = ("this text is no longer in the code" if t is None else
               "the program uses this text, too: change it by hand" if t.by_hand else problem(t.text, e["new"], t.parts))
        if not why and t.html and re.search(r"[\"'<>{}\\]", e["new"]):
            why = "quotes, < and > cannot stand here: change it by hand"
        if why:
            refused.append(f"{e['file']}: “{e['old']}” → “{e['new']}”: {why}")
            continue
        by_file.setdefault(t.file, []).append((t, e["new"]))
    out = {}
    for file, changes in by_file.items():
        code = (ROOT / file).read_text("utf-8").encode()
        for t, new in sorted(changes, key=lambda c: -c[0].span[0]):
            a, b = t.span
            column = len(code[code.rfind(b"\n", 0, a) + 1:a].decode())
            code = code[:a] + (new if t.html else literal(new, t.parts, column, code[a:b].decode())).encode() + code[b:]
            said.append(f"{file}:{t.line}\n    - {t.text}\n    + {new}")
        out[file] = code.decode()
        _check(file, changes, out[file])
    return out, said, refused


def _strings(code: str) -> list[str]:
    source = extract.Source("", code)
    inner = {id(x) for n in ast.walk(source.tree) if isinstance(n, ast.JoinedStr) for x in n.values}
    out = []
    for n in ast.walk(source.tree):
        if id(n) not in inner and (isinstance(n, ast.JoinedStr) or isinstance(n, ast.Constant) and isinstance(n.value, str)):
            out.append("".join(v.value if isinstance(v, ast.Constant) else "{" + ast.unparse(v.value) + "}" for v in n.values)
                       if isinstance(n, ast.JoinedStr) else n.value)
    return out


def _check(file: str, changes, code: str) -> None:
    """Read again: just these texts differ, and nothing else of the program."""
    def rest(source: str) -> str:
        class Blank(ast.NodeTransformer):
            def visit_JoinedStr(self, n):
                return ast.copy_location(ast.Constant("·"), n)

            def visit_Constant(self, n):
                return ast.copy_location(ast.Constant("·"), n) if isinstance(n.value, str) else n
        return ast.dump(Blank().visit(ast.parse(source)))
    old = (ROOT / file).read_text("utf-8")
    if rest(old) != rest(code):
        raise RuntimeError(f"{file}: more than the texts would change. Nothing was written.")
    before, after = _strings(old), _strings(code)
    if len(before) != len(after) or sum(a != b for a, b in zip(before, after)) > len(changes):
        raise RuntimeError(f"{file}: other texts would change, too. Nothing was written.")


def tests_with(old: str) -> list[str]:
    """Where a test looks for the old wording: its longest stretch without a changing part."""
    part = max(re.split(r"\{[^{}]*\}", old), key=len).strip()
    if len(part) < 4:
        return []
    return [f"{p.relative_to(ROOT)}:{n}" for p in sorted((ROOT / "tests").glob("*.py"))
            for n, line in enumerate(p.read_text("utf-8").splitlines(), 1) if part in line]


def left_over(edits: dict, done: dict, texts) -> dict:
    """The edits without those that are in the code now (``done``); a note stays, at the text as it reads now."""
    now, out = {(t.file, t.text): t.id for t in texts}, {}
    for ident, e in edits.items():
        if ident not in done or e["new"] is None or e["new"] != done[ident]["new"]:
            out[ident] = e
        elif e["note"]:
            out[now.get((e["file"], e["new"]), ident)] = e | {"new": None}
    return out


def main(name: str, write: bool) -> int:
    path = HERE / "edits" / f"{name}.json"
    edits = json.loads(path.read_text("utf-8"))
    files, said, refused = plan(name, edits)
    print("\n".join(said) or "Nothing to change.")
    if notes := [f"  “{e['old']}”: {e['note']}" for e in edits.values() if e["note"]]:
        print("\nNotes, to be done by hand:\n" + "\n".join(notes))
    if tests := {e["old"]: found for e in edits.values() if e["new"] is not None and (found := tests_with(e["old"]))}:
        print("\nTests with the old wording:\n" + "\n".join(f"  “{old}”: {', '.join(f)}" for old, f in tests.items()))
    if refused:
        print("\nRefused, so nothing is written:\n  " + "\n  ".join(refused))
        return 1
    if write:
        for file, code in files.items():
            (ROOT / file).write_text(code, "utf-8")
        # Read again: the page may have saved something meanwhile.
        left = left_over(json.loads(path.read_text("utf-8")), edits, importlib.import_module(f"pages.{name}").texts())
        new = path.with_suffix(".new")
        new.write_text(json.dumps(left, indent=1, ensure_ascii=False), "utf-8")
        new.replace(path)
        print(f"\nWritten: {', '.join(files)}\nThese edits are off the list; reload the page to edit in.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], "--write" in sys.argv))

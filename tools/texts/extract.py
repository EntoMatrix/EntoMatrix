"""The texts of a page, read from its Python files. What changes in a text is shown as ``{name}``."""
from __future__ import annotations

import ast
import functools
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Calls whose texts nobody sees.
_CODE_CALLS = {"classes", "props", "style", "on", "add_head_html", "run_javascript", "partition", "uses", "element", "icon",
               "bind_visibility_from", "getattr", "compile", "sub", "fullmatch", "set_main_option", "encode",
               "Piece", "_ready", "warning", "info", "NoDialog", "row", "on_move", "move_by_keys", "AssertionError", "decode",
               "split", "Config", "startswith", "endswith", "querySelector", "write_text", "read_text", "_CONFIG_PATH"}
_CODE_KEYWORDS = {"icon", "type", "encoding", "errors", "newline", "color", "backward", "min_width"}
_ROLES = {"label": "label", "button": "button", "boxed_button": "button", "menu_item": "button", "notify": "message",
          "_say": "message", "_tell": "message", "written": "message", "ValueError": "message", "OSError": "message",
          "FileNotFoundError": "message", "explain": "help", "form_section": "heading", "toggle": "choice",
          "checkbox": "choice", "input": "field", "select": "field", "set_text": "label", "tooltip": "tooltip",
          "ask_name": "heading", "read_as": "read aloud", "append": "label", "save_folder": "heading"}


@dataclass
class Text:
    id: str
    file: str
    line: int
    scope: str
    role: str
    text: str
    parts: dict[str, str]                      # {name}: its source, with the braces
    by_hand: bool = False                      # the program compares with it, too
    span: tuple[int, int] = (0, 0)             # in the file, in bytes
    html: bool = False                         # a piece of a longer HTML text


def _name(call: ast.Call) -> str:
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _const(node) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _part_name(e: ast.AST) -> str:
    """What stands for an expression in a text."""
    if isinstance(e, ast.Call):
        if _name(e) == "_n" and len(e.args) > 1 and _const(e.args[1]):
            return f"number of {e.args[1].value}s"
        if _name(e) == "len":
            return "number"
        if _name(e) == "size_text":
            return "size"
        if _name(e) == "join" and e.args:
            return _part_name(e.args[0])
        if not e.args and isinstance(e.func, ast.Attribute):
            return _part_name(e.func.value)
        for x in (*e.args, e.func):
            if (n := _part_name(x)) != "…":
                return n
    if isinstance(e, ast.IfExp) and _const(e.body) and _const(e.orelse):
        return f"{e.body.value}/{e.orelse.value}".strip()
    if isinstance(e, ast.NamedExpr):
        return e.target.id
    if isinstance(e, ast.Attribute):
        return {"LIST_NAME": "list file"}.get(e.attr, e.attr.replace("_", " ").strip())
    if isinstance(e, ast.Name):
        return {"n": "number", "e": "error", "exc": "error", "seen": "number"}.get(e.id, e.id.replace("_", " ").strip())
    if isinstance(e, ast.Subscript):
        return _part_name(e.value) if not _const(e.slice) else e.slice.value
    if isinstance(e, ast.BinOp):
        return _part_name(e.left)
    return "…"


def _read(node: ast.AST, source: "Source") -> tuple[str, dict[str, str]]:
    if isinstance(node, ast.Constant):
        return node.value, {}
    out, parts = "", {}
    for v in node.values:
        if isinstance(v, ast.Constant):
            if "{" in v.value or "}" in v.value:
                raise ValueError(f"A brace in a text, {source.file}:{v.lineno}")
            out += v.value
            continue
        base = name = _part_name(v.value)
        n = 1
        while name in parts:
            n += 1
            name = f"{base} {n}"
        parts[name] = source.segment(v)
        if not (parts[name].startswith("{") and parts[name].endswith("}")):
            raise ValueError(f"Not read as a changing part, {source.file}:{v.lineno}: {parts[name]}")
        out += "{" + name + "}"
    return out, parts


class Source:
    def __init__(self, file: str, text: str | None = None):
        self.file = file
        self.text = (ROOT / file).read_text("utf-8") if text is None else text
        self.tree = ast.parse(self.text)
        self._starts, self._bytes = [0], self.text.encode()
        for line in self._bytes.splitlines(keepends=True):
            self._starts.append(self._starts[-1] + len(line))

    def span(self, node) -> tuple[int, int]:
        """In bytes, as ``ast`` counts."""
        return (self._starts[node.lineno - 1] + node.col_offset, self._starts[node.end_lineno - 1] + node.end_col_offset)

    def segment(self, node) -> str:
        a, b = self.span(node)
        return self._bytes[a:b].decode()


def in_a_file(role: str) -> bool:
    return role.startswith(("in the file", "name of the"))


def when(config, t: Text) -> str | None:
    """When a text without a picture appears."""
    return getattr(config, "WHEN", {}).get(t.text) or ("Not on the page: " + t.role + "." if in_a_file(t.role) else None)


def _looks_like_text(s: str, changes: bool = False) -> bool:
    if changes:                                # "\0" where something is filled in
        return "<" not in s and not s.startswith("-") and bool(re.search(r"[A-Za-z]{3}", s) and re.search(r"\s", s))
    s = s.strip()
    if not re.search(r"[A-Za-z]{2}", s) or "<" in s or "{" in s or s.startswith(("--", "/", ".", "%", "http")):
        return False
    if re.fullmatch(r"[A-Z0-9_]+", s) and s != "CSV":
        return False
    return bool(re.search(r"\s", s) or s[0].isupper())


def _role(chain: list[ast.AST], node: ast.AST) -> str | None:
    """How it is shown; None: not at all. ``chain``: from the file down to the node's parent."""
    below, role = node, None
    for up in reversed(chain):
        if isinstance(up, ast.keyword):
            if up.arg in _CODE_KEYWORDS:
                return None
            role = role or {"placeholder": "placeholder", "help": "help", "title": "heading", "save_label": "button",
                            "save_hint": "label", "default_hint": "tooltip"}.get(up.arg)
        elif isinstance(up, ast.Compare) or isinstance(up, ast.Subscript) and below is up.slice:
            return None
        elif isinstance(up, ast.arguments):
            return None
        elif isinstance(up, ast.Call) and below is not up.func:
            if _name(up) in _CODE_CALLS:
                return None
            role = role or _ROLES.get(_name(up))
        elif isinstance(up, (ast.FunctionDef, ast.AsyncFunctionDef)):
            break
        below = up
    return role or "label"


def texts(files, *, also=(), skip=(), roles=None, only=None, keys=(), hand=()) -> list[Text]:
    """``also``: (file, text) that do not look like texts but are. ``skip``: the texts, or the names of constants
    or functions, that nobody sees. ``roles``: a constant's name → how its texts are shown. ``only``: file → the
    beginnings of the texts taken from it. ``keys``: the dicts whose keys are
    read by the user. ``hand``: texts the program uses as a key in a way not seen here."""
    also, skip, roles, out, seen = set(also), set(skip), roles or {}, [], {}
    found_also, found_skip = set(), set()
    for file in files:
        source = Source(file)

        def walk(node, chain, scope):
            if isinstance(node, (ast.Constant, ast.JoinedStr)):
                if isinstance(node, ast.Constant) and not isinstance(node.value, str):
                    return
                if isinstance(chain[-1], ast.Expr):         # a docstring
                    return
                plain = node.value if isinstance(node, ast.Constant) else "".join(
                    v.value if isinstance(v, ast.Constant) else "\0" for v in node.values)
                wanted = (file, plain) in also
                if isinstance(chain[-1], ast.Dict) and node in chain[-1].keys and scope not in keys:
                    return
                if "</" in plain and _role(chain, node) is not None:
                    _html(node, source, scope, out, seen)
                    return
                if not wanted and not _looks_like_text(plain, isinstance(node, ast.JoinedStr)):
                    return
                role = _role(chain, node)
                if wanted:
                    found_also.add((file, plain))
                    if isinstance(chain[-1], ast.Subscript) and plain in keys:
                        role = "label"
                if role is None:
                    return
                text, parts = _read(node, source)
                if hit := {text, *scope.split(".")} & skip:
                    found_skip.update(hit)
                    return
                if only and file in only and not text.startswith(tuple(only[file])):
                    return
                key = f"{file}|{scope}|{text}"
                seen[key] = seen.get(key, 0) + 1
                ident = hashlib.sha1(f"{key}|{seen[key]}".encode()).hexdigest()[:10]
                role = next((roles[s] for s in scope.split(".") if s in roles), role)
                out.append(Text(ident, file, node.lineno, scope, role, text, parts, span=source.span(node)))
                return
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                scope = f"{scope}.{node.name}".strip(".")
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and not scope:
                target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                scope = target.id if isinstance(target, ast.Name) else scope
            for child in ast.iter_child_nodes(node):
                walk(child, [*chain, node], scope)
        walk(source.tree, [], "")
    if missing := (also - found_also) | {("skip", s) for s in skip - found_skip}:
        raise ValueError(f"No longer in the code: {sorted(missing)}")
    _mark_by_hand([t for t in out if t.scope in keys], set(hand))
    return out


def _html(node, source: "Source", scope: str, out: list[Text], seen: dict) -> None:
    """What is read in a piece of HTML: the text between two tags and ``title``."""
    start, segment = source.span(node)[0], source.segment(node)
    for m in re.finditer(r'title="([^"{}<>]+)"|>([^"\'{}<>]+)<', segment):
        at = 1 if m[1] else 2
        if not _looks_like_text(m[at]):
            continue
        key = f"{source.file}|{scope}|html|{m[at]}"
        seen[key] = seen.get(key, 0) + 1
        a = start + len(segment[:m.start(at)].encode())
        out.append(Text(hashlib.sha1(f"{key}|{seen[key]}".encode()).hexdigest()[:10], source.file, node.lineno, scope,
                        "tooltip" if m[1] else "label", m[at], {}, span=(a, a + len(m[at].encode())), html=True))


@functools.cache
def _compared() -> frozenset[str]:
    """Every text the app compares with or uses as a key."""
    used = set()
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            inside = [node.slice] if isinstance(node, ast.Subscript) else (
                [node.left, *node.comparators] if isinstance(node, ast.Compare) else [])
            for x in inside:
                if _const(x):
                    used.add(x.value)
    return frozenset(used)


def _mark_by_hand(found: list[Text], hand: set[str]) -> None:
    """A text the program also uses as a key or compares with: changing one place would break the other."""
    used = _compared() | hand
    for t in found:
        t.by_hand = t.text in used and not t.parts

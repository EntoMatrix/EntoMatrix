"""The graph of the TaxonWorks page: how many specimens are where, and which ones to look at.

    specimens -> {Not eligible -> {Leaked}, Eligible -> {Not uploaded, Uploaded ->
                                                {Synced, Diverged, Not fully checked}}}

Pure function of its inputs. Every box has the same size whatever its number: drawn to scale, a
single leaked specimen, the most urgent thing here, would be a sliver. A box with nothing in it is
left out, and before a check the unknown ones are not drawn as 0. A result (something is done, or
to be done) is filled with its colour; the steps before it are only tinted. A box carries ``data-box``, its key; "Uploaded" only groups and has none.
"""
from __future__ import annotations

W, H = 164, 50
_X = (1, 247, 493, 739)
_GAP = 10
WIDTH = _X[3] + W + 1

# --c: the colour of a box, its number, its icon and the line to it. --s: the fill of a result, dark
# enough for white text in both themes.
CSS = """<style>
.fl-svg { display:block; width:100%; max-width:960px; font-family:inherit;
          --ok:var(--tp-success); --up:var(--tp-borrowed); --off:var(--tp-base-soft); --c:var(--off); }
.fl-svg .fl-elig { --c:var(--tp-secondary); } .fl-svg .fl-up { --c:var(--up); }
.fl-svg .fl-new { --c:var(--tp-secondary); --s:var(--tp-fill-info); } .fl-svg .fl-ok { --c:var(--ok); --s:var(--tp-fill-success); }
.fl-svg .fl-todo { --c:var(--tp-warning); --s:var(--tp-fill-warning); } .fl-svg .fl-bad { --c:var(--tp-danger); --s:var(--tp-fill-danger); }
.fl-svg rect { fill:color-mix(in srgb, var(--c) 15%, var(--tp-base-foreground));
               stroke:color-mix(in srgb, var(--c) 60%, transparent); stroke-width:1; }
.fl-svg path { fill:none; stroke:var(--c); stroke-width:2.5; opacity:.75; }
.fl-n { font-size:18px; font-weight:650; fill:var(--c); }
.fl-l { font-size:12px; fill:var(--tp-base-content); }
.fl-svg .fl-i { font-family:'Material Icons'; font-size:20px; font-feature-settings:'liga'; fill:var(--c); }
.fl-svg [data-box=total] .fl-n { fill:var(--tp-base-content); }
.fl-svg .fl-result rect { fill:var(--s); stroke:var(--s); }
.fl-svg .fl-result text { fill:var(--tp-on-fill); }
.fl-svg [data-box] { cursor:pointer; outline:none; }
.fl-svg [data-box]:hover rect, .fl-svg [data-box]:focus-visible rect { stroke:var(--tp-base-content); }
.fl-svg .fl-on rect { stroke:var(--tp-base-content); stroke-width:2.5; }
.fl-svg .fl-check rect { fill:var(--tp-secondary); stroke:none; filter:drop-shadow(0 1px 3px var(--tp-shadow)); }
.fl-svg .fl-check:hover rect { fill:var(--tp-secondary-hover); }
.fl-svg .fl-check .fl-n { fill:var(--tp-on-fill); }
</style>"""

LABEL = {"total": "collection objects", "not_eligible": "Not eligible", "eligible": "Eligible",
         "leaked": "Leaked", "not_uploaded": "Not uploaded", "uploaded": "Uploaded",
         "synced": "Synced", "diverged": "Diverged", "not_fully_checked": "Not fully checked"}
_LOOK = {"not_eligible": ("", "block"), "eligible": ("fl-elig", "thumb_up_off_alt"),
         "uploaded": ("fl-up", "cloud_done"),
         "leaked": ("fl-result fl-bad", "lock_open"), "not_uploaded": ("fl-result fl-new", "cloud_upload"),
         "synced": ("fl-result fl-ok", "check_circle"), "diverged": ("fl-result fl-todo", "error_outline"),
         "not_fully_checked": ("fl-result fl-todo", "hourglass_empty")}


def _node(col: int, y: float, key: str, n: int, on: bool) -> str:
    look, icon = _LOOK.get(key, ("", ""))
    x, label = _X[col], "collection object" if key == "total" and n == 1 else LABEL[key]
    click = "" if key == "uploaded" else f' data-box="{key}" role="button" tabindex="0"'
    return (f'<g class="{look}{" fl-on" if on else ""}"{click}>'
            f'<rect x="{x}" y="{y:g}" width="{W}" height="{H}" rx="9"/>'
            f'<text class="fl-n" x="{x + 14}" y="{y + 23:g}">{n}</text>'
            f'<text class="fl-l" x="{x + 14}" y="{y + 40:g}">{label}</text>'
            + (f'<text class="fl-i" x="{x + W - 32}" y="{y + 35:g}" aria-hidden="true">{icon}</text>' if icon else "")
            + "</g>")


def _link(col: int, y0: float, y1: float, look: str = "") -> str:
    a, b = _X[col] + W, _X[col + 1]
    m, y0, y1 = (a + b) / 2, y0 + H / 2, y1 + H / 2
    return f'<path class="{look}" d="M{a} {y0:g}C{m:g} {y0:g} {m:g} {y1:g} {b} {y1:g}"/>'


def _around(y: float, n: int) -> list[float]:
    """The tops of ``n`` boxes in the next column, centred on the box at ``y``."""
    step = H + _GAP
    return [y + (i - (n - 1) / 2) * step for i in range(n)]


def flow_svg(counts: dict[str, int], *, selected: str | None = None, checked: bool = True) -> str:
    """``counts`` by the keys of ``LABEL``; "uploaded" is the sum of its three."""
    c = {k: counts.get(k, 0) for k in LABEL}
    c["uploaded"] = c["synced"] + c["diverged"] + c["not_fully_checked"]
    if not c["total"]:
        return ""
    if not checked:
        for k in ("leaked", "not_uploaded", "uploaded", "synced", "diverged", "not_fully_checked"):
            c[k] = 0
    third = [k for k in ("not_uploaded", "uploaded") if c[k]]
    last = [k for k in ("synced", "diverged", "not_fully_checked") if c[k]]
    pos: dict[str, tuple[int, float]] = {}
    second = [k for k in ("not_eligible", "eligible") if c[k]]
    pos["eligible"] = (1, 0.0)
    pos.update({k: (2, y) for k, y in zip(third, _around(0, len(third)))})
    if "uploaded" in pos:
        pos.update({k: (3, y) for k, y in zip(last, _around(pos["uploaded"][1], len(last)))})
    if c["not_eligible"]:
        # Above all that hangs on "Eligible" in its own column and the next.
        top = min(y for k, (col, y) in pos.items() if col <= (2 if c["leaked"] else 1))
        pos["not_eligible"] = (1, top - H - 2 * _GAP - (30 if not c["leaked"] and len(third) > 1 else 0))
        if c["leaked"]:
            pos["leaked"] = (2, pos["not_eligible"][1])
    if not c["eligible"]:
        del pos["eligible"]
    pos["total"] = (0, sum(pos[k][1] for k in second) / len(second) if second else 0.0)
    parent = {"not_eligible": "total", "eligible": "total", "leaked": "not_eligible",
              "not_uploaded": "eligible", "uploaded": "eligible", "synced": "uploaded",
              "diverged": "uploaded", "not_fully_checked": "uploaded"}
    links = [_link(pos[parent[k]][0], pos[parent[k]][1], y, _LOOK.get(k, ("",))[0])
             for k, (_, y) in pos.items() if k in parent and parent[k] in pos]
    nodes = [_node(col, y, k, c[k], k == selected) for k, (col, y) in pos.items()]
    if not checked:
        # Also when nothing is eligible: what is on TaxonWorks although it should not be.
        src = "eligible" if c["eligible"] else second[0] if second else "total"
        col, y = pos[src]
        links.append(_link(col, y, y, "fl-elig"))
        x = _X[col + 1]
        nodes.append(f'<g class="fl-check" data-box="check" role="button" tabindex="0">'
                     f'<rect x="{x}" y="{y:g}" width="{W}" height="{H}" rx="9"/>'
                     f'<text class="fl-n" style="font-size:15px" x="{x + W / 2:g}" y="{y + 30:g}" '
                     f'text-anchor="middle">Check now</text></g>')
    ys = [y for _, y in pos.values()]
    top, height = min(ys) - 2, max(ys) - min(ys) + H + 4
    return (f'<svg class="fl-svg" viewBox="0 {top:g} {WIDTH} {height:g}" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(links + nodes)}</svg>')

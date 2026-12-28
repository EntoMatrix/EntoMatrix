"""The app's colours, defined once. Everywhere else a colour is one of the names below
(`var(--tp-…)`); `tests/test_theme.py` refuses a colour written anywhere else.

A theme is one entry of THEMES and gives every name a value. The class on <html> chooses it: none
is light, `dark` is dark. For another theme add an entry with a class of its own and offer it in
the switch in main.py; one with dark surfaces needs the class `dark` as well, which Quasar's own
dark rules and the map tiles go by. See docs/design.md "Themes and colours".

Used by the page itself (main.py) and by the stand-alone start-up splash
(`boot_screen.splash_document`). The base palette is TaxonPages'.
"""

_LIGHT = {
    # ── surfaces ── light has no black and no white: dark grey text on softened surfaces
    "base-background": "rgb(236,239,244)",      # the page behind the cards
    "base-foreground": "rgb(248,249,251)",      # cards, fields, menus, windows
    "base-muted": "rgb(220,226,235)",           # thin lines in lists, the empty part of a bar
    "base-border": "rgb(196,205,217)",
    "section": "rgb(236,239,244)",              # a framed section, a tile, a box inside a card
    "section-border": "rgb(196,205,217)",
    "control-border": "rgb(196,205,217)",       # the outline of a button
    "field-border": "rgba(0,0,0,.24)",          # as Quasar's own fields
    "field-border-hover": "rgba(0,0,0,.38)",
    "shadow": "rgba(0,0,0,.12)",
    "desk": "#e9e9ec",                          # behind the sheet of labels, which is paper
    # ── text ── soft is meant to be READ (>= 4.5:1), faint is meant to recede (about 2.5:1)
    "heading": "rgb(55,65,81)",                 # never blue: that is what can be clicked
    "base-content": "rgb(55,65,81)",
    "base-lighter": "rgb(55,65,81)",
    "base-soft": "rgb(98,105,119)",
    "base-faint": "rgb(148,155,167)",
    # ── blue: can be clicked, is chosen ──
    "secondary": "rgb(3,105,161)",
    "secondary-hover": "#075985",
    "link": "rgb(42,108,171)",                  # Quasar's flat buttons (--q-primary)
    "hover": "rgba(3,105,161,.08)",             # a row under the mouse
    "tint": "rgba(3,105,161,.12)",              # behind a small blue badge
    "chosen": "rgb(219,234,254)",               # the entry of a list Enter would take
    # ── what a state means ──
    "danger": "rgb(198,40,40)",                 # required, wrong
    "warning": "rgb(172,78,8)",                 # recommended, to check
    "success": "rgb(4,120,87)",                 # done, added
    "leaf": "rgb(22,163,74)",                   # biological associations
    "lent": "#7c3aed",
    "borrowed": "#0f766e",
    "mark": "#fde68a",                          # the part of a name that was searched
    "mark-content": "rgb(55,65,81)",
    # ── filled with a colour: the text on them is on-fill, in every theme ──
    "on-fill": "#fff",
    "fill-danger": "rgb(185,28,28)",
    "fill-warning": "rgb(180,83,9)",
    "fill-success": "rgb(4,120,87)",
    "fill-info": "rgb(3,105,161)",
    "mode-standard": "rgb(3,105,161)",          # the modes of Digitize
    "mode-mounting": "rgb(180,83,9)",
    "mode-visiting": "rgb(15,118,110)",
    "mode-observation": "rgb(109,40,217)",
    # ── groups on a map and its legend: on the tiles, not on a surface of the app ──
    "map-check": "#f0a020",               # an orange that stands apart from the red of danger
    "map-excluded": "#8a8a8a",
    # ── the bar at the top ──
    "header": "rgb(82,82,91)",
    "header-content": "rgb(255,255,255)",
    "header-soft": "rgb(156,163,175)",
    "header-link": "#5898d4",
    # ── the start screen ──
    "rain": "#15803d",
    "rain-bright": "#14532d",
    "rain-ring": "#22c55e",
    "badge": "#000",
    "badge-rim": "#14532d",
    # ── charts ──
    "chart-1": "#0369a1", "chart-2": "#ea7317", "chart-3": "#059669", "chart-4": "#be185d",
    "chart-5": "#6d28d9", "chart-6": "#b45309", "chart-7": "#0e7490", "chart-8": "#4d7c0f",
    "chart-text": "#334155",
    "chart-axis": "#475569",
    "chart-line": "rgba(0,0,0,.15)",
    "chart-grid": "rgba(0,0,0,.06)",
}

# What is not named here is as in light: the fills, the groups on a map.
_DARK = _LIGHT | {
    "base-background": "rgb(23,23,23)",         # only the page: nothing that holds text is black
    "base-foreground": "rgb(38,38,38)",
    "base-muted": "rgb(64,64,64)",             # also seen on a section
    "base-border": "rgb(55,55,55)",
    "section": "rgb(48,48,48)",
    "section-border": "rgb(66,66,66)",
    "control-border": "rgb(86,86,86)",
    "field-border": "rgba(255,255,255,.24)",
    "field-border-hover": "rgba(255,255,255,.38)",
    "shadow": "rgba(0,0,0,.4)",
    "desk": "#3a3a3f",
    "heading": "rgb(255,255,255)",
    "base-content": "rgb(255,255,255)",
    "base-lighter": "rgb(220,220,220)",
    "base-soft": "rgb(200,200,200)",
    "base-faint": "rgb(200,200,200)",
    "secondary": "rgb(14,165,233)",
    "secondary-hover": "#0284c7",
    "link": "#5898d4",
    "hover": "rgba(56,189,248,.11)",
    "tint": "rgba(14,165,233,.15)",
    "chosen": "rgb(30,41,59)",
    "danger": "rgb(248,113,113)",
    "warning": "rgb(245,158,11)",
    "success": "rgb(74,222,128)",
    "lent": "#c4b5fd",
    "borrowed": "#5eead4",
    "mark": "#854d0e",
    "mark-content": "#fff",
    "header": "rgb(23,23,23)",
    "rain": "#22c55e",
    "rain-bright": "#dcfce7",
    "chart-1": "#38bdf8", "chart-2": "#fb923c", "chart-3": "#34d399", "chart-4": "#f472b6",
    "chart-5": "#a78bfa", "chart-6": "#fbbf24", "chart-7": "#22d3ee", "chart-8": "#a3e635",
    "chart-text": "#cbd5e1",
    "chart-axis": "#94a3b8",
    "chart-line": "rgba(255,255,255,.16)",
    "chart-grid": "rgba(255,255,255,.08)",
}

THEMES = {":root": _LIGHT, ".dark": _DARK}      # by the selector that chooses it


def _rule(selector: str, values: dict[str, str]) -> str:
    return selector + " {\n" + "".join(f"  --tp-{k}: {v};\n" for k, v in values.items()) + "}\n"


CSS = "\n" + "".join(_rule(*theme) for theme in THEMES.items()) + """
/* Quasar's names for colours. NiceGUI sets its blue on the element itself, hence !important. */
:root, body {
  --q-primary: var(--tp-link) !important;
  --q-secondary: var(--tp-secondary) !important;
  --q-positive: var(--tp-fill-success) !important;
  --q-negative: var(--tp-fill-danger) !important;
  --q-warning: var(--tp-fill-warning) !important;
  --q-dark: var(--tp-base-foreground) !important;
  --q-dark-page: var(--tp-base-background) !important;
}
.text-negative { color: var(--tp-danger) !important; }
.text-positive { color: var(--tp-success) !important; }
.q-notification.text-dark { color: var(--tp-on-fill) !important; }     /* a warning at the bottom */
.text-warning { color: var(--tp-warning) !important; }
.text-grey, .text-grey-6, .text-grey-7 { color: var(--tp-base-soft) !important; }
"""

# Puts the theme on <html> before anything is drawn: the one chosen in the header, else the system's.
CHOOSE_JS = """<script>
(function () {
  var s = localStorage.getItem('tp-theme'), system = window.matchMedia('(prefers-color-scheme: dark)');
  if (s === 'dark' || (s === null && system.matches)) document.documentElement.classList.add('dark');
  system.addEventListener('change', function (e) {
    if (!localStorage.getItem('tp-theme')) document.documentElement.classList.toggle('dark', e.matches);
  });
})();
</script>"""

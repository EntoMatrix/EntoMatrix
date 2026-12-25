"""Date parsing and normalisation for Darwin Core date fields.

Accepted, all normalised to ISO 8601 (YYYY, YYYY-MM, or YYYY-MM-DD):
    ISO         : YYYY, YYYY-MM, YYYY-MM-DD
    Year first  : YYYY/MM/DD, YYYY.MM.DD, YYYY MM DD   (year first is always year-month-day)
    European    : DD.MM.YYYY, MM.YYYY            (dot-separated; NOT US MM/DD)
    Spelled     : "10. Juni 2026", "June 2026"  (English + German month names, day-first, #95)
    US/spelled  : "Aug 11, 2026", "August 11 2026" (month-first, comma optional; the
                  iNaturalist copy-paste format, #174)
    Roman month : "10.IV.2020", "IV.2020"       (I–XII, the entomological convention)
    Any order   : 4-digit year + month as a word or Roman numeral + 1–2 digit day, with any
                  separators or none: "2020-IV-10", "IV/10/2020", "10IV2020". Each part can
                  only be one thing, so there is nothing to guess.

Intervals (ISO 8601 `<date>/<date>`) are accepted when allow_interval=True — eventDate,
dateIdentified, and life-stage dates.

Deliberately refused, never guessed (a loud error, so the caller can reject the row —
CLAUDE.md §2): 2-digit years (`10.06.20` — ambiguous century), slash-separated day/month
(`03/04/2020` — DD/MM vs MM/DD is unknowable), impossible dates. Day/month order is assumed
**European DD.MM** to match the data; the importer preserves the raw string in
verbatimEventDate so a misread is always auditable.
"""
from __future__ import annotations

import re
from datetime import date as _date, datetime as _datetime

_ISO_YEAR       = re.compile(r'^\d{4}$')
_ISO_YEAR_MONTH = re.compile(r'^\d{4}-\d{1,2}$')
_ISO_FULL       = re.compile(r'^\d{4}-\d{1,2}-\d{1,2}$')
_EU_FULL        = re.compile(r'^(\d{1,2})\.(\d{1,2})\.(\d{4})$')   # DD.MM.YYYY
_EU_MONTH_YEAR  = re.compile(r'^(\d{1,2})\.(\d{4})$')              # MM.YYYY
_YEAR_FIRST     = re.compile(r'(\d{4})([/.])(\d{1,2})\2(\d{1,2})')    # YYYY/MM/DD, YYYY.MM.DD
_SPACE_FULL     = re.compile(r'^(\d{4})\s+(\d{1,2})\s+(\d{1,2})$') # YYYY MM DD

# Month names, English + German, full and common abbreviations (#95). Values are the month
# number. German full forms for months whose name differs from English; the shared ones
# (April, August, September, November) are covered by the English entries.
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    "januar": 1, "februar": 2, "märz": 3, "maerz": 3, "mai": 5, "juni": 6, "juli": 7,
    "oktober": 10, "dezember": 12,
    "mär": 3, "okt": 10, "dez": 12,
    # Roman-numeral months, the entomological label convention: "10.IV.2020" = 10 Apr 2020.
    # Matched case-insensitively; no roman value collides with a word abbreviation above.
    "i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6,
    "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12,
}

# `[DD sep] MonthName sep YYYY` — dots and/or spaces as separators: "10.Juni.2026",
# "10. Juni 2026", "Juni 2026", "10 June 2026", "June 2026". A purely numeric string never
# matches (the month group requires letters), so existing formats are untouched.
_MONTH_NAME_DATE = re.compile(
    r'^(?:(\d{1,2})[.\s]+)?([A-Za-zäöüÄÖÜ]+)\.?[.\s]+(\d{4})$'
)

_TOKENS = re.compile(r'\d+|[A-Za-zäöüÄÖÜ]+')
_ONLY_SEPARATORS = re.compile(r'[\s.,/_\-–—]*')


def _unambiguous_parts(raw: str) -> str | None:
    """``D.M.YYYY`` when *raw* is exactly a 4-digit year, a lettered month and a 1–2 digit day,
    in any order; else None. An impossible day (31.VI) is left for the caller to report.

    A dash or slash at either end is not a separator but half a range ("10.IV.2020/"), which
    must stay an error (#69) and not lose its open end."""
    if re.search(r'^[\s.,]*[/_\-–—]|[/_\-–—][\s.,]*$', raw):
        return None
    if not _ONLY_SEPARATORS.fullmatch(_TOKENS.sub("", raw)):
        return None
    tokens = _TOKENS.findall(raw)
    if len(tokens) != 3:
        return None
    years = [t for t in tokens if t.isdigit() and len(t) == 4]
    days = [t for t in tokens if t.isdigit() and len(t) <= 2]
    months = [_MONTHS[t.lower()] for t in tokens if t.lower() in _MONTHS]
    if not (len(years) == len(days) == len(months) == 1):
        return None
    return f"{days[0]}.{months[0]}.{years[0]}"


def _normalise_year_first(raw: str) -> str:
    """``YYYY/MM/DD`` (or dots) → ``YYYY-MM-DD``, alone or as the start of an interval (an end
    is reached through the caller's split at the first "/").

    As a start, the other end must be a complete date too: "2020/1/2/2021" could be
    2020/1/2 to 2021 or 2020 to 1/2/2021, so it stays as it is and is refused.
    """
    def iso(m: re.Match) -> str:
        return f"{m[1]}-{m[3]}-{m[4]}"

    def complete(part: str) -> bool:
        return len(parse_dwc_date(part)[0]) == 10

    if m := _YEAR_FIRST.fullmatch(raw):
        return iso(m)
    if (m := re.match(_YEAR_FIRST.pattern + r"\s*/\s*(.+)$", raw)) and complete(m[5]):
        return f"{iso(m)}/{m[5]}"
    return raw


def _normalise_month_name(raw: str) -> str:
    """Rewrite a spelled-out month into the numeric form the parser already handles.

    "10. Juni 2026" -> "10.6.2026" (then DD.MM.YYYY), "Juni 2026" -> "6.2026" (then MM.YYYY),
    "Aug 11, 2026" -> "11.8.2026" (then DD.MM.YYYY). Returns *raw* unchanged when there is no
    month name or the word is not a known month, so the caller's existing branches (and their
    error messages) still apply.
    """
    if (parts := _unambiguous_parts(raw)) is not None:
        return parts

    m = _MONTH_NAME_DATE.match(raw)
    if m:
        day, word, year = m.group(1), m.group(2).lower(), m.group(3)
        num = _MONTHS.get(word)
        if num is None:
            return raw
        return f"{day}.{num}.{year}" if day else f"{num}.{year}"

    return raw


def _check_future(normalised: str) -> str | None:
    """Return an error string if *normalised* ISO date is in the future, else None."""
    today = _datetime.today().date()
    year = int(normalised[:4])
    if year > today.year:
        return f"Date {normalised!r} is in the future."
    if year == today.year and len(normalised) >= 7:
        month = int(normalised[5:7])
        if month > today.month:
            return f"Date {normalised!r} is in the future."
        if month == today.month and len(normalised) == 10:
            day = int(normalised[8:10])
            if day > today.day:
                return f"Date {normalised!r} is in the future."
    return None


_RANGE_SEP = re.compile(r'\s*[-–—]\s*')


def _expand_abbreviated_range(raw: str) -> str | None:
    """Rewrite an abbreviated range into a full ISO interval, or None if it is not one.

    On a label the parts both ends share are written once, at the right-hand end — so the
    left end is missing them and cannot be parsed alone:

        28.-30.08.2023      → 28.08.2023/30.08.2023     (day range; month+year shared)
        19.5.-5.6.2019      → 19.5.2019/5.6.2019        (day+month range; year shared)
        16.V-23.9.2006      → 16.V.2006/23.9.2006       (roman month, ditto)
        9.-10.2019          → 9.2019/10.2019            (month range; year shared)
        2015-2016           → 2015/2016                 (year range)

    The **right end anchors the left**: it is parsed first with the ordinary rules, and its
    granularity says what the left end's tokens mean (a lone `28` beside a full date is a
    day; beside a `YYYY-MM` it is a month). Anything that does not fit — an unanchorable
    right end, a token count the right end cannot explain — returns None, so the caller
    reports the ordinary "not a recognised date format" rather than inventing a reading.
    Nothing here guesses a *value*; it only restores parts the writer omitted as given.
    """
    parts = _RANGE_SEP.split(raw)
    if len(parts) != 2:
        return None
    left, right = parts[0].strip().rstrip("."), parts[1].strip()
    if not left or not right:
        return None

    # Year first: nothing shared stands at its end, so a left end without a year means nothing.
    if re.match(r'\d{4}\D', right) and not re.search(r'\d{4}', left):
        return None

    iso_right, err = parse_dwc_date(right)
    if err:
        return None

    if _unambiguous_parts(left) is not None:      # both ends complete → nothing to share
        return f"{left}/{right}"

    tokens = [t for t in left.split(".") if t]
    y, m = iso_right[:4], iso_right[5:7]

    if len(iso_right) == 10:                      # right is a full date: YYYY-MM-DD
        if len(tokens) == 1:                      # day only        → share month + year
            return f"{tokens[0]}.{m}.{y}/{right}"
        if len(tokens) == 2:                      # day.month       → share year
            return f"{tokens[0]}.{tokens[1]}.{y}/{right}"
        return None
    if len(iso_right) == 7:                       # right is YYYY-MM
        if len(tokens) == 1:                      # month only      → share year
            return f"{tokens[0]}.{y}/{right}"
        return None
    if len(iso_right) == 4:                       # right is a bare year
        if len(tokens) == 1 and _ISO_YEAR.match(tokens[0]):
            return f"{tokens[0]}/{right}"
        return None
    return None


def parse_dwc_date(
    raw: str,
    *,
    allow_interval: bool = False,
    no_future: bool = False,
) -> tuple[str, str | None]:
    """Parse *raw* and return ``(normalised_iso, error)``.

    *normalised_iso* — ISO 8601 string to store; empty string on failure.
    *error*          — None on success, human-readable message on failure.

    Accepted input:
      ISO 8601  : YYYY, YYYY-MM, YYYY-MM-DD  (zero-padding normalised)
      Year first: YYYY/MM/DD, YYYY.MM.DD, YYYY MM DD → YYYY-MM-DD
      European  : DD.MM.YYYY, D.M.YYYY  → YYYY-MM-DD
                  MM.YYYY               → YYYY-MM
      Interval  : <date>/<date>  (when allow_interval=True; eventDate only)

    no_future=True rejects dates that lie after today (dateIdentified fields).
    """
    raw = raw.strip()
    if not raw:
        return ("", None)

    # Year-first dates to YYYY-MM-DD, before "/" is read as an interval separator below.
    raw = _normalise_year_first(raw)

    # Normalize YYYY MM DD (space-separated) to YYYY-MM-DD before further checks.
    m = _SPACE_FULL.match(raw)
    if m:
        raw = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"

    # Spelled-out months (#95): rewrite to the numeric form handled below. A no-op on a
    # numeric string, and on an interval "a/b" (each side is rewritten in the recursion).
    raw = _normalise_month_name(raw)

    if "/" in raw:
        if not allow_interval:
            return ("", "Date ranges are not allowed here — use a single date.")
        parts = raw.split("/", 1)
        if not parts[0].strip() or not parts[1].strip():
            # An open-ended range (one side blank) is not a valid ISO 8601
            # interval — refuse it rather than storing a malformed "start/" (#69).
            return ("", "A date range needs both a start and an end "
                        "(e.g. 2024-06-15/2024-06-20).")
        left,  l_err = parse_dwc_date(parts[0].strip(), no_future=no_future)
        right, r_err = parse_dwc_date(parts[1].strip(), no_future=no_future)
        if l_err:
            return ("", f"Interval start: {l_err}")
        if r_err:
            return ("", f"Interval end: {r_err}")
        if left and right and left > right:
            return ("", f"Interval start ({left}) is after end ({right}).")
        return (f"{left}/{right}", None)

    if _ISO_YEAR.match(raw):
        if no_future and (err := _check_future(raw)):
            return ("", err)
        return (raw, None)

    if _ISO_YEAR_MONTH.match(raw):
        y, m = raw.split("-")
        if not (1 <= int(m) <= 12):
            return ("", f"Month {m} out of range (1–12).")
        normalised = f"{y}-{int(m):02d}"
        if no_future and (err := _check_future(normalised)):
            return ("", err)
        return (normalised, None)

    if _ISO_FULL.match(raw):
        p = raw.split("-")
        y, m, d = int(p[0]), int(p[1]), int(p[2])
        try:
            _date(y, m, d)
        except ValueError as exc:
            return ("", str(exc) + ".")
        normalised = f"{y:04d}-{m:02d}-{d:02d}"
        if no_future and (err := _check_future(normalised)):
            return ("", err)
        return (normalised, None)

    match = _EU_FULL.match(raw)
    if match:
        d, m, y = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            _date(y, m, d)
        except ValueError as exc:
            return ("", str(exc) + ".")
        normalised = f"{y:04d}-{m:02d}-{d:02d}"
        if no_future and (err := _check_future(normalised)):
            return ("", err)
        return (normalised, None)

    match = _EU_MONTH_YEAR.match(raw)
    if match:
        m, y = int(match.group(1)), int(match.group(2))
        if not (1 <= m <= 12):
            return ("", f"Month {m} out of range (1–12).")
        normalised = f"{y:04d}-{m:02d}"
        if no_future and (err := _check_future(normalised)):
            return ("", err)
        return (normalised, None)

    # Abbreviated range, the label convention: the parts the two ends share are written
    # once, on the right ("28.-30.08.2023"). Tried last, so every unabbreviated format
    # above keeps its own error message.
    if (expanded := _expand_abbreviated_range(raw)) is not None:
        if not allow_interval:
            return ("", "Date ranges are not allowed here — use a single date.")
        return parse_dwc_date(expanded, allow_interval=True, no_future=no_future)

    return ("", f"{raw!r} is not a recognised date format. Use YYYY-MM-DD.")


def day_span(value: str | None) -> "tuple[str, str] | None":
    """First and last day a stored ISO date covers: "2024-06" → ("2024-06-01", "2024-06-30"),
    "a/b" → from the first day of a to the last of b. None if it cannot be read."""
    ends = (value or "").strip().split("/")
    if len(ends) > 2:
        return None
    first, last = _days(ends[0]), _days(ends[-1])
    if not first or not last or first[0] > last[1]:
        return None
    return first[0], last[1]


def _days(part: str) -> "tuple[str, str] | None":
    import calendar
    m = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2})(?:T.*)?)?)?", part.strip())
    if not m:
        return None
    year, month, day = int(m[1]), int(m[2] or 0), int(m[3] or 0)
    try:
        first = _date(year, month or 1, day or 1)
        last = _date(year, month or 12, day or calendar.monthrange(year, month or 12)[1])
    except ValueError:
        return None
    return first.isoformat(), last.isoformat()

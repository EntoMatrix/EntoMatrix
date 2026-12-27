"""Is there a newer EntoMatrix? Asks GitHub, once a day at most by itself or on the button of Overview.

`GET /repos/<repo>/releases/latest` (docs.github.com/en/rest/releases/releases#get-the-latest-release):
no login; drafts and pre-releases are left out there. Nothing about the user or the collection is sent.
The app only tells and links to the page: it downloads and installs nothing by itself.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import httpx

from app import config, paths
from app.services.geocoding import USER_AGENT

PROJECT = "https://github.com/EntoMatrix/EntoMatrix"
_API = "https://api.github.com/repos/EntoMatrix/EntoMatrix/releases/latest"
_TIMEOUT_S = 10.0
_AGAIN_AFTER_S = 3600           # after a failure, e.g. without internet
_failed_at: float | None = None


class CheckFailed(Exception):
    """No usable answer; the message says why, for the user."""


@dataclass(frozen=True)
class Found:
    """What the last check that got an answer found."""
    checked_at: str             # local time, ISO
    version: str                # of the newest release, "" = none is published
    published: str = ""         # its date
    url: str = PROJECT + "/releases"
    asked_by: str = ""          # the version of the app that asked


def _numbers(version: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    return tuple(int(n) for n in m.groups()) if m else None


def compare(found: Found, own: str) -> int:
    """1 = there is a newer one, 0 = this is it, -1 = this one is not released yet."""
    theirs, ours = _numbers(found.version) or (0, 0, 0), _numbers(own)
    if ours is None:
        raise ValueError(f"The version of this app is not readable: {own!r}")
    return (theirs > ours) - (theirs < ours)


def _path() -> Path:
    return config.update_check_path()


def last() -> Found | None:
    """None if this version has not checked yet (the note of the one before says nothing after an
    update), or if the note cannot be read: it is only asked for again."""
    try:
        found = Found(**json.loads(_path().read_text(encoding="utf-8")))
        datetime.fromisoformat(found.checked_at)
        return found if found.asked_by == paths.version() and (not found.version or _numbers(found.version)) \
            else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def is_due(now: datetime | None = None) -> bool:
    """By itself: if switched on, not checked today, and not failed within the last hour."""
    if not config.get_config().update_check:
        return False
    if _failed_at is not None and time.monotonic() - _failed_at < _AGAIN_AFTER_S:
        return False
    found = last()
    return found is None or found.checked_at[:10] != (now or datetime.now()).date().isoformat()


async def check() -> Found:
    """Ask now and note the answer. CheckFailed says what went wrong."""
    global _failed_at
    try:
        found = _read(await _ask())
    except CheckFailed:
        _failed_at = time.monotonic()
        raise
    _failed_at = None
    path = _path()
    new = path.with_name(path.name + ".new")
    try:
        new.write_text(json.dumps(asdict(found)), encoding="utf-8")
        new.replace(path)
    except OSError as exc:
        raise CheckFailed(f"The result could not be saved: {exc}") from exc
    return found


async def _ask() -> dict | None:
    try:
        new_client = httpx.AsyncClient(timeout=_TIMEOUT_S, headers=USER_AGENT)
    except OSError as exc:
        raise CheckFailed(f"The certificates set on this computer cannot be read: {exc}") from exc
    except httpx.InvalidURL:            # its text can hold a piece of the password
        raise CheckFailed("The proxy set on this computer cannot be used: its address is not valid.") from None
    except (ImportError, ValueError) as exc:        # SOCKS is not built in
        raise CheckFailed(f"The proxy set on this computer cannot be used: {exc}") from exc
    try:
        async with new_client as client:
            r = await client.get(_API, headers={"Accept": "application/vnd.github+json"})
            if r.status_code == 404:            # nothing is published
                return None
            r.raise_for_status()
            return r.json()
    except httpx.TimeoutException as exc:
        raise CheckFailed("GitHub did not answer in time. Try again.") from exc
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (403, 429):
            raise CheckFailed("GitHub has had too many questions from this internet connection. "
                              "Try again in an hour.") from exc
        raise CheckFailed(f"GitHub answered with an error ({exc.response.status_code}). Try again later.") from exc
    except httpx.HTTPError as exc:
        raise CheckFailed("GitHub cannot be reached. Is there an internet connection?") from exc
    except ValueError as exc:
        raise CheckFailed("GitHub's answer could not be read.") from exc


def _read(answer: dict | None) -> Found:
    now = datetime.now().isoformat(timespec="seconds")
    if answer is None:
        return Found(now, "", asked_by=paths.version())
    try:
        version, url, day = answer["tag_name"], answer["html_url"], (answer["published_at"] or "")[:10]
        if _numbers(version) and url.startswith(PROJECT + "/"):
            return Found(now, version.strip().removeprefix("v"), day, url, paths.version())
    except (KeyError, TypeError, AttributeError):
        pass
    raise CheckFailed("GitHub's answer could not be read.")

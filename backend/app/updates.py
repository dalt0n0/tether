"""Tells admins when a newer Tether release is out.

It only notifies. The container is read-only, unprivileged and has no access to Docker, so installing a release is
done by hand on the host; the Updates page shows the commands. Nothing about this server is sent to GitHub beyond the
request itself.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable

import httpx

from . import __version__, db

log = logging.getLogger("tether.updates")

RELEASES_API = "https://api.github.com/repos/dalt0n0/tether/releases/latest"
RELEASES_PAGE = "https://github.com/dalt0n0/tether/releases"
CHECK_EVERY = 12 * 3600
CHECK_MIN_GAP = 30  # "Check now" can't hammer GitHub (60 requests an hour per address without a key)
FIRST_CHECK = 120   # seconds after start
MAX_NOTES = 20_000

# The version ends up in commands an admin pastes as root, so a tag must be exactly vX.Y.Z.
_TAG = re.compile(r"v([0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6})")
_VERSION = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)(-[0-9A-Za-z.-]+)?")


class CheckError(Exception):
    pass


def parse(version: str) -> tuple[int, int, int, int] | None:
    """Sortable version. A pre-release sorts before its final release (1.2.0-rc.1 < 1.2.0)."""
    m = _VERSION.fullmatch(version or "")
    return (int(m[1]), int(m[2]), int(m[3]), 0 if m[4] else 1) if m else None


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=15, follow_redirects=False)


def state() -> dict:
    return db.get_setting("update_check_state") or {}


async def check() -> None:
    """Ask GitHub for the latest release (it leaves drafts and pre-releases out) and remember the answer."""
    st = state()
    try:
        async with _client() as c:
            r = await c.get(RELEASES_API, headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "tether-update-check"})
        if r.status_code in (403, 429):
            raise CheckError("GitHub is limiting requests from this address. Try again in an hour.")
        if r.status_code != 200:
            raise CheckError(f"GitHub answered with status {r.status_code}.")
        d = r.json()
        m = _TAG.fullmatch(str(d.get("tag_name") or "")) if isinstance(d, dict) else None
        if not m or d.get("draft") or d.get("prerelease"):
            raise CheckError("GitHub's answer didn't name a release.")
        st["latest"] = {"version": m[1], "notes": str(d.get("body") or "")[:MAX_NOTES],
                        "published_at": str(d.get("published_at") or "")[:40], "url": f"{RELEASES_PAGE}/tag/v{m[1]}"}
        st["error"] = None
    except CheckError as e:
        st["error"] = str(e)
    except (httpx.HTTPError, ValueError) as e:
        log.info("update check failed: %s", type(e).__name__)
        st["error"] = "Couldn't reach GitHub to check for a new release."
    st["checked_at"] = db.now()  # failures too: a server without internet access asks twice a day, not constantly
    db.set_setting("update_check_state", st)


async def check_if_older_than(seconds: float) -> None:
    if db.now() - (state().get("checked_at") or 0) >= seconds:
        await check()


def latest() -> dict | None:
    """The newest known release, if it is newer than what's running."""
    rel = state().get("latest")
    new, cur = parse(rel["version"]) if rel else None, parse(__version__)
    if not (rel and new and cur and new > cur):
        return None
    return {**rel, "major": new[0] != cur[0]}


async def watch(enabled: Callable[[], bool]) -> None:
    await asyncio.sleep(FIRST_CHECK)
    while True:
        try:
            if enabled():
                await check_if_older_than(CHECK_EVERY)
        except Exception:
            log.exception("update check")
        await asyncio.sleep(900)

"""The homepage's "people in the Cirqle community" figure.

It is the real follower count of our own Instagram account (BRAND_HANDLE),
scraped through Apify at most once every 7 days. There is no scheduler in this
codebase, so the refresh is lazy: a request that finds the figure stale kicks
off a background scrape and is answered with the last known figure meanwhile.

The figure is kept in a small JSON file rather than the database: it is one
number, losing it costs only one re-scrape, and a file needs no migration.
It sits outside the repo's tracked files, so `git pull` on deploy leaves it be.
"""
import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

from . import instagram

REFRESH_SECONDS = 7 * 24 * 3600
# After a failed scrape, wait this long before trying again, so an Apify outage
# doesn't fire a fresh ~1-minute run on every homepage visit.
RETRY_SECONDS = 6 * 3600

CACHE_FILE = Path(os.environ.get(
    "CIRQLE_COMMUNITY_FILE",
    Path(__file__).resolve().parents[1] / "community_count.json",
))

_lock = threading.Lock()
_in_flight = False


def _read() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    tmp = CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(CACHE_FILE)  # atomic, so a reader never sees half a file


def get() -> dict:
    """{"count": int | None, "updated_at": float | None} — the last real scrape."""
    data = _read()
    return {"count": data.get("count"), "updated_at": data.get("scraped_at")}


def needs_refresh(now: Optional[float] = None) -> bool:
    now = now or time.time()
    data = _read()
    if now - (data.get("attempted_at") or 0) < RETRY_SECONDS:
        return False
    return now - (data.get("scraped_at") or 0) >= REFRESH_SECONDS


def claim_refresh() -> bool:
    """True if the caller should run refresh(); at most one runs at a time."""
    global _in_flight
    with _lock:
        if _in_flight or not needs_refresh():
            return False
        _in_flight = True
        return True


def refresh() -> None:
    """Scrape the follower count and store it. Never raises (runs in background)."""
    global _in_flight
    data = _read()
    data["attempted_at"] = time.time()
    try:
        token = os.environ.get("APIFY_TOKEN")
        stats = instagram._do_scrape_profile(token, instagram.BRAND_HANDLE) if token else None
        followers = stats.get("followers") if stats else None
        if isinstance(followers, int) and followers >= 0:
            data["count"] = followers
            data["scraped_at"] = data["attempted_at"]
    except Exception:  # noqa: BLE001 — keep the last good figure
        pass
    finally:
        try:
            _write(data)
        finally:
            with _lock:
                _in_flight = False

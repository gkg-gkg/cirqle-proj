"""The weekly Instagram follower count behind GET /community."""
import time

import pytest

from app import community, instagram


@pytest.fixture(autouse=True)
def cache_file(tmp_path, monkeypatch):
    monkeypatch.setattr(community, "CACHE_FILE", tmp_path / "community.json")
    monkeypatch.setattr(community, "_in_flight", False)
    monkeypatch.setenv("APIFY_TOKEN", "test-token")


def fake_scrape(followers, calls):
    def scrape(token, handle):
        calls.append(handle)
        if isinstance(followers, Exception):
            raise followers
        return {"followers": followers, "following": 0}
    return scrape


def test_first_request_scrapes_and_later_requests_reuse_it(client, monkeypatch):
    calls = []
    monkeypatch.setattr(instagram, "_do_scrape_profile", fake_scrape(1240, calls))

    # The scrape runs after the response, so the very first visitor sees nothing.
    assert client.get("/community").json()["count"] is None
    assert client.get("/community").json()["count"] == 1240
    assert calls == [instagram.BRAND_HANDLE]  # no second scrape within the week


def test_rescrapes_after_seven_days(client, monkeypatch):
    calls = []
    monkeypatch.setattr(instagram, "_do_scrape_profile", fake_scrape(1300, calls))
    eight_days_ago = time.time() - 8 * 24 * 3600
    community._write({"count": 1240, "scraped_at": eight_days_ago, "attempted_at": eight_days_ago})

    assert client.get("/community").json()["count"] == 1240  # stale figure served meanwhile
    assert client.get("/community").json()["count"] == 1300
    assert len(calls) == 1


def test_failed_scrape_keeps_last_figure_and_backs_off(client, monkeypatch):
    calls = []
    monkeypatch.setattr(instagram, "_do_scrape_profile", fake_scrape(RuntimeError("apify down"), calls))
    eight_days_ago = time.time() - 8 * 24 * 3600
    community._write({"count": 1240, "scraped_at": eight_days_ago, "attempted_at": eight_days_ago})

    for _ in range(3):
        assert client.get("/community").json()["count"] == 1240
    assert len(calls) == 1  # retry waits RETRY_SECONDS, not every request


def test_no_token_means_no_figure(client, monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN")
    client.get("/community")
    assert client.get("/community").json()["count"] is None

"""Site views: every page load posts to /events/pageview and the admin
analytics shows the all-time total, the window total and a per-day line."""
from datetime import datetime, timedelta

import pytest

from app.models import SiteView

ADMIN = {"X-Admin-Key": "dev-admin-key"}


@pytest.fixture(autouse=True)
def admin_key(monkeypatch):
    monkeypatch.setenv("CIRQLE_ADMIN_KEY", "dev-admin-key")


def test_pageview_is_logged_anonymously(client, session):
    assert client.post("/events/pageview", json={"path": "/for-brands"}).status_code == 204
    assert client.post("/events/pageview", json={}).status_code == 204
    rows = session.query(SiteView).all()
    assert [r.path for r in rows] == ["/for-brands", "/"]


def test_long_paths_are_truncated(client, session):
    client.post("/events/pageview", json={"path": "/x" * 500})
    assert len(session.query(SiteView).one().path) == 200


def test_admin_analytics_counts_site_views(client, session):
    now = datetime.utcnow()
    session.add_all([SiteView(path="/", created_at=now),
                     SiteView(path="/browse", created_at=now),
                     SiteView(path="/", created_at=now - timedelta(days=60))])
    session.commit()
    d = client.get("/admin/analytics?days=30", headers=ADMIN).json()
    assert d["siteViews"] == 3
    assert d["siteViewsInWindow"] == 2
    assert d["timeseries"][-1]["siteViews"] == 2
    assert sum(p["siteViews"] for p in d["timeseries"]) == 2
    assert client.get("/admin/analytics?days=90", headers=ADMIN).json()["siteViewsInWindow"] == 3

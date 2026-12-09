"""Founding-year-ending emails: 30 days, 7 days and the day it ends — each
once, never after a card is added, and reset when founding is re-granted."""
from datetime import datetime, timedelta

import pytest

import app.founding as founding
from app.models import Merchant

NOW = datetime(2026, 12, 9, 9, 0)


@pytest.fixture()
def outbox(monkeypatch):
    box = []
    monkeypatch.setattr(founding.mailer, "send_founding_reminder",
                        lambda to, name, until, days, plan, fee: box.append((to, days, plan, fee)) or True)
    return box


def _m(session, days_left, **kw) -> Merchant:
    kw.setdefault("email", "shop@brandco.com")
    kw.setdefault("email_verified_at", NOW)
    m = Merchant(password_hash="x", business_name="Acme",
                 founding_until=NOW + timedelta(days=days_left), **kw)
    session.add(m); session.commit(); session.refresh(m)
    return m


@pytest.mark.parametrize("days_left, stage", [
    (200, None), (31, None), (30, 30), (12, 30), (7, 7), (6.5, 7), (1, 7),
    (0, 0), (-3, 0), (-8, None),
])
def test_stage_for_days_left(session, days_left, stage):
    assert founding.due_stage(_m(session, days_left), NOW) == stage


def test_each_email_goes_once_then_the_next(session, outbox):
    m = _m(session, 30, tier="growth")
    founding.send_due_reminders(session, NOW)
    founding.send_due_reminders(session, NOW)              # same day again: nothing
    assert outbox == [("shop@brandco.com", 30, "Growth", 149.0)]
    founding.send_due_reminders(session, NOW + timedelta(days=23))
    founding.send_due_reminders(session, NOW + timedelta(days=30))
    assert [d for _, d, _, _ in outbox] == [30, 7, 0]
    session.refresh(m)
    assert m.founding_reminded == 0


def test_late_founding_skips_straight_to_the_urgent_one(session, outbox):
    _m(session, 5)
    founding.send_due_reminders(session, NOW)
    assert [d for _, d, _, _ in outbox] == [7]


@pytest.mark.parametrize("kw", [
    {"stripe_subscription_id": "sub_x"},     # card added: already sorted
    {"email_verified_at": None},             # can't reach them
    {"must_set_password": True},             # never onboarded
])
def test_skipped(session, outbox, kw):
    _m(session, 7, **kw)
    founding.send_due_reminders(session, NOW)
    assert outbox == []


def test_non_founding_brands_are_never_emailed(session, outbox):
    session.add(Merchant(email="paid@brandco.com", password_hash="x", email_verified_at=NOW))
    session.commit()
    founding.send_due_reminders(session, NOW)
    assert outbox == []


def test_failed_send_is_retried_next_run(session, monkeypatch):
    m = _m(session, 7)
    monkeypatch.setattr(founding.mailer, "send_founding_reminder", lambda *a: False)
    assert founding.send_due_reminders(session, NOW) == {"sent": 0, "failed": 1}
    session.refresh(m)
    assert m.founding_reminded is None


def test_regranting_founding_resets_reminders(client, session, monkeypatch):
    monkeypatch.setenv("CIRQLE_ADMIN_KEY", "dev-admin-key")
    m = _m(session, 0, founding_reminded=0)
    r = client.post(f"/merchant/{m.id}/founding", headers={"X-Admin-Key": "dev-admin-key"},
                    json={"founding": True})
    assert r.status_code == 200
    session.refresh(m)
    assert m.founding_reminded is None


def test_email_wording(monkeypatch):
    from app import mailer
    sent = []
    monkeypatch.setattr(mailer, "send_email", lambda to, subj, text, html="": sent.append((subj, text)) or True)
    until = datetime(2027, 12, 9)
    mailer.send_founding_reminder("a@b.com", "Acme", until, 7, "Growth", 149)
    mailer.send_founding_reminder("a@b.com", "Acme", until, 0, "", 0)
    (s1, t1), (s2, t2) = sent
    assert s1 == "Your free Cirqle membership ends in 7 days"
    assert "9 December 2027" in t1 and "Growth plan (£149 a month)" in t1 and "won't be charged until" in t1
    assert s2 == "Your free Cirqle membership has ended" and "/merchant#billing" in t2

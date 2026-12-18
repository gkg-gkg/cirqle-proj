"""Merchant bookings: public slots + booking from book.html, admin confirm/decline."""
from datetime import datetime

import pytest
from sqlmodel import select

from app.models import MerchantBooking, MerchantWaitlistSignup

ADMIN = {"X-Admin-Key": "dev-admin-key"}
# Thursday 18 Dec 2026, 10:00 UTC = 10:00 UK (GMT).
NOW = datetime(2026, 12, 18, 10, 0)
BODY = {"brandName": " Tonkotsu ", "name": " Emma Lee ", "email": "Emma@Tonkotsu.co.uk",
        "date": "2026-12-19", "time": "14:30", "meetingType": "call"}


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr("app.routers.campaigns.ADMIN_KEY", "dev-admin-key")
    monkeypatch.setattr("app.routers.merchant_bookings._now", lambda: NOW)


@pytest.fixture()
def sent(monkeypatch):
    box = []
    import app.mailer as mailer
    monkeypatch.setattr(mailer, "send_email",
                        lambda to, subject, text, html="": box.append(
                            {"to": to, "subject": subject, "text": text, "html": html}) or True)
    return box


def slots(client, day):
    days = client.get("/merchant-bookings/availability").json()["days"]
    return next(d["slots"] for d in days if d["date"] == day)


def test_availability_is_7_days_a_week_9_to_8_in_15_minute_slots(client):
    data = client.get("/merchant-bookings/availability").json()
    assert data["timezone"] == "Europe/London"
    assert len(data["days"]) == 28 and data["days"][0]["date"] == "2026-12-18"
    sat = slots(client, "2026-12-19")              # weekends included
    assert sat[0] == "09:00" and sat[1] == "09:15" and sat[-1] == "19:45"
    assert len(sat) == 44


def test_today_needs_two_hours_notice(client):
    assert slots(client, "2026-12-18")[0] == "12:00"


def test_booking_stores_utc_trims_fields_and_hides_the_slot(client, session):
    r = client.post("/merchant-bookings", json=BODY)
    assert r.status_code == 201
    assert (r.json()["date"], r.json()["time"]) == ("2026-12-19", "14:30")
    b = session.exec(select(MerchantBooking)).one()
    assert (b.brand_name, b.name, b.email) == ("Tonkotsu", "Emma Lee", "emma@tonkotsu.co.uk")
    assert b.starts_at == datetime(2026, 12, 19, 14, 30) == b.active_slot   # GMT = UTC
    assert b.status == "pending"
    assert "14:30" not in slots(client, "2026-12-19")


def test_summer_time_is_converted_to_utc(client, session, monkeypatch):
    monkeypatch.setattr("app.routers.merchant_bookings._now", lambda: datetime(2027, 6, 1, 6, 0))
    r = client.post("/merchant-bookings", json={**BODY, "date": "2027-06-02", "time": "09:00"})
    assert r.status_code == 201
    assert session.exec(select(MerchantBooking)).one().starts_at == datetime(2027, 6, 2, 8, 0)


def test_same_slot_cannot_be_booked_twice(client):
    assert client.post("/merchant-bookings", json=BODY).status_code == 201
    r = client.post("/merchant-bookings", json={**BODY, "email": "other@x.com"})
    assert r.status_code == 409


@pytest.mark.parametrize("change", [
    {"date": "2026-12-18", "time": "10:30"},      # under 2 hours away
    {"time": "08:45"}, {"time": "20:00"},         # outside 9:00-20:00
    {"time": "14:20"},                            # not on a 15-minute mark
    {"date": "2027-02-01"},                       # beyond 28 days
])
def test_unbookable_times_are_rejected(client, change):
    assert client.post("/merchant-bookings", json={**BODY, **change}).status_code == 409


@pytest.mark.parametrize("change", [
    {"brandName": "  "}, {"name": " "}, {"email": "nope"}, {"meetingType": "lunch"},
    {"meetingType": "visit", "address": "  "}, {"date": "tomorrow"},
])
def test_bad_input_is_rejected(client, change):
    assert client.post("/merchant-bookings", json={**BODY, **change}).status_code == 422


def test_booking_adds_brand_to_merchant_waitlist_once(client, session):
    client.post("/merchant-bookings", json=BODY)
    client.post("/merchant-bookings", json={**BODY, "time": "15:00"})
    w = session.exec(select(MerchantWaitlistSignup)).one()
    assert (w.brand_name, w.email) == ("Tonkotsu", "emma@tonkotsu.co.uk")


def test_booking_emails_the_brand_and_us(client, sent):
    client.post("/merchant-bookings", json={**BODY, "meetingType": "visit",
                                            "address": "4 Clapham High St"})
    brand, us = sent
    assert brand["to"] == "emma@tonkotsu.co.uk"
    assert brand["subject"] == "Booking received: Saturday 19 December, 2:30pm"
    assert brand["text"].startswith("Hi Emma,")
    assert us["to"] == "hello@cirqle.co.uk"
    assert "4 Clapham High St" in us["text"] and "Pop-in visit" in us["text"]


def test_alert_html_escapes_form_input(client, sent):
    client.post("/merchant-bookings", json={**BODY, "brandName": "<b>Co</b>", "notes": "<i>x</i>"})
    html = sent[1]["html"]
    assert "<b>Co</b>" not in html and "<i>x</i>" not in html


def test_admin_endpoints_need_the_key(client):
    client.post("/merchant-bookings", json=BODY)
    assert client.get("/merchant-bookings").status_code == 401
    assert client.post("/merchant-bookings/1/confirm", json={}).status_code == 401
    assert client.post("/merchant-bookings/1/decline").status_code == 401


def test_list_is_soonest_first(client):
    client.post("/merchant-bookings", json={**BODY, "date": "2026-12-20"})
    client.post("/merchant-bookings", json={**BODY, "date": "2026-12-19", "email": "b@x.com"})
    rows = client.get("/merchant-bookings", headers=ADMIN).json()
    assert [r["date"] for r in rows] == ["2026-12-19", "2026-12-20"]


def test_confirm_emails_link_and_calendar(client, sent):
    client.post("/merchant-bookings", json=BODY)
    r = client.post("/merchant-bookings/1/confirm", headers=ADMIN,
                    json={"meetingLink": "https://meet.google.com/abc-defg-hij"})
    assert r.status_code == 200 and r.json()["status"] == "confirmed"
    mail = sent[-1]
    assert mail["subject"] == "Confirmed: Saturday 19 December, 2:30pm"
    assert "https://meet.google.com/abc-defg-hij" in mail["text"]
    assert "dates=20261219T143000Z%2F20261219T144500Z" in mail["text"]


def test_decline_frees_the_slot_and_sends_a_rebook_link(client, sent):
    client.post("/merchant-bookings", json=BODY)
    r = client.post("/merchant-bookings/1/decline", headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "declined"
    assert "14:30" in slots(client, "2026-12-19")
    assert "/book?brand=Tonkotsu&name=Emma+Lee&email=emma%40tonkotsu.co.uk" in sent[-1]["text"]
    # A declined booking stays declined; someone else can now take the slot.
    assert client.post("/merchant-bookings/1/confirm", headers=ADMIN, json={}).status_code == 409
    assert client.post("/merchant-bookings", json={**BODY, "email": "new@x.com"}).status_code == 201

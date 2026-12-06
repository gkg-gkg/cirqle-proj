"""The early-access waitlist: public join (first name + email), admin-only list."""
import pytest
from sqlmodel import select

from app.models import WaitlistSignup

ADMIN = {"X-Admin-Key": "dev-admin-key"}


@pytest.fixture(autouse=True)
def admin_key(monkeypatch):
    monkeypatch.setattr("app.routers.campaigns.ADMIN_KEY", "dev-admin-key")


def test_join_stores_name_and_lowercased_email(client, session):
    r = client.post("/waitlist", json={"firstName": " Jane ", "email": "Jane@Example.com"})
    assert r.status_code == 201
    w = session.exec(select(WaitlistSignup)).one()
    assert (w.first_name, w.email) == ("Jane", "jane@example.com")


def test_joining_twice_is_a_silent_no_op(client, session):
    body = {"firstName": "Jane", "email": "jane@example.com"}
    assert client.post("/waitlist", json=body).status_code == 201
    assert client.post("/waitlist", json={**body, "email": "JANE@example.com"}).status_code == 201
    assert len(session.exec(select(WaitlistSignup)).all()) == 1


@pytest.mark.parametrize("body", [
    {"firstName": "  ", "email": "jane@example.com"},
    {"firstName": "Jane", "email": "not-an-email"},
    {"firstName": "Jane"},
])
def test_join_rejects_bad_input(client, body):
    assert client.post("/waitlist", json=body).status_code == 422


def test_list_is_admin_only_and_newest_first(client):
    client.post("/waitlist", json={"firstName": "A", "email": "a@x.com"})
    client.post("/waitlist", json={"firstName": "B", "email": "b@x.com"})
    assert client.get("/waitlist").status_code == 401
    rows = client.get("/waitlist", headers=ADMIN).json()
    assert [r["firstName"] for r in rows] == ["B", "A"]
    assert set(rows[0]) == {"id", "firstName", "email", "createdAt"}


@pytest.fixture()
def sent(monkeypatch):
    box = []
    import app.mailer as mailer
    monkeypatch.setattr(mailer, "send_email",
                        lambda to, subject, text, html="": box.append(
                            {"to": to, "subject": subject, "text": text, "html": html}) or True)
    return box


def test_new_signup_gets_one_confirmation_email(client, sent):
    body = {"firstName": "Jane", "email": "Jane@Example.com"}
    client.post("/waitlist", json=body)
    client.post("/waitlist", json=body)            # repeat: no second email
    assert len(sent) == 1
    assert sent[0]["to"] == "jane@example.com"
    assert sent[0]["subject"] == "You're on the Cirqle waitlist"
    assert sent[0]["text"].startswith("Hi Jane,")


def test_confirmation_email_escapes_the_name_in_html(client, sent):
    client.post("/waitlist", json={"firstName": "<b>Jo</b>", "email": "jo@x.com"})
    assert "<b>Jo</b>" not in sent[0]["html"] and "&lt;b&gt;Jo&lt;/b&gt;" in sent[0]["html"]

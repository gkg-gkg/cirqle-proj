"""The merchant waitlist: public join (brand + email, name optional), admin-only
list, and the locked account every sign-up gets until it's approved."""
import pytest
from sqlmodel import select

from app.models import Merchant, MerchantApplication, MerchantWaitlistSignup

ADMIN = {"X-Admin-Key": "dev-admin-key"}
BODY = {"brandName": " Northside Coffee ", "name": " Jane Doe ", "email": "Jane@Example.com"}


@pytest.fixture(autouse=True)
def admin_key(monkeypatch):
    monkeypatch.setattr("app.routers.campaigns.ADMIN_KEY", "dev-admin-key")


def test_join_stores_trimmed_fields_and_lowercased_email(client, session):
    assert client.post("/merchant-waitlist", json=BODY).status_code == 201
    w = session.exec(select(MerchantWaitlistSignup)).one()
    assert (w.brand_name, w.name, w.email) == ("Northside Coffee", "Jane Doe", "jane@example.com")


def test_joining_twice_is_a_silent_no_op(client, session):
    assert client.post("/merchant-waitlist", json=BODY).status_code == 201
    again = {**BODY, "email": "JANE@example.com"}
    assert client.post("/merchant-waitlist", json=again).status_code == 201
    assert len(session.exec(select(MerchantWaitlistSignup)).all()) == 1


@pytest.mark.parametrize("body", [
    {**BODY, "brandName": "  "},
    {**BODY, "email": "not-an-email"},
    {"name": "Jane", "email": "jane@example.com"},
])
def test_join_rejects_bad_input(client, body):
    assert client.post("/merchant-waitlist", json=body).status_code == 422


def test_list_is_admin_only_and_newest_first(client):
    client.post("/merchant-waitlist", json={"brandName": "A Co", "name": "A", "email": "a@x.com"})
    client.post("/merchant-waitlist", json={"brandName": "B Co", "name": "B", "email": "b@x.com"})
    assert client.get("/merchant-waitlist").status_code == 401
    rows = client.get("/merchant-waitlist", headers=ADMIN).json()
    assert [r["brandName"] for r in rows] == ["B Co", "A Co"]
    assert set(rows[0]) == {"id", "brandName", "name", "email", "createdAt"}


@pytest.fixture()
def sent(monkeypatch):
    box = []
    import app.mailer as mailer
    monkeypatch.setattr(mailer, "send_email",
                        lambda to, subject, text, html="": box.append(
                            {"to": to, "subject": subject, "text": text, "html": html}) or True)
    return box


def test_new_signup_gets_one_confirmation_email(client, sent):
    client.post("/merchant-waitlist", json=BODY)
    client.post("/merchant-waitlist", json=BODY)       # repeat: no second email
    assert len(sent) == 1
    assert sent[0]["to"] == "jane@example.com"
    assert sent[0]["subject"] == "You're on the Cirqle brand waitlist"
    assert sent[0]["text"].startswith("Hi Jane Doe,")
    assert "Northside Coffee is on the Cirqle brand waitlist" in sent[0]["text"]
    assert "set your password" in sent[0]["text"]


def test_confirmation_email_escapes_name_and_brand_in_html(client, sent):
    client.post("/merchant-waitlist",
                json={"brandName": "<i>Co</i>", "name": "<b>Jo</b>", "email": "jo@x.com"})
    html = sent[0]["html"]
    assert "<b>Jo</b>" not in html and "&lt;b&gt;Jo&lt;/b&gt;" in html
    assert "<i>Co</i>" not in html and "&lt;i&gt;Co&lt;/i&gt;" in html


def test_invite_is_admin_only(client):
    client.post("/merchant-waitlist", json=BODY)
    assert client.post("/merchant-waitlist/1/invite").status_code == 401


def test_invite_unknown_signup_is_404(client):
    assert client.post("/merchant-waitlist/999/invite", headers=ADMIN).status_code == 404


def test_invite_creates_a_founding_login_and_emails_a_set_password_link(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    assert client.post("/merchant-waitlist/1/invite", headers=ADMIN).status_code == 204

    m = session.exec(select(Merchant)).one()
    assert (m.email, m.business_name, m.must_set_password) == ("jane@example.com", "Northside Coffee", True)
    assert m.founding_until is not None                     # founding by default
    app = session.get(MerchantApplication, m.application_id)
    assert (app.status, app.first_name, app.last_name) == ("approved", "Jane", "Doe")

    invite = sent[-1]
    assert invite["to"] == "jane@example.com"
    assert invite["subject"] == "You're invited to bring Northside Coffee to Cirqle"
    assert invite["text"].startswith("Hi Jane,")
    assert "/merchant-set-password.html?token=" in invite["text"]
    assert "It takes 10 seconds" in invite["text"]
    assert "founding brands" in invite["text"]


def test_invite_can_skip_founding(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    client.post("/merchant-waitlist/1/invite?founding=false", headers=ADMIN)
    assert session.exec(select(Merchant)).one().founding_until is None
    assert "founding" not in sent[-1]["text"]


def test_inviting_twice_is_refused(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    client.post("/merchant-waitlist/1/invite", headers=ADMIN)
    assert client.post("/merchant-waitlist/1/invite", headers=ADMIN).status_code == 409
    assert len(session.exec(select(Merchant)).all()) == 1


def test_invite_reports_a_failed_send(client, monkeypatch):
    client.post("/merchant-waitlist", json=BODY)
    import app.mailer as mailer
    monkeypatch.setattr(mailer, "send_email", lambda *a, **k: False)
    assert client.post("/merchant-waitlist/1/invite", headers=ADMIN).status_code == 502


# ── The invited brand's one sign-up form ─────────────────────────────────────
def _invited(client, sent):
    """Invite Jane from the waitlist; return the raw token from her email."""
    client.post("/merchant-waitlist", json=BODY)
    client.post("/merchant-waitlist/1/invite", headers=ADMIN)
    return sent[-1]["text"].split("token=")[1].split()[0]


FORM = {"newPassword": "a-Strong-pass-91", "businessName": "Northside Coffee Co",
        "firstName": "Jane", "lastName": "Doe", "phone": "07700 900123",
        "heard": "An event", "website": "https://northside.example",
        "categories": ["Food & Drink"]}


def test_the_link_prefills_the_form_without_using_it_up(client, sent):
    token = _invited(client, sent)
    for _ in range(2):
        r = client.get(f"/merchant/invite?token={token}")
        assert r.status_code == 200
    body = r.json()
    assert (body["email"], body["businessName"], body["firstName"], body["lastName"]) == \
           ("jane@example.com", "Northside Coffee", "Jane", "Doe")
    assert client.get("/merchant/invite?token=nope").status_code == 400


def test_accepting_saves_everything_and_signs_them_in(client, session, sent):
    token = _invited(client, sent)
    r = client.post("/merchant/accept-invite", json={**FORM, "token": token})
    assert r.status_code == 200, r.text
    auth = {"Authorization": f"Bearer {r.json()['token']}"}

    profile = client.get("/merchant/profile", headers=auth).json()
    assert profile["profileComplete"] is True            # no "Complete your account"
    assert profile["businessName"] == "Northside Coffee Co"
    m = session.exec(select(Merchant)).one()
    session.refresh(m)
    assert m.must_set_password is False and m.email_verified_at is not None
    app = session.get(MerchantApplication, m.application_id)
    session.refresh(app)
    assert (app.phone, app.heard) == ("07700 900123", "An event")

    # The link works once, and the password they chose now signs them in.
    assert client.post("/merchant/accept-invite", json={**FORM, "token": token}).status_code == 400
    assert client.post("/merchant/signin", json={"email": "jane@example.com",
                                                 "password": FORM["newPassword"]}).status_code == 200


@pytest.mark.parametrize("missing", ["businessName", "firstName", "phone", "website"])
def test_accepting_needs_the_required_details(client, sent, missing):
    token = _invited(client, sent)
    r = client.post("/merchant/accept-invite", json={**FORM, missing: " ", "token": token})
    assert r.status_code == 422
    # A failed attempt doesn't burn the link.
    assert client.get(f"/merchant/invite?token={token}").status_code == 200


def test_accepting_needs_a_category(client, sent):
    token = _invited(client, sent)
    r = client.post("/merchant/accept-invite", json={**FORM, "categories": [], "token": token})
    assert r.status_code == 422


# ── Sign-up makes a locked account; approving unlocks it ─────────────────────
PASSWORD = "a-Strong-pass-91"


def test_brand_and_email_alone_are_enough(client, session):
    r = client.post("/merchant-waitlist", json={"brandName": "Olive Co", "email": "o@x.com"})
    assert r.status_code == 201
    w = session.exec(select(MerchantWaitlistSignup)).one()
    assert (w.brand_name, w.name) == ("Olive Co", "")


def test_signup_makes_a_locked_account_and_a_pending_application(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    m = session.exec(select(Merchant)).one()
    assert (m.email, m.business_name, m.must_set_password) == ("jane@example.com", "Northside Coffee", True)
    assert m.founding_until is None                      # decided at approval
    app = session.get(MerchantApplication, m.application_id)
    assert (app.status, app.first_name, app.last_name) == ("pending", "Jane", "Doe")
    assert len(sent) == 1                                 # the welcome email, no link
    assert "token=" not in sent[0]["text"]


def test_locked_account_cannot_sign_in_or_get_a_password_link(client, sent):
    client.post("/merchant-waitlist", json=BODY)
    r = client.post("/merchant/signin", json={"email": "jane@example.com", "password": PASSWORD})
    assert r.status_code == 403 and "waiting for approval" in r.json()["detail"]
    assert client.post("/merchant/forgot-password", json={"email": "jane@example.com"}).status_code == 200
    assert len(sent) == 1                                 # still only the welcome email


def test_signing_up_twice_makes_one_account(client, session):
    client.post("/merchant-waitlist", json=BODY)
    client.post("/merchant-waitlist", json=BODY)
    assert len(session.exec(select(Merchant)).all()) == 1
    assert len(session.exec(select(MerchantApplication)).all()) == 1


def test_signup_leaves_an_existing_merchant_alone(client, session):
    session.add(Merchant(email="jane@example.com", password_hash="x", business_name="Old"))
    session.commit()
    client.post("/merchant-waitlist", json=BODY)
    assert session.exec(select(Merchant)).one().business_name == "Old"
    assert session.exec(select(MerchantApplication)).all() == []


def test_send_invite_approves_the_signups_own_account(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    assert client.post("/merchant-waitlist/1/invite", headers=ADMIN).status_code == 204
    m = session.exec(select(Merchant)).one()
    session.refresh(m)
    assert m.founding_until is not None
    apps = session.exec(select(MerchantApplication)).all()
    assert len(apps) == 1 and apps[0].status == "approved"
    token = sent[-1]["text"].split("token=")[1].split()[0]
    r = client.post("/merchant/accept-invite", json={**FORM, "token": token})
    assert r.status_code == 200, r.text


def test_approving_the_application_unlocks_the_account(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    app_id = session.exec(select(MerchantApplication)).one().id
    r = client.post(f"/partners/{app_id}/approve?founding=true", headers=ADMIN)
    assert r.status_code == 200, r.text
    assert len(session.exec(select(Merchant)).all()) == 1
    assert "/merchant-set-password.html?token=" in sent[-1]["text"]
    # Once approved, a forgotten link can be re-sent.
    n = len(sent)
    client.post("/merchant/forgot-password", json={"email": "jane@example.com"})
    assert len(sent) == n + 1


def test_rejecting_a_signup_removes_its_locked_account(client, session, sent):
    client.post("/merchant-waitlist", json=BODY)
    app_id = session.exec(select(MerchantApplication)).one().id
    assert client.post(f"/partners/{app_id}/reject", headers=ADMIN).status_code == 200
    session.expire_all()
    assert session.exec(select(Merchant)).all() == []
    assert session.get(MerchantApplication, app_id).status == "rejected"

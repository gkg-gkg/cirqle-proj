"""Founding brands: membership free for 12 months, no card — top-ups still paid.

The admin ticks a brand as founding (on approval, or later from the companies
table). For FOUNDING_DAYS they count as on a plan: they pick one in the portal
for free, get its allowance, and pass the plan gate. When the year ends without
a card they're back to choosing a plan like anyone else.
"""
from datetime import datetime, timedelta

import pytest

import app.routers.merchant as merchant_router
from app.models import Merchant, MerchantApplication
from app.payments import FOUNDING_DAYS
from app.security import create_merchant_token

ADMIN = {"X-Admin-Key": "dev-admin-key"}


@pytest.fixture(autouse=True)
def billing_on(monkeypatch):
    monkeypatch.setenv("CIRQLE_ADMIN_KEY", "dev-admin-key")
    monkeypatch.setattr(merchant_router, "BILLING_ENABLED", True)


@pytest.fixture(autouse=True)
def no_email(monkeypatch):
    import app.mailer as mailer
    monkeypatch.setattr(mailer, "send_email", lambda *a, **k: True)


def _merchant(session, **kw) -> Merchant:
    # Profile complete and reference receipt ready, so only the plan gate is tested.
    kw.setdefault("email", "shop@brand.com")
    m = Merchant(password_hash="x", business_name="Acme",
                 website="https://acme.example", categories='["Fashion & Beauty"]',
                 reference_status="ready", **kw)
    session.add(m); session.commit(); session.refresh(m)
    return m


def _auth(m: Merchant) -> dict:
    return {"Authorization": f"Bearer {create_merchant_token(m)}"}


def _founding(session, **kw) -> Merchant:
    return _merchant(session, founding_until=datetime.utcnow() + timedelta(days=200), **kw)


def _lapsed(session, **kw) -> Merchant:
    return _merchant(session, founding_until=datetime.utcnow() - timedelta(days=1), **kw)


# ── Becoming one ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("founding", [True, False])
def test_approve_can_make_a_founding_brand(client, session, founding):
    a = MerchantApplication(first_name="Jo", email="jo@brand.com", phone="1", status="pending")
    session.add(a); session.commit(); session.refresh(a)
    r = client.post(f"/partners/{a.id}/approve?founding={str(founding).lower()}", headers=ADMIN)
    assert r.status_code == 200, r.text
    m = session.query(Merchant).filter(Merchant.email == "jo@brand.com").one()
    if founding:
        days = (m.founding_until - datetime.utcnow()).days
        assert FOUNDING_DAYS - 1 <= days <= FOUNDING_DAYS
    else:
        assert m.founding_until is None


def test_admin_toggles_founding_on_and_off(client, session):
    m = _merchant(session)
    r = client.post(f"/merchant/{m.id}/founding", headers=ADMIN, json={"founding": True})
    assert r.status_code == 200 and "founding brand" in r.json()["message"]
    session.refresh(m)
    assert m.founding_until > datetime.utcnow() + timedelta(days=FOUNDING_DAYS - 1)

    m.tier = "growth"; session.add(m); session.commit()
    r = client.post(f"/merchant/{m.id}/founding", headers=ADMIN, json={"founding": False})
    assert r.status_code == 200
    session.refresh(m)
    assert m.founding_until is None and m.tier == ""    # the free plan goes too


def test_founding_toggle_needs_the_admin_key(client, session):
    m = _merchant(session)
    assert client.post(f"/merchant/{m.id}/founding", json={"founding": True}).status_code == 401


def test_cannot_make_a_paying_brand_founding(client, session):
    """Free membership over a live Stripe plan would keep charging their card."""
    m = _merchant(session, subscription_status="active", stripe_subscription_id="sub_x", tier="scale")
    r = client.post(f"/merchant/{m.id}/founding", headers=ADMIN, json={"founding": True})
    assert r.status_code == 409


# ── What it gets them ─────────────────────────────────────────────────────────
def test_founding_brand_passes_the_plan_gate_without_paying(client, session):
    r = client.post("/merchant/campaigns", headers=_auth(_founding(session)),
                    json={"cardTitle": "Summer sale"})
    assert r.status_code in (200, 201), r.text


@pytest.mark.parametrize("make", [_merchant, _lapsed])
def test_others_still_need_a_plan(client, session, make):
    r = client.post("/merchant/campaigns", headers=_auth(make(session)),
                    json={"cardTitle": "Summer sale"})
    assert r.status_code == 409 and "membership plan" in r.json()["detail"]


def test_founding_brand_is_on_scale_for_free(client, session):
    m = _founding(session)
    sub = client.get("/merchant/billing", headers=_auth(m)).json()["subscription"]
    assert sub["tier"] == "scale" and sub["status"] == "active" and sub["canTopUp"] is True
    assert sub["founding"] is True and sub["foundingUntil"]
    assert sub["fee"] == 99 and sub["cap"] is None and sub["overCap"] is False
    assert sub["feeRate"] == 0     # no Cirqle fee on rewards during the free year

    # Top-ups are not free: the quote is for real money, with no fee on top.
    q = client.get("/merchant/billing/quote?amount=100", headers=_auth(m)).json()
    assert q["total"] == 100 and q["fee"] == 0


def test_founding_overrides_a_lower_tier_cap(session):
    from app.rewards import monthly_cap
    assert monthly_cap(_founding(session, tier="starter")) is None
    assert monthly_cap(_lapsed(session, email="old@brand.com", tier="starter")) == 300


def test_lapsed_founding_brand_is_back_to_choosing_a_plan(client, session):
    m = _lapsed(session, tier="growth")
    sub = client.get("/merchant/billing", headers=_auth(m)).json()["subscription"]
    assert sub["tier"] == "" and sub["status"] == "none" and sub["founding"] is False
    assert client.get("/merchant/billing/quote?amount=10", headers=_auth(m)).status_code == 409


def test_founding_brands_do_not_also_get_the_free_month(session):
    assert merchant_router._trial_available(_founding(session)) is False
    assert merchant_router._trial_available(_lapsed(session, email="old@brand.com")) is False


def test_adding_a_card_early_charges_from_the_end_of_the_free_year(client, session, monkeypatch):
    m = _founding(session)
    captured = {}
    monkeypatch.setattr(merchant_router, "payments_configured", lambda: True)
    monkeypatch.setattr(merchant_router, "ensure_customer", lambda *a: "cus_x")
    monkeypatch.setattr(merchant_router, "create_subscription_session",
                        lambda *a, **k: captured.update(k) or "https://checkout.test/x")
    r = client.post("/merchant/billing/subscribe", headers=_auth(m), json={"tier": "starter"})
    assert r.status_code == 200, r.text
    assert captured["trial_end"] == m.founding_until
    assert captured["with_trial"] is False


def test_trial_end_reaches_stripe_as_a_timestamp(monkeypatch):
    from app import payments

    captured = {}

    class _S:
        url = "https://checkout.test/x"

    monkeypatch.setattr(payments.stripe.checkout.Session, "create",
                        staticmethod(lambda **k: captured.update(k) or _S()))
    monkeypatch.setattr(payments, "_secret_key", lambda: "sk_test_x")
    monkeypatch.setattr(payments, "_price_id", lambda key: "price_x")

    class _M:
        id = 1

    end = datetime(2027, 12, 9, 12, 0)
    payments.create_subscription_session(_M(), "growth", "cus_x", "", trial_end=end)
    data = captured["subscription_data"]
    assert data["trial_end"] == 1828353600 and "trial_period_days" not in data


def test_founding_brand_with_a_card_sees_scale_now_and_their_plan_later(client, session):
    m = _founding(session, tier="starter", stripe_subscription_id="sub_x",
                  subscription_status="active", trialing=True)
    sub = client.get("/merchant/billing", headers=_auth(m)).json()["subscription"]
    assert sub["planName"] == "Scale" and sub["cap"] is None
    assert sub["laterPlanName"] == "Starter" and sub["laterFee"] == 29

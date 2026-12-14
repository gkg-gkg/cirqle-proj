"""Pay as you go: no monthly fee, no card, no cap, a 25% Cirqle fee on rewards.

It sits beside the paid plans. Choosing it with no paid plan is immediate; from
a paid plan, Stripe stops the renewal and the webhook moves the brand across
when the paid period ends.
"""
from datetime import datetime, timedelta

import pytest

import app.routers.merchant as merchant_router
from app.founding import due_stage
from app.models import Merchant
from app.payments import PAYG, PAYG_FEE_RATE, PAYG_LIST_FEE_RATE, PLATFORM_FEE_RATE
from app.rewards import fee_on, fee_rate
from app.routers import stripe_webhook
from app.security import create_merchant_token

ADMIN = {"X-Admin-Key": "dev-admin-key"}


@pytest.fixture(autouse=True)
def billing_on(monkeypatch):
    monkeypatch.setenv("CIRQLE_ADMIN_KEY", "dev-admin-key")
    monkeypatch.setattr(merchant_router, "BILLING_ENABLED", True)


def _merchant(session, **kw) -> Merchant:
    kw.setdefault("email", "shop@brand.com")
    m = Merchant(password_hash="x", business_name="Acme", **kw)
    session.add(m); session.commit(); session.refresh(m)
    return m


def _auth(m: Merchant) -> dict:
    return {"Authorization": f"Bearer {create_merchant_token(m)}"}


def test_plans_list_pay_as_you_go_with_its_launch_offer(client):
    plans = client.get("/merchant/plans").json()
    payg = plans[0]
    assert payg["id"] == PAYG and payg["fee"] == 0 and payg["cap"] is None
    assert payg["feeRate"] == PAYG_FEE_RATE == 0.25
    assert payg["listFeeRate"] == PAYG_LIST_FEE_RATE == 0.30
    assert payg["trialDays"] == 0                      # nothing to trial
    assert all(p["feeRate"] == PLATFORM_FEE_RATE for p in plans[1:])


def test_choosing_it_with_no_plan_is_immediate(client, session):
    m = _merchant(session)
    r = client.post("/merchant/billing/payg", headers=_auth(m))
    assert r.status_code == 200, r.text
    sub = r.json()["subscription"]
    assert sub["tier"] == PAYG and sub["status"] == "active"
    assert sub["planName"] == "Pay as you go"
    assert sub["cap"] is None and sub["canTopUp"] is True
    assert sub["feeRate"] == 0.25 and sub["listFeeRate"] == 0.30


def test_it_charges_25_percent_on_each_reward(session):
    m = _merchant(session, tier=PAYG, subscription_status="active")
    assert fee_rate(m) == 0.25
    assert fee_on(m, 10.0) == 2.5
    assert fee_rate(_merchant(session, email="b@brand.com", tier="starter")) == PLATFORM_FEE_RATE


def test_it_cannot_go_through_stripe_checkout(client, session, monkeypatch):
    monkeypatch.setattr(merchant_router, "payments_configured", lambda: True)
    m = _merchant(session)
    r = client.post("/merchant/billing/subscribe", headers=_auth(m), json={"tier": PAYG})
    assert r.status_code == 422


def test_from_a_paid_plan_it_waits_for_the_period_end(client, session, monkeypatch):
    cancelled = []
    monkeypatch.setattr(merchant_router, "payments_configured", lambda: True)
    monkeypatch.setattr(merchant_router, "cancel_at_period_end", cancelled.append)
    m = _merchant(session, tier="growth", subscription_status="active",
                  stripe_customer_id="cus_x", stripe_subscription_id="sub_x")

    sub = client.post("/merchant/billing/payg", headers=_auth(m)).json()["subscription"]
    assert cancelled == ["sub_x"]
    assert sub["tier"] == "growth" and sub["switchingToPayg"] is True
    assert sub["feeRate"] == PLATFORM_FEE_RATE        # still on Growth until then

    # Stripe deletes the subscription when the period ends.
    stripe_webhook._sync_subscription(
        {"id": "sub_x", "status": "canceled", "customer": "cus_x", "metadata": {}},
        session, deleted=True)
    session.refresh(m)
    assert (m.tier, m.subscription_status, m.next_tier) == (PAYG, "active", "")
    assert m.stripe_subscription_id == ""


def test_turning_renewal_back_on_cancels_the_switch(session):
    m = _merchant(session, tier="growth", subscription_status="active", next_tier=PAYG,
                  stripe_customer_id="cus_x", stripe_subscription_id="sub_x")
    stripe_webhook._sync_subscription(
        {"id": "sub_x", "status": "active", "customer": "cus_x",
         "cancel_at_period_end": False, "metadata": {"tier": "growth"}}, session)
    session.refresh(m)
    assert m.next_tier == ""
    stripe_webhook._sync_subscription(
        {"id": "sub_x", "status": "canceled", "customer": "cus_x", "metadata": {}},
        session, deleted=True)
    session.refresh(m)
    assert m.tier == "" and m.subscription_status == "canceled"


def test_founding_brand_can_choose_it_for_after_their_year(client, session):
    m = _merchant(session, founding_until=datetime.utcnow() + timedelta(days=100),
                  email_verified_at=datetime.utcnow())
    sub = client.post("/merchant/billing/payg", headers=_auth(m)).json()["subscription"]
    assert sub["tier"] == "scale" and sub["feeRate"] == 0      # still the free year
    assert sub["laterPlanName"] == "Pay as you go" and sub["laterFee"] == 0
    session.refresh(m)
    assert due_stage(m, m.founding_until - timedelta(days=5)) is None   # no reminders

    m.founding_until = datetime.utcnow() - timedelta(days=1)
    session.add(m); session.commit()
    sub = client.get("/merchant/billing", headers=_auth(m)).json()["subscription"]
    assert sub["tier"] == PAYG and sub["status"] == "active" and sub["feeRate"] == 0.25


def test_removing_founding_keeps_pay_as_you_go(client, session):
    m = _merchant(session, founding_until=datetime.utcnow() + timedelta(days=100),
                  tier=PAYG, subscription_status="active")
    r = client.post(f"/merchant/{m.id}/founding", headers=ADMIN, json={"founding": False})
    assert r.status_code == 200, r.text
    session.refresh(m)
    assert m.tier == PAYG

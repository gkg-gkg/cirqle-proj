"""Pricing v3 (2026-12): £29 / £69 / £99 plans, a monthly rewards cap per plan,
cashback as a % of the receipt, and Cirqle's 12.5% fee charged on each reward.

Referral bonuses have their own file (test_referral_rewards.py); this one covers
the cashback side, the caps, and what the merchant portal is told.
"""
import io
from datetime import date, datetime, timedelta

import pytest
from sqlmodel import Session, select

from app import rewards
from app.models import (Campaign, CampaignSubmission, Merchant, MerchantTransaction,
                        Receipt, User)
from app.security import create_merchant_token, create_token

ADMIN = {"X-Admin-Key": "dev-admin-key"}


@pytest.fixture(autouse=True)
def _no_receipt_reader(monkeypatch):
    monkeypatch.setenv("CIRQLE_RECEIPT_CHECK", "off")


def _merchant(session: Session, tier="starter", founding_days=None) -> Merchant:
    m = Merchant(email="shop@example.com", password_hash="x", business_name="Shop",
                 tier=tier, subscription_status="active")
    if founding_days is not None:
        m.founding_until = datetime.utcnow() + timedelta(days=founding_days)
    session.add(m)
    session.commit()
    session.refresh(m)
    return m


def _campaign(session: Session, m: Merchant, rate=20.0) -> Campaign:
    c = Campaign(brand="Shop", card_title="Deal", merchant_id=m.id, rate=rate)
    session.add(c)
    session.commit()
    session.refresh(c)
    return c


def _member(session: Session, n=1) -> User:
    u = User(first_name="M", last_name=str(n), email=f"m{n}@x.com",
             password_hash="x", instagram_handle=f"member{n}",
             status="approved", email_verified_at=date.today())
    session.add(u)
    session.commit()
    session.refresh(u)
    return u


def _approved(session, user, campaign, amount, fee=0.0, when=None):
    """A claim already approved — counts towards this month's cap."""
    r = Receipt(user_id=user.id, post_id=f"p-{amount}-{when}", campaign_id=campaign.id,
                brand=campaign.brand, amount=amount, platform_fee=fee,
                image_key="k", status="verified", basket_total=amount * 5,
                decision_at=when or datetime.utcnow())
    session.add(r)
    session.commit()
    session.refresh(r)
    return r


def _upload(client, user, campaign, post_id="ig-1"):
    return client.post(
        "/receipts", data={"campaign_id": str(campaign.id), "post_id": post_id},
        headers={"Authorization": f"Bearer {create_token(user)}"},
        files={"image": ("r.png", io.BytesIO(b"\x89PNG" + post_id.encode()), "image/png")})


def _mauth(m):
    return {"Authorization": f"Bearer {create_merchant_token(m)}"}


# ── Pricing a claim ──────────────────────────────────────────────────────────

def test_cashback_is_a_share_of_the_total_plus_the_fee(session):
    m = _merchant(session)
    c = _campaign(session, m, rate=20)
    r = Receipt(user_id=1, post_id="p", campaign_id=c.id, image_key="k", basket_total=80.0)

    assert rewards.price_claim(r, session) is True
    assert r.amount == 16.0
    assert r.platform_fee == 2.0


def test_a_founding_brand_pays_no_fee_on_cashback(session):
    m = _merchant(session, founding_days=100)
    c = _campaign(session, m)
    r = Receipt(user_id=1, post_id="p", campaign_id=c.id, image_key="k", basket_total=80.0)

    rewards.price_claim(r, session)

    assert (r.amount, r.platform_fee) == (16.0, 0.0)


def test_a_lapsed_founding_brand_pays_the_fee_again(session):
    m = _merchant(session, founding_days=-1)
    c = _campaign(session, m)
    r = Receipt(user_id=1, post_id="p", campaign_id=c.id, image_key="k", basket_total=80.0)

    rewards.price_claim(r, session)

    assert r.platform_fee == 2.0


@pytest.mark.parametrize("total, currency", [(None, ""), (0.0, ""), (50.0, "EUR")])
def test_a_claim_without_a_sterling_total_cannot_be_priced(session, total, currency):
    m = _merchant(session)
    c = _campaign(session, m)
    r = Receipt(user_id=1, post_id="p", campaign_id=c.id, image_key="k",
                basket_total=total, basket_currency=currency)

    assert rewards.price_claim(r, session) is False


# ── Approving a claim ────────────────────────────────────────────────────────

def test_approval_is_refused_until_the_total_is_known(client, session):
    m = _merchant(session)
    c = _campaign(session, m)
    u = _member(session)
    claim = _upload(client, u, c).json()["id"]

    res = client.post(f"/receipts/{claim}/verify", headers=ADMIN)
    assert res.status_code == 422
    assert "receipt total" in res.json()["detail"]

    res = client.post(f"/receipts/{claim}/total", json={"total": 45.0}, headers=ADMIN)
    assert res.status_code == 200
    assert res.json()["amount"] == 9.0

    assert client.post(f"/receipts/{claim}/verify", headers=ADMIN).status_code == 200
    row = session.get(Receipt, claim)
    session.refresh(row)
    assert (row.status, row.amount, row.platform_fee) == ("verified", 9.0, 1.12)


def test_bulk_approval_skips_claims_without_a_total(client, session):
    m = _merchant(session)
    c = _campaign(session, m)
    u = _member(session)
    claim = _upload(client, u, c).json()["id"]

    res = client.post("/receipts/admin/bulk-verify", json={"ids": [claim]}, headers=ADMIN)

    assert res.json()["approved"] == 0
    assert "enter the receipt total" in res.json()["errors"][0]


def test_a_paid_claims_total_cannot_be_changed(client, session):
    m = _merchant(session)
    c = _campaign(session, m)
    u = _member(session)
    r = _approved(session, u, c, 10.0)
    r.status = "paid"
    session.add(r)
    session.commit()

    res = client.post(f"/receipts/{r.id}/total", json={"total": 500.0}, headers=ADMIN)

    assert res.status_code == 409


# ── The cashback wallet carries the fee ──────────────────────────────────────

def test_the_fee_comes_out_of_the_cashback_wallet(client, session):
    m = _merchant(session)
    c = _campaign(session, m)
    session.add(MerchantTransaction(merchant_id=m.id, kind="topup", amount=100.0))
    session.commit()
    _approved(session, _member(session), c, 16.0, fee=2.0)

    body = client.get("/merchant/billing", headers=_mauth(m)).json()

    assert body["balance"] == 82.0
    assert body["feesPaid"] == 2.0
    kinds = [t["kind"] for t in body["transactions"]]
    assert "reward_fee" in kinds


def test_top_ups_carry_no_fee(client, session):
    m = _merchant(session)

    q = client.get("/merchant/billing/quote?amount=500", headers=_mauth(m)).json()

    assert (q["credit"], q["fee"], q["total"]) == (500.0, 0.0, 500.0)


# ── The monthly cap ──────────────────────────────────────────────────────────

def test_the_cap_counts_only_this_months_rewards(session):
    m = _merchant(session)
    c = _campaign(session, m)
    u = _member(session)
    _approved(session, u, c, 100.0, fee=12.5)
    _approved(session, u, c, 250.0, when=datetime.utcnow() - timedelta(days=40))

    assert rewards.month_rewards(m.id, session) == 100.0    # fee doesn't count


def test_a_brand_past_its_cap_still_takes_receipts(client, session):
    m = _merchant(session, tier="starter")                  # £300 cap
    c = _campaign(session, m)
    _approved(session, _member(session, 1), c, 300.0)

    assert _upload(client, _member(session, 2), c).status_code == 201


def test_rewards_within_the_cap_pay_the_plan_fee(session):
    m = _merchant(session, tier="starter")
    c = _campaign(session, m)
    _approved(session, _member(session, 1), c, 100.0)

    assert rewards.fee_for(m, 20.0, session) == 2.5          # 12.5%


def test_rewards_past_the_cap_pay_the_pay_as_you_go_fee(session):
    m = _merchant(session, tier="starter")
    c = _campaign(session, m)
    _approved(session, _member(session, 1), c, 300.0)

    assert rewards.fee_for(m, 20.0, session) == 5.0          # 25%


def test_a_reward_crossing_the_cap_is_split(session):
    m = _merchant(session, tier="starter")
    c = _campaign(session, m)
    _approved(session, _member(session, 1), c, 290.0)

    # £10 inside at 12.5% (£1.25) + £10 above at 25% (£2.50)
    assert rewards.fee_for(m, 20.0, session) == 3.75


def test_repricing_an_approved_claim_does_not_count_it_twice(session):
    m = _merchant(session, tier="starter")
    c = _campaign(session, m)
    r = _approved(session, _member(session, 1), c, 300.0)

    assert rewards.fee_for(m, 300.0, session, exclude_receipt_id=r.id) == 37.5


def test_approving_past_the_cap_charges_the_higher_fee(client, session):
    m = _merchant(session, tier="starter")
    c = _campaign(session, m)                                # 20% cashback
    late = _upload(client, _member(session, 2), c).json()["id"]
    _approved(session, _member(session, 1), c, 300.0)

    client.post(f"/receipts/{late}/total", json={"total": 50.0}, headers=ADMIN)
    assert client.post(f"/receipts/{late}/verify", headers=ADMIN).status_code == 200
    r = session.get(Receipt, late)
    session.refresh(r)
    assert (r.amount, r.platform_fee) == (10.0, 2.5)


def test_scale_has_no_cap(session):
    m = _merchant(session, tier="scale")
    c = _campaign(session, m)
    _approved(session, _member(session, 1), c, 50000.0)

    assert rewards.fee_for(m, 20.0, session) == 2.5


def test_portal_shows_when_a_brand_is_past_its_cap(client, session):
    m = _merchant(session, tier="starter")
    c = _campaign(session, m)
    _approved(session, _member(session), c, 320.0)

    sub = client.get("/merchant/billing", headers=_mauth(m)).json()["subscription"]

    assert (sub["cap"], sub["capUsed"], sub["overCap"]) == (300.0, 320.0, True)
    assert sub["feeRate"] == 0.125 and sub["overFeeRate"] == 0.25
    assert "paused" not in client.get(f"/campaigns/{c.id}").json()


# ── Plans and launching a deal ───────────────────────────────────────────────

def test_the_plans(client):
    plans = {p["id"]: p for p in client.get("/merchant/plans").json()}

    assert [(p["fee"], p["cap"]) for p in plans.values()] == [
        (0.0, None), (29.0, 300.0), (69.0, 1200.0), (99.0, None)]
    assert [p["feeRate"] for p in plans.values()] == [0.25, 0.125, 0.125, 0.125]


def test_a_new_deal_defaults_to_20_percent_and_15_10_referrals(client, session):
    m = _merchant(session)
    m.website, m.categories, m.reference_status = "https://shop.example", '["Food"]', "ready"
    session.add(m)
    session.commit()

    res = client.post("/merchant/campaigns", headers=_mauth(m), json={"cardTitle": "Lunch"})
    assert res.status_code == 201, res.text
    body = res.json()
    assert (body["rate"], body["referralPctReferee"], body["referralPctReferrer"]) == \
        (20, 15, 10)

    client.post(f"/merchant/campaigns/{body['id']}/approve", headers=ADMIN)
    sub = session.get(CampaignSubmission, body["id"])
    session.refresh(sub)
    deal = session.get(Campaign, sub.campaign_id)
    assert deal.rate == 20
    assert (deal.referral_pct_referee, deal.referral_pct_referrer) == (15, 10)
    assert deal.referrals_enabled is True


def test_a_brand_can_launch_without_referrals(client, session):
    m = _merchant(session)
    m.website, m.categories, m.reference_status = "https://shop.example", '["Food"]', "ready"
    session.add(m)
    session.commit()

    body = client.post("/merchant/campaigns", headers=_mauth(m), json={
        "cardTitle": "Lunch", "rate": 10,
        "referralPctReferrer": 0, "referralPctReferee": 0}).json()
    client.post(f"/merchant/campaigns/{body['id']}/approve", headers=ADMIN)

    deal = session.exec(select(Campaign)).first()
    assert deal.rate == 10
    assert deal.referrals_enabled is False

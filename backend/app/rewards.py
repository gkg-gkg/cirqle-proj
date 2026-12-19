"""What a reward is worth, what Cirqle charges on it, and the monthly cap.

Since 2026-12 every reward is a percentage of what the member actually spent:

  • cashback        = receipt total × the deal's rate        (default 20%)
  • referral bonus  = the FRIEND's receipt total × a share,
                      on the friend's first purchase with the brand:
                        friend (referee)  15%   ← the bigger share
                        referrer          10%

On top of each reward the merchant pays Cirqle's fee
(payments.PLATFORM_FEE_RATE, 12.5%; 25% on Pay as you go), taken from the same
wallet as the reward itself. Founding brands don't pay it during their free year.

Starter and Growth each cover a set amount of rewards per calendar month at
their 12.5% fee (the "cap"). Past it nothing pauses: deals keep running and the
rest of that month's rewards carry the Pay as you go fee instead. A reward that
crosses the cap is split, each part at its own rate. The cap resets on the 1st.
"""
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from .cashback import APPROVED_STATUSES, _naive_utc
from .models import Campaign, Merchant, MerchantTransaction, Receipt, ReferralReward
from .payments import PAYG_FEE_RATE, PLATFORM_FEE_RATE, TIERS, month_start, tier_fee_rate

DEFAULT_CASHBACK_PCT = 20.0
DEFAULT_REFEREE_PCT = 15.0     # to the friend who bought
DEFAULT_REFERRER_PCT = 10.0    # to the member who referred them


def founding_active(merchant: Optional[Merchant], now: Optional[datetime] = None) -> bool:
    """Inside a founding brand's free year (no membership fee, no Cirqle fee)."""
    now = now or datetime.utcnow()
    return (merchant is not None and merchant.founding_until is not None
            and merchant.founding_until > now)


def fee_rate(merchant: Optional[Merchant]) -> float:
    """The fee this merchant pays on a reward paid right now."""
    if founding_active(merchant):
        return 0.0
    return tier_fee_rate(merchant.tier) if merchant is not None else PLATFORM_FEE_RATE


def fee_on(merchant: Optional[Merchant], amount: float) -> float:
    return round(amount * fee_rate(merchant), 2)


def share_of(total: float, pct: float) -> float:
    """pct% of a receipt total, in pounds."""
    return round(total * pct / 100.0, 2)


def readable_total(receipt: Receipt) -> Optional[float]:
    """The receipt's total in pounds, or None if we can't price from it.

    A total in another currency counts as unreadable: paying 20% of €80 as
    £16 would be wrong, so the admin types in the sterling figure instead.
    """
    if receipt.basket_total is None or receipt.basket_total <= 0:
        return None
    if receipt.basket_currency not in ("", "GBP"):
        return None
    return receipt.basket_total


def price_claim(receipt: Receipt, session: Session) -> bool:
    """Set this claim's cashback and fee. False if it can't be priced yet.

    A post claim is its total × the deal's rate; a repeat-visit claim its total
    × the deal's visit_pct. A claim with no deal (very old rows) is left as it is.
    """
    campaign = session.get(Campaign, receipt.campaign_id) if receipt.campaign_id else None
    if campaign is None:
        return True
    total = readable_total(receipt)
    if total is None:
        return False
    pct = campaign.visit_pct if receipt.claim_kind == "visit" else campaign.rate
    receipt.amount = share_of(total, pct)
    merchant = session.get(Merchant, campaign.merchant_id) if campaign.merchant_id else None
    # Re-pricing a claim already approved this month mustn't count it twice.
    receipt.platform_fee = fee_for(merchant, receipt.amount, session,
                                   exclude_receipt_id=receipt.id)
    return True


# ── The monthly cap ──────────────────────────────────────────────────────────

def month_rewards(merchant_id: int, session: Session, now: Optional[datetime] = None,
                  exclude_receipt_id: Optional[int] = None) -> float:
    """£ of rewards (cashback + referral bonuses) this brand has paid out since
    the 1st. Fees don't count towards the cap — it's about what members get."""
    start = month_start(now)
    campaign_ids = [c.id for c in session.exec(
        select(Campaign).where(Campaign.merchant_id == merchant_id)).all()]
    cashback = 0.0
    if campaign_ids:
        for r in session.exec(select(Receipt).where(
                Receipt.campaign_id.in_(campaign_ids),
                Receipt.status.in_(APPROVED_STATUSES))).all():
            # When it was approved; rows from before decision_at existed fall
            # back to the upload.
            if (r.id != exclude_receipt_id
                    and _naive_utc(r.decision_at or r.uploaded_at) >= start):
                cashback += r.amount
    bonuses = sum(w.amount for w in session.exec(select(ReferralReward).where(
        ReferralReward.merchant_id == merchant_id,
        ReferralReward.status.in_(("available", "paid")),
        ReferralReward.created_at >= start)).all())
    return round(cashback + bonuses, 2)


# Founding brands get the top tier, with its unlimited cap, for their free year.
FOUNDING_TIER = "scale"


def effective_tier(merchant: Merchant) -> str:
    """The tier this brand is treated as on right now."""
    return FOUNDING_TIER if founding_active(merchant) else (merchant.tier or "")


def wallet_balance(merchant_id: int, session: Session) -> float:
    """What's left in the brand's cashback wallet: every top-up (less refunds)
    minus every reward paid out of it, cashback and referral bonuses alike,
    with Cirqle's fee on each. One wallet since 2026-12-13; older rows tagged
    "referral" are simply part of the same pot now."""
    credit = sum(t.amount for t in session.exec(select(MerchantTransaction).where(
        MerchantTransaction.merchant_id == merchant_id,
        MerchantTransaction.kind.in_(("topup", "refund")))).all())
    deal_ids = session.exec(select(Campaign.id).where(Campaign.merchant_id == merchant_id)).all()
    cashback = sum(r.amount + r.platform_fee for r in session.exec(select(Receipt).where(
        Receipt.campaign_id.in_(deal_ids), Receipt.status.in_(APPROVED_STATUSES))).all()) if deal_ids else 0.0
    bonuses = sum(r.amount + r.platform_fee for r in session.exec(select(ReferralReward).where(
        ReferralReward.merchant_id == merchant_id,
        ReferralReward.status.in_(("available", "paid")))).all())
    return round(credit - cashback - bonuses, 2)


def monthly_cap(merchant: Merchant) -> Optional[float]:
    """This brand's cap, or None for no cap (Scale, or no plan at all)."""
    tier = TIERS.get(effective_tier(merchant))
    return tier["cap"] if tier else None


def fee_for(merchant: Optional[Merchant], amount: float, session: Session,
            already: float = 0.0, exclude_receipt_id: Optional[int] = None) -> float:
    """Cirqle's fee on a reward paid now. Within this month's cap it's the
    plan's rate; any part above it is charged at the Pay as you go rate.
    `already` is rewards being paid alongside this one but not yet stored."""
    if merchant is None or not fee_rate(merchant):
        return fee_on(merchant, amount)
    cap = monthly_cap(merchant)
    if cap is None:
        return fee_on(merchant, amount)
    used = month_rewards(merchant.id, session, exclude_receipt_id=exclude_receipt_id) + already
    within = max(0.0, min(amount, cap - used))
    return round(within * fee_rate(merchant) + (amount - within) * PAYG_FEE_RATE, 2)

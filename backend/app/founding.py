"""Founding brands: the emails that warn a free year is ending.

Run daily by scripts/send_founding_reminders.py. A brand still on a free plan
with no card gets one email at 30 days left, one at 7, and one the day it
ends. Adding a card, or choosing Pay as you go, stops them — that brand is
already sorted.
"""
from datetime import datetime
from typing import Optional

from sqlmodel import Session, select

from . import mailer
from .models import Merchant
from .payments import PAYG, TIERS

STAGES = (30, 7, 0)    # days left when each email goes out; 0 = it has ended


def due_stage(merchant: Merchant, now: datetime) -> Optional[int]:
    """The reminder this brand should get now, or None.

    Only the most urgent stage reached is sent, so a brand made founding with
    five days left gets the 7-day email and never a stale 30-day one.
    """
    if (merchant.founding_until is None or merchant.stripe_subscription_id
            or merchant.tier == PAYG):
        return None
    # An address we can't reach, or a brand that never set a password: skip,
    # as the monthly report does.
    if merchant.email_verified_at is None or merchant.must_set_password:
        return None
    # Whole days, rounded up: 6 days 23 hours left reads as "7 days".
    seconds = (merchant.founding_until - now).total_seconds()
    days_left = -(-seconds // 86400)
    if days_left < -7:
        return None    # ended long ago: an "it ended today" email would be wrong
    reached = [s for s in STAGES if days_left <= s]
    if not reached:
        return None
    stage = min(reached)
    if merchant.founding_reminded is not None and merchant.founding_reminded <= stage:
        return None
    return stage


def send_due_reminders(session: Session, now: Optional[datetime] = None,
                       dry_run: bool = False) -> dict:
    """Email every founding brand that's due one. Returns counts."""
    now = now or datetime.utcnow()
    sent = failed = 0
    for m in session.exec(select(Merchant).where(Merchant.founding_until.is_not(None))).all():
        stage = due_stage(m, now)
        if stage is None:
            continue
        tier = TIERS.get(m.tier or "")
        if dry_run:
            print(f"would email {m.email}: {stage} days left ({m.founding_until:%d %b %Y})")
            sent += 1
            continue
        ok = mailer.send_founding_reminder(
            m.email, m.business_name, m.founding_until, stage,
            tier["name"] if tier else "", tier["fee"] if tier else 0)
        if ok:
            # Only marked on success, so a failed send is retried tomorrow.
            m.founding_reminded = stage
            session.add(m)
            session.commit()
            sent += 1
        else:
            failed += 1
    return {"sent": sent, "failed": failed}

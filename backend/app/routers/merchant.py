"""Merchant portal endpoints (Phase 6).

Merchants aren't Cirqle users. An admin turns an *approved* MerchantApplication
into a `Merchant` login (POST /merchant, admin-gated) and hands the brand the
generated password. The merchant then signs in here to see real stats for their
deals (the `Campaign` rows linked by `merchant_id`) and to message the admin.

Merchant auth uses a JWT with a typ="merchant" claim (see security.py) so a
merchant token can't reach user endpoints and vice-versa.
"""
import csv
import io
import json
import secrets
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import (APIRouter, Depends, HTTPException, Request, Response,
                     UploadFile, File)
from sqlmodel import Session, select

from .. import mailer, passwords, tokens
from ..db import get_session
from ..models import (AdminMessageIn, BillingOut, BillingTxnOut, Campaign,
                      CampaignSubmission, CampaignSubmissionIn,
                      BenchmarkOut, IncrementalityOut,
                      CampaignSubmissionOut, CohortRow, CustomerOut,
                      CustomerSummary, MerchantCustomersOut, NetworkSummary,
                      PathStat, TreeNode,
                      DealEvent, DealStat, EmailIn,
                      Mention, MessageOut, ResetPasswordIn,
                      Merchant, MerchantApplication, MerchantAuthOut,
                      MerchantAcceptInviteIn, MerchantCreatedOut, MerchantCreateIn,
                      MerchantInviteOut, MerchantMessage,
                      MerchantMessageIn, MerchantMessageOut, MerchantOut,
                      MerchantProfileIn, MerchantProfileOut, MerchantSigninIn,
                      ReferenceReceiptOut,
                      CheckoutSessionOut, MerchantStats, MerchantThreadOut,
                      FoundingIn, PlanOut, RefundIn, SubscribeIn, SubscriptionOut,
                      TopUpQuote,
                      DealReferralsIn, DealVisitsIn,
                      MerchantTransaction, Receipt,
                      ReferralReward, ReferralStat, RejectSubmissionIn,
                      TaggedPostOut, TimePoint, TopUpIn, User)
from ..activity import log_activity
from ..benchmarks import compare
from ..customers import (build_customers, cohorts, incrementality,
                         network_summary, referral_tree, split_by_path,
                         summary as customer_summary)
from ..ratelimit import rate_limit
from ..receipt_verification import VerificationCallError, extract_reference_fields
from ..security import (create_merchant_token, get_current_merchant,
                        hash_password, verify_password)
from ..storage import (StorageError, delete_image, delete_receipt, media_type_for_key,
                       read_receipt, receipt_view_url, upload_image, upload_receipt)
from ..payments import (BILLING_ENABLED, FOUNDING_DAYS, PAYG, PAYG_FEE_RATE,
                        PAYG_LIST_FEE_RATE, TIERS,
                        TRIAL_DAYS, PaymentError, cancel_at_period_end,
                        create_portal_session, create_subscription_session,
                        create_topup_session, ensure_customer,
                        payments_configured, quote_topup, refund_topup,
                        tier_fee_rate)
from ..rewards import (effective_tier, fee_rate, founding_active, month_rewards,
                       wallet_balance)
from .auth import SENT_MESSAGE
from .campaigns import require_admin
from ..cashback import APPROVED_STATUSES

router = APIRouter(prefix="/merchant", tags=["merchant"])

_TIMESERIES_DAYS = 30
# Claims an admin has approved — same list cashback.py uses to decide a claim
# is owed, so a merchant's balance/refund room can't drift from what members
# are actually owed. Used to be a locally-defined ("confirmed", "paid") tuple
# that omitted "verified" (the status admin approval actually sets), which
# under-reported cashback given and let refunds be approved against an
# inflated available balance.
_CASHBACK_GIVEN = APPROVED_STATUSES
# Receipt currencies that count toward a merchant's revenue. "" is included
# because most UK receipts don't print a currency at all, and Cirqle trades in
# pounds — an explicit foreign code is the only thing worth excluding.
_REVENUE_CURRENCIES = ("", "GBP")


def _json_list(raw: str) -> list[str]:
    """Decode a JSON-encoded TEXT list column, tolerating bad/empty data."""
    try:
        val = json.loads(raw or "[]")
        return [str(x) for x in val] if isinstance(val, list) else []
    except (ValueError, TypeError):
        return []


def _merchant_out(m: Merchant) -> MerchantOut:
    return MerchantOut(
        id=m.id, email=m.email, businessName=m.business_name,
        applicationId=m.application_id, createdAt=m.created_at,
    )


def _message_out(msg: MerchantMessage) -> MerchantMessageOut:
    return MerchantMessageOut(
        id=msg.id, sender=msg.sender, kind=msg.kind,
        body=msg.body, createdAt=msg.created_at,
    )


# ── Merchant auth ──
@router.post("/signin", response_model=MerchantAuthOut,
             dependencies=[rate_limit("signin", limit=10, window=300)])
def signin(data: MerchantSigninIn, session: Session = Depends(get_session)):
    email = data.email.lower()
    m = session.exec(select(Merchant).where(Merchant.email == email)).first()
    if m is None:
        # Keep the timing the same as a real account — see auth.py signin.
        hash_password(data.password)
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    if awaiting_approval(session, m):
        raise HTTPException(
            status_code=403,
            detail=("Your account is waiting for approval. We'll email you a link "
                    "to set your password as soon as it's approved."))
    if m.must_set_password:
        raise HTTPException(
            status_code=403,
            detail=("Check your email for the invite link and set a password to "
                    "get started."))
    if not verify_password(data.password, m.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    if m.email_verified_at is None:
        raise HTTPException(
            status_code=403,
            detail="Please confirm your email address first - check your inbox.")
    return MerchantAuthOut(token=create_merchant_token(m), merchant=_merchant_out(m))


@router.get("/me", response_model=MerchantOut)
def me(merchant: Merchant = Depends(get_current_merchant)):
    return _merchant_out(merchant)


# ── Brand profile (how members see the brand in the app) ──
def _profile_out(m: Merchant) -> MerchantProfileOut:
    return MerchantProfileOut(
        id=m.id, email=m.email, businessName=m.business_name, bio=m.bio,
        categories=_json_list(m.categories), website=m.website,
        instagram=m.instagram, tiktok=m.tiktok, youtube=m.youtube,
        facebook=m.facebook, tips=m.tips, logoUrl=m.logo_url,
        createdAt=m.created_at, profileComplete=_profile_complete(m),
    )


def _profile_complete(m: Merchant) -> bool:
    """Brand name, website and at least one category — the minimum a deal
    needs (its brand comes from business_name) and what the short application
    no longer asks for."""
    return bool(m.business_name.strip() and m.website.strip() and _json_list(m.categories))


@router.get("/profile", response_model=MerchantProfileOut)
def get_profile(merchant: Merchant = Depends(get_current_merchant)):
    return _profile_out(merchant)


@router.patch("/profile", response_model=MerchantProfileOut)
def update_profile(data: MerchantProfileIn,
                   merchant: Merchant = Depends(get_current_merchant),
                   session: Session = Depends(get_session)):
    """Merchant edits their public brand profile. Only sent fields change."""
    if data.businessName is not None:
        name = data.businessName.strip()
        if not name:
            raise HTTPException(status_code=422, detail="Brand name can't be empty.")
        merchant.business_name = name
    if data.bio is not None:
        merchant.bio = data.bio.strip()
    if data.categories is not None:
        cats = [c.strip() for c in data.categories if c and c.strip()]
        merchant.categories = json.dumps(cats)
    if data.website is not None:
        merchant.website = data.website.strip()
    if data.instagram is not None:
        merchant.instagram = data.instagram.strip().lstrip("@")
    if data.tiktok is not None:
        merchant.tiktok = data.tiktok.strip().lstrip("@")
    if data.youtube is not None:
        merchant.youtube = data.youtube.strip().lstrip("@")
    if data.facebook is not None:
        merchant.facebook = data.facebook.strip().lstrip("@")
    if data.tips is not None:
        merchant.tips = data.tips.strip()
    session.add(merchant)
    session.commit()
    session.refresh(merchant)
    return _profile_out(merchant)


@router.post("/logo", response_model=MerchantProfileOut)
def upload_logo(image: UploadFile = File(...),
                merchant: Merchant = Depends(get_current_merchant),
                session: Session = Depends(get_session)):
    """Upload a brand logo (stored publicly, same as campaign images)."""
    try:
        url = upload_image(image)
    except StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    old_logo = merchant.logo_url
    merchant.logo_url = url
    session.add(merchant)
    session.commit()
    session.refresh(merchant)
    # New logo saved — drop the one it replaced from the bucket.
    if old_logo:
        delete_image(old_logo)
    return _profile_out(merchant)


# ── Reference receipt (Claude-vision verification) ──
# What every future claim on this merchant's campaigns is compared against
# for authenticity of origin. See app/receipt_verification.py. Not required
# at signup — gated instead at campaign submission, see submit_campaign below.
def _reference_out(merchant: Merchant) -> ReferenceReceiptOut:
    fields = json.loads(merchant.reference_fields) if merchant.reference_fields else None
    return ReferenceReceiptOut(
        referenceStatus=merchant.reference_status,
        referenceFields=fields,
        imageUrl=(receipt_view_url(merchant.reference_receipt_s3_key)
                  if merchant.reference_receipt_s3_key else None),
    )


@router.get("/reference-receipt", response_model=ReferenceReceiptOut)
def get_reference_receipt(merchant: Merchant = Depends(get_current_merchant)):
    return _reference_out(merchant)


@router.post("/reference-receipt", response_model=ReferenceReceiptOut)
def upload_reference_receipt(image: UploadFile = File(...),
                             merchant: Merchant = Depends(get_current_merchant),
                             session: Session = Depends(get_session)):
    """Upload/replace the ONE reference receipt every future claim on this
    merchant's campaigns is compared against. Runs the Claude extraction
    synchronously (a rare, deliberate action) so the merchant sees
    ready/needs_manual_fix immediately rather than having to poll."""
    try:
        key, _digest = upload_receipt(image)
    except StorageError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    old_key = merchant.reference_receipt_s3_key
    image_bytes = read_receipt(key)
    try:
        extracted = extract_reference_fields(image_bytes, media_type=media_type_for_key(key))
    except VerificationCallError as exc:
        print(f"reference receipt extraction failed for merchant {merchant.id}: {exc}")
        merchant.reference_receipt_s3_key = key
        merchant.reference_fields = None
        merchant.reference_status = "needs_manual_fix"
    else:
        merchant.reference_receipt_s3_key = key
        merchant.reference_fields = json.dumps(extracted.model_dump(exclude={"confidence"}))
        merchant.reference_status = "ready" if extracted.confidence >= 60 else "needs_manual_fix"

    session.add(merchant)
    session.commit()
    session.refresh(merchant)
    if old_key:
        delete_receipt(old_key)
    return _reference_out(merchant)


# ── Posts that tagged this merchant (from shoppers' claims) ──
@router.get("/posts", response_model=list[TaggedPostOut])
def tagged_posts(merchant: Merchant = Depends(get_current_merchant),
                 session: Session = Depends(get_session)):
    """Instagram posts shoppers tagged the brand in — the posts behind the
    receipts claimed against this merchant's deals — with engagement counts
    pulled from the scraped `Mention` rows when available."""
    campaign_ids = [
        c.id for c in session.exec(
            select(Campaign).where(Campaign.merchant_id == merchant.id)).all()
    ]
    if not campaign_ids:
        return []

    receipts = session.exec(
        select(Receipt).where(Receipt.campaign_id.in_(campaign_ids))
        .order_by(Receipt.uploaded_at.desc())
    ).all()

    out: list[TaggedPostOut] = []
    seen: set[str] = set()
    for r in receipts:
        if not r.post_id or r.post_id in seen:
            continue
        seen.add(r.post_id)
        m = session.get(Mention, r.post_id)     # the scraped post, if we have it
        out.append(TaggedPostOut(
            postId=r.post_id,
            imageUrl=(m.display_url if m else None),
            caption=(m.caption if m and m.caption else ""),
            ownerUsername=(m.owner_username if m and m.owner_username else ""),
            likes=(m.likes_count if m else None),
            comments=(m.comments_count if m else None),
            views=None,                          # IG photo posts have no view count
            url=(m.url if m else None),
            dealTitle=r.brand,
            date=(m.timestamp if m and m.timestamp else r.uploaded_at.isoformat()),
        ))
    return out


# ── Referral attribution: which members' posts drove other members' claims ──
@router.get("/referrals", response_model=list[ReferralStat])
def referrals(merchant: Merchant = Depends(get_current_merchant),
             session: Session = Depends(get_session)):
    """Claims referred by another member, grouped by referrer + campaign —
    the "top referring posts" view. Attribution only: `referredCashback` is
    the referred claims' own cashback value, not a reward paid to the
    referrer — no reward scheme exists yet (see Receipt.referred_by_user_id)."""
    campaigns = session.exec(
        select(Campaign).where(Campaign.merchant_id == merchant.id)).all()
    campaign_ids = [c.id for c in campaigns]
    if not campaign_ids:
        return []
    campaign_by_id = {c.id: c for c in campaigns}

    receipts = session.exec(
        select(Receipt).where(
            Receipt.campaign_id.in_(campaign_ids),
            Receipt.referred_by_user_id.is_not(None),
        )
    ).all()

    groups: dict[tuple[int, int], list[Receipt]] = {}
    for r in receipts:
        groups.setdefault((r.referred_by_user_id, r.campaign_id), []).append(r)

    out: list[ReferralStat] = []
    for (referrer_id, campaign_id), group in groups.items():
        referrer = session.get(User, referrer_id)
        if referrer is None:
            continue
        camp = campaign_by_id[campaign_id]
        # Only claims that actually earned cashback count. A rejected or still-
        # clearing claim isn't a referral the merchant got anything from, and
        # counting it here while excluding it from `referredCashback` below made
        # the two figures disagree.
        credited = [r for r in group if r.status in _CASHBACK_GIVEN]
        if not credited:
            continue
        # The referrer's own claim on this campaign is the post that started
        # the chain — "the referrer's Mention for the originating post". Oldest
        # first: with several posts on one deal, the chain starts at the first.
        origin = session.exec(
            select(Receipt).where(
                Receipt.user_id == referrer_id,
                Receipt.campaign_id == campaign_id,
            ).order_by(Receipt.uploaded_at)
        ).first()
        mention = session.get(Mention, origin.post_id) if origin else None
        out.append(ReferralStat(
            referrerUserId=referrer_id,
            referrerHandle=referrer.instagram_handle or "",
            campaignId=campaign_id,
            brand=camp.brand,
            dealTitle=camp.card_title or camp.title or camp.brand,
            postId=(origin.post_id if origin else None),
            imageUrl=(mention.display_url if mention else None),
            claims=len(credited),
            referredCashback=round(sum(r.amount for r in credited), 2),
        ))
    out.sort(key=lambda s: s.claims, reverse=True)
    return out


MAX_REFERRAL_PCT = 50.0   # ceiling either side, against a fat finger


def _check_referral_pcts(referrer: float, referee: float) -> None:
    for pct in (referrer, referee):
        if pct < 0 or pct > MAX_REFERRAL_PCT:
            raise HTTPException(
                status_code=422,
                detail=f"Referral bonuses must be between 0% and {MAX_REFERRAL_PCT:.0f}%.")


@router.patch("/deals/{campaign_id}/referrals", response_model=DealStat)
def set_deal_referrals(campaign_id: int, data: DealReferralsIn,
                       merchant: Merchant = Depends(get_current_merchant),
                       session: Session = Depends(get_session)):
    """Turn referral bonuses on or off for one of this merchant's deals, and —
    when turning them on — set what each side is worth, as a % of the referred
    friend's first purchase (friend 15%, referrer 10% by default).

    Off by default, so funding the cashback wallet never silently enrols a deal
    the brand didn't choose. Switching it off stops future bonuses and leaves
    the stored amounts untouched, so turning them back on later remembers what
    was last configured rather than resetting to the defaults; ones already
    earned are money the member has, and are left alone either way.

    The range is checked here, not just suggested by the frontend — a request
    that skips the UI (or a stale client) can't set either side outside it.
    """
    campaign = session.get(Campaign, campaign_id)
    if campaign is None or campaign.merchant_id != merchant.id:
        raise HTTPException(status_code=404, detail="No such deal.")

    if data.enabled:
        _check_referral_pcts(data.referrerPct, data.refereePct)
        campaign.referral_pct_referrer = round(data.referrerPct, 2)
        campaign.referral_pct_referee = round(data.refereePct, 2)

    campaign.referrals_enabled = bool(data.enabled)
    session.add(campaign)
    session.commit()
    session.refresh(campaign)

    stats = _compute_stats(merchant, session)
    return next(d for d in stats.deals if d.campaignId == campaign_id)


@router.patch("/deals/{campaign_id}/visits", response_model=DealStat)
def set_deal_visits(campaign_id: int, data: DealVisitsIn,
                    merchant: Merchant = Depends(get_current_merchant),
                    session: Session = Depends(get_session)):
    """Let shoppers log a repeat visit to this deal without posting again.

    Off by default, like referral bonuses: funding a wallet must never enrol a
    deal the brand didn't choose. Switching it off stops new visit claims; ones
    already made are left alone, since that cashback is money the member has.
    """
    campaign = session.get(Campaign, campaign_id)
    if campaign is None or campaign.merchant_id != merchant.id:
        raise HTTPException(status_code=404, detail="No such deal.")
    if data.enabled:
        if data.pct < 0:
            raise HTTPException(status_code=422,
                                detail="A visit can't be worth less than nothing.")
        # A repeat visit paying more than posting would make posting the worse
        # option.
        if data.pct > campaign.rate:
            raise HTTPException(
                status_code=422,
                detail=f"A visit can't pay more than the deal's cashback ({campaign.rate:g}%).")
        campaign.visit_pct = round(data.pct, 2)
    campaign.visits_enabled = bool(data.enabled)
    session.add(campaign)
    session.commit()
    session.refresh(campaign)

    stats = _compute_stats(merchant, session)
    return next(d for d in stats.deals if d.campaignId == campaign_id)


# ── Billing: prepaid balance that funds shopper cashback ──
def _trial_available(merchant: Merchant) -> bool:
    """Whether this brand would get the free month if they subscribed now.

    One per brand, so it survives cancelling and coming back. The portal uses
    it to decide whether to advertise a trial; subscribe() applies the same
    test before asking Stripe for one, so the badge can never promise
    something the checkout then refuses.
    """
    # Founding brands have had their free year; the month isn't stacked on top.
    return TRIAL_DAYS > 0 and not merchant.trial_used and merchant.founding_until is None


def _founding_active(merchant: Merchant) -> bool:
    """Inside a founding brand's free year (membership free, no card)."""
    return founding_active(merchant)


def _has_membership(merchant: Merchant) -> bool:
    """Paid up, or a founding brand inside their free year. The one test for
    "may use the paid features" — deals and top-ups both ask it."""
    return merchant.subscription_status == "active" or _founding_active(merchant)


def _subscription_out(merchant: Merchant, session: Session) -> SubscriptionOut:
    """The merchant's plan state, including how much of this month's rewards
    cap is used."""
    tier = TIERS.get(effective_tier(merchant))   # founding = Scale for the year
    founding = _founding_active(merchant)
    if (merchant.founding_until is not None and not founding
            and not merchant.stripe_subscription_id and merchant.tier != PAYG):
        tier = None       # free year over, no plan chosen: back to choosing one
    if not tier:
        # No tier: either never subscribed ("none") or cancelled — keep the
        # real status so the portal can say which.
        return SubscriptionOut(status=merchant.subscription_status or "none",
                               trialAvailable=_trial_available(merchant),
                               founding=founding,
                               foundingUntil=merchant.founding_until if founding else None)
    used = month_rewards(merchant.id, session)
    cap = tier["cap"]
    later = (TIERS.get(merchant.tier or "")
             if founding and (merchant.stripe_subscription_id or merchant.tier == PAYG) else None)
    return SubscriptionOut(
        tier=effective_tier(merchant),
        planName=tier["name"],
        status="active" if _has_membership(merchant) else merchant.subscription_status,
        fee=tier["fee"],
        cap=cap,
        capUsed=used,
        overCap=cap is not None and used >= cap,
        overFeeRate=PAYG_FEE_RATE if cap is not None else 0,
        overListFeeRate=PAYG_LIST_FEE_RATE if cap is not None else None,
        feeRate=fee_rate(merchant),
        renewsAt=merchant.current_period_end,
        canTopUp=_has_membership(merchant),
        trialing=merchant.trialing,
        trialAvailable=_trial_available(merchant),
        founding=founding,
        foundingUntil=merchant.founding_until if founding else None,
        laterPlanName=later["name"] if later else "",
        laterFee=later["fee"] if later else 0,
        listFeeRate=None if founding else tier.get("list_fee_rate"),
        onStripePlan=bool(merchant.stripe_subscription_id),
        switchingToPayg=merchant.next_tier == PAYG,
    )


def _billing(merchant: Merchant, session: Session) -> BillingOut:
    txn_rows = session.exec(
        select(MerchantTransaction)
        .where(MerchantTransaction.merchant_id == merchant.id)
    ).all()
    campaign_ids = [
        c.id for c in session.exec(
            select(Campaign).where(Campaign.merchant_id == merchant.id)).all()
    ]
    receipts = session.exec(
        select(Receipt).where(Receipt.campaign_id.in_(campaign_ids))
    ).all() if campaign_ids else []

    # One cashback wallet pays cashback and referral bonuses alike. Rows from
    # before 2026-12-13 tagged "referral" are part of the same pot now.
    topped = round(sum(t.amount for t in txn_rows if t.kind == "topup"), 2)

    given = [r for r in receipts if r.status in _CASHBACK_GIVEN]
    cashback_given = round(sum(r.amount for r in given), 2)
    pending = round(sum(r.amount for r in receipts if r.status == "pending"), 2)

    bonuses = session.exec(
        select(ReferralReward).where(
            ReferralReward.merchant_id == merchant.id,
            ReferralReward.status.in_(("available", "paid")),
        )
    ).all()
    referral_paid = round(sum(r.amount for r in bonuses), 2)

    # Cirqle's fee rides on each reward and comes out of the same wallet.
    cash_fees = round(sum(r.platform_fee for r in given), 2)
    ref_fees = round(sum(w.platform_fee for w in bonuses), 2)
    balance = wallet_balance(merchant.id, session)

    # Each historic fee has its own row; `fee` on a top-up row is context for
    # that top-up, so counting both would double it.
    fees_paid = round(sum(t.amount for t in txn_rows
                          if t.kind in ("platform_fee", "subscription"))
                      + cash_fees + ref_fees, 2)

    _LABELS = {"topup": "Account top-up", "platform_fee": "Platform fee",
               "subscription": "Membership fee", "refund": "Refund to card"}
    txns = [BillingTxnOut(kind=t.kind, amount=round(t.amount, 2),
                          description=t.description or _LABELS.get(t.kind, "Charge"),
                          date=t.created_at) for t in txn_rows]
    txns += [BillingTxnOut(kind="cashback", amount=-round(r.amount, 2),
                           description=f"Cashback - {r.brand}", date=r.uploaded_at)
             for r in given]
    txns += [BillingTxnOut(kind="referral", amount=-round(w.amount, 2),
                           description="Referral bonus", date=w.created_at)
             for w in bonuses]
    txns += [BillingTxnOut(kind="reward_fee", amount=-round(x.platform_fee, 2),
                           description="Cirqle fee", date=date)
             for x, date in
             [(r, r.uploaded_at) for r in given] + [(w, w.created_at) for w in bonuses]
             if x.platform_fee > 0]
    txns.sort(key=lambda t: t.date, reverse=True)

    return BillingOut(
        balance=balance, totalToppedUp=topped, cashbackGiven=cashback_given,
        referralPaid=referral_paid, pendingCashback=pending, feesPaid=fees_paid,
        subscription=_subscription_out(merchant, session), transactions=txns,
    )


@router.get("/billing", response_model=BillingOut)
def billing(merchant: Merchant = Depends(get_current_merchant),
            session: Session = Depends(get_session)):
    return _billing(merchant, session)


# ── Plans, subscriptions and the card on file ─────────────────────────────────
@router.get("/plans", response_model=list[PlanOut])
def plans():
    """The membership tiers. Public — the plans grid on contact.html reads this,
    so the marketing page and the billing portal can never drift apart."""
    # trialDays is the offer, not this brand's entitlement — the endpoint is
    # unauthenticated and has nobody to check. Whether a given brand still
    # has their free month is on SubscriptionOut.trialAvailable.
    return [PlanOut(id=key, name=t["name"], fee=t["fee"], cap=t["cap"],
                    feeRate=tier_fee_rate(key), listFeeRate=t.get("list_fee_rate"),
                    blurb=t["blurb"], trialDays=TRIAL_DAYS if t["lookup_key"] else 0)
            for key, t in TIERS.items()]


def _require_payments():
    if not payments_configured():
        raise HTTPException(status_code=503, detail="Card payments aren't set up yet.")


@router.post("/billing/subscribe", response_model=CheckoutSessionOut)
def subscribe(data: SubscribeIn, request: Request,
              merchant: Merchant = Depends(get_current_merchant),
              session: Session = Depends(get_session)):
    """Start (or switch to) a membership plan.

    Stripe Checkout collects the card and billing address and starts the
    subscription in one hosted step — this is where a brand's card first
    reaches us, right after the admin approves them.
    """
    _require_payments()
    if data.tier not in TIERS or not TIERS[data.tier]["lookup_key"]:
        raise HTTPException(status_code=422, detail="Unknown plan.")
    with_trial = _trial_available(merchant)
    # A founding brand adding their card early is charged from the day their
    # free year ends. Stripe needs a trial end at least 48h out; inside that,
    # the year is all but over and billing simply starts now.
    trial_end = None
    if (_founding_active(merchant)
            and merchant.founding_until > datetime.utcnow() + timedelta(days=2)):
        trial_end = merchant.founding_until
    try:
        customer_id = ensure_customer(merchant, session)
        url = create_subscription_session(merchant, data.tier, customer_id,
                                          request.headers.get("origin", ""),
                                          with_trial=with_trial, trial_end=trial_end)
    except PaymentError:
        raise HTTPException(status_code=502, detail="Could not start checkout. Please try again.")
    if with_trial:
        # Spent at session creation, not on the webhook. Abandoning the
        # checkout therefore costs the brand their free month, which is the
        # safer way round: marking it only on the webhook leaves a window
        # where two sessions opened together both carry a trial. If that
        # trade-off ever bites, the fix is to reserve it here and release it
        # on checkout.session.expired rather than to move the write.
        merchant.trial_used = True
        session.add(merchant)
        session.commit()
    return CheckoutSessionOut(url=url)


@router.post("/billing/payg", response_model=BillingOut)
def choose_payg(merchant: Merchant = Depends(get_current_merchant),
                session: Session = Depends(get_session)):
    """Move to Pay as you go: no monthly fee and no card, a bigger Cirqle fee
    on each reward.

    From a paid plan the move waits for the end of the period already paid
    for: Stripe stops it renewing and the webhook switches them then. With no
    paid plan (new, cancelled, or a founding brand choosing for after their
    free year) it happens now.
    """
    if merchant.stripe_subscription_id:
        if merchant.next_tier != PAYG:
            _require_payments()
            try:
                cancel_at_period_end(merchant.stripe_subscription_id)
            except PaymentError:
                raise HTTPException(status_code=502, detail="Could not change your plan. Please try again.")
            merchant.next_tier = PAYG
    else:
        merchant.tier = PAYG
        merchant.subscription_status = "active"
        merchant.next_tier = ""
    session.add(merchant)
    session.commit()
    log_activity(session, "Chose Pay as you go", merchant.business_name or merchant.email)
    return _billing(merchant, session)


@router.post("/billing/portal", response_model=CheckoutSessionOut)
def billing_portal(request: Request,
                   merchant: Merchant = Depends(get_current_merchant),
                   session: Session = Depends(get_session)):
    """Open Stripe's Billing Portal — update the card, change the billing
    address, download invoices, switch or cancel the plan."""
    _require_payments()
    if not merchant.stripe_customer_id:
        raise HTTPException(status_code=409, detail="Choose a plan first.")
    try:
        url = create_portal_session(merchant.stripe_customer_id,
                                    request.headers.get("origin", ""))
    except PaymentError:
        raise HTTPException(status_code=502, detail="Could not open the billing portal.")
    return CheckoutSessionOut(url=url)


# ── Prepaid top-ups ───────────────────────────────────────────────────────────
def _validate_topup(merchant: Merchant, amount: float) -> float:
    """Shared guard for the quote and the checkout, so a hand-crafted request
    can't skip the plan gate that the UI enforces."""
    if not _has_membership(merchant) or effective_tier(merchant) not in TIERS:
        raise HTTPException(
            status_code=409,
            detail="Choose a membership plan before adding credit.")
    credit = round(float(amount), 2)
    if credit <= 0:
        raise HTTPException(status_code=422, detail="Enter an amount above £0.")
    if credit > 100000:
        raise HTTPException(status_code=422, detail="That top-up is too large.")
    return credit


@router.get("/billing/quote", response_model=TopUpQuote)
def topup_quote(amount: float,
                merchant: Merchant = Depends(get_current_merchant),
                session: Session = Depends(get_session)):
    """What a top-up of `amount` will cost, before the merchant commits."""
    credit = _validate_topup(merchant, amount)
    return TopUpQuote(**quote_topup(credit))


@router.post("/billing/checkout", response_model=CheckoutSessionOut)
def billing_checkout(data: TopUpIn, request: Request,
                     merchant: Merchant = Depends(get_current_merchant),
                     session: Session = Depends(get_session)):
    """Start a Stripe Checkout for a prepaid top-up and return the hosted URL.

    The balance is credited by the webhook, never on the redirect.
    """
    _require_payments()
    credit = _validate_topup(merchant, data.amount)
    quote = quote_topup(credit)
    try:
        customer_id = ensure_customer(merchant, session)
        url = create_topup_session(merchant, quote, customer_id,
                                   request.headers.get("origin", ""))
    except PaymentError:
        raise HTTPException(status_code=502, detail="Could not start checkout. Please try again.")
    return CheckoutSessionOut(url=url)


# ── Merchant dashboard stats ──
def _spend(receipt: Receipt) -> Optional[float]:
    """What this claim is worth as revenue, or None if it can't be counted.

    Three ways a claim contributes nothing. It never cleared, so the merchant
    got no sale they're paying us for; the receipt's total was never legible, in
    which case it is missing rather than zero; or it is priced in a currency
    that isn't ours, and silently adding dollars to a pound total is worse than
    leaving them out. A blank currency counts — most UK receipts don't print
    one, and excluding them would throw away nearly every row.
    """
    if receipt.status not in _CASHBACK_GIVEN or receipt.basket_total is None:
        return None
    if receipt.basket_currency not in _REVENUE_CURRENCIES:
        return None
    return receipt.basket_total


def _compute_stats(merchant: Merchant, session: Session) -> MerchantStats:
    campaigns = session.exec(
        select(Campaign).where(Campaign.merchant_id == merchant.id)
    ).all()
    campaign_ids = [c.id for c in campaigns]

    if not campaign_ids:
        return MerchantStats(
            dealsCount=0, views=0, clicks=0, claims=0, cashbackGiven=0.0,
            pendingCashback=0.0, conversion=0.0,
            timeseries=_empty_timeseries(), deals=[],
        )

    events = session.exec(
        select(DealEvent).where(DealEvent.campaign_id.in_(campaign_ids))
    ).all()
    receipts = session.exec(
        select(Receipt).where(Receipt.campaign_id.in_(campaign_ids))
    ).all()
    rewards = session.exec(
        select(ReferralReward).where(
            ReferralReward.campaign_id.in_(campaign_ids),
            ReferralReward.status.in_(("available", "paid")),
        )
    ).all()

    views = sum(1 for e in events if e.kind == "view")
    clicks = sum(1 for e in events if e.kind == "click")
    claims = len(receipts)
    cashback_given = round(
        sum(r.amount for r in receipts if r.status in _CASHBACK_GIVEN), 2)
    pending_cashback = round(
        sum(r.amount for r in receipts if r.status == "pending"), 2)
    conversion = round(claims / views * 100, 1) if views else 0.0

    # ── What the deals earned ──
    # Cashback is a flat per-campaign figure, so revenue can't be inferred from
    # it — it has to come off the receipts themselves. Coverage is measured
    # against credited claims only: a rejected claim isn't missing revenue, it
    # is a claim that was never worth any.
    spends = [s for s in (_spend(r) for r in receipts) if s is not None]
    credited = sum(1 for r in receipts if r.status in _CASHBACK_GIVEN)
    revenue = round(sum(spends), 2)
    average_basket = round(revenue / len(spends), 2) if spends else 0.0
    coverage = round(len(spends) / credited * 100, 1) if credited else 0.0

    referrals_paid = round(sum(w.amount for w in rewards), 2)
    fees_paid = round(sum(
        t.amount for t in session.exec(
            select(MerchantTransaction).where(
                MerchantTransaction.merchant_id == merchant.id,
                MerchantTransaction.kind.in_(("platform_fee", "subscription")),
            )
        ).all())
        + sum(r.platform_fee for r in receipts if r.status in _CASHBACK_GIVEN)
        + sum(w.platform_fee for w in rewards), 2)
    programme_cost = round(cashback_given + referrals_paid + fees_paid, 2)
    return_on_cashback = (round(revenue / programme_cost, 2)
                          if programme_cost else 0.0)
    discount_rate = round(programme_cost / revenue * 100, 1) if revenue else 0.0

    # ── Per-deal breakdown ──
    deals = []
    for c in campaigns:
        c_events = [e for e in events if e.campaign_id == c.id]
        c_receipts = [r for r in receipts if r.campaign_id == c.id]
        deals.append(DealStat(
            campaignId=c.id, brand=c.brand, title=c.card_title or c.title or c.brand,
            views=sum(1 for e in c_events if e.kind == "view"),
            clicks=sum(1 for e in c_events if e.kind == "click"),
            claims=len(c_receipts),
            cashback=round(sum(r.amount for r in c_receipts
                               if r.status in _CASHBACK_GIVEN), 2),
            referralsEnabled=c.referrals_enabled,
            referralPctReferrer=c.referral_pct_referrer,
            referralPctReferee=c.referral_pct_referee,
            referralsPaid=round(sum(w.amount for w in rewards
                                    if w.campaign_id == c.id), 2),
            revenue=round(sum(s for s in (_spend(r) for r in c_receipts)
                              if s is not None), 2),
            visitsEnabled=c.visits_enabled,
            visitPct=c.visit_pct,
            visitClaims=sum(1 for r in c_receipts if r.claim_kind == "visit"),
        ))

    return MerchantStats(
        dealsCount=len(campaigns), views=views, clicks=clicks, claims=claims,
        cashbackGiven=cashback_given, pendingCashback=pending_cashback,
        conversion=conversion,
        timeseries=_build_timeseries(events, receipts), deals=deals,
        revenue=revenue, averageBasket=average_basket, revenueCoverage=coverage,
        programmeCost=programme_cost, returnOnCashback=return_on_cashback,
        discountRate=discount_rate,
    )


def _empty_timeseries() -> list[TimePoint]:
    today = date.today()
    return [
        TimePoint(date=str(today - timedelta(days=n)), views=0, clicks=0, claims=0)
        for n in range(_TIMESERIES_DAYS - 1, -1, -1)
    ]


def _build_timeseries(events, receipts) -> list[TimePoint]:
    """Last 30 days of views/clicks/claims, one point per day (zero-filled)."""
    today = date.today()
    start = today - timedelta(days=_TIMESERIES_DAYS - 1)
    buckets = {str(start + timedelta(days=n)): {"views": 0, "clicks": 0, "claims": 0}
               for n in range(_TIMESERIES_DAYS)}

    for e in events:
        key = str(e.created_at.date())
        if key in buckets and e.kind in ("view", "click"):
            buckets[key][e.kind + "s"] += 1
    for r in receipts:
        key = str(r.uploaded_at.date())
        if key in buckets:
            buckets[key]["claims"] += 1

    return [TimePoint(date=d, **buckets[d]) for d in sorted(buckets)]


@router.get("/stats", response_model=MerchantStats)
def stats(merchant: Merchant = Depends(get_current_merchant),
          session: Session = Depends(get_session)):
    return _compute_stats(merchant, session)


# ── Merchant <-> admin messages ──
_POST_CAVEAT = ("Every receipt needs an Instagram post, so a customer who returns "
                "without posting isn't counted here. Treat these as a floor.")


@router.get("/customers", response_model=MerchantCustomersOut)
def customers(merchant: Merchant = Depends(get_current_merchant),
              session: Session = Depends(get_session)):
    """Who bought, how often, and whether they came back.

    Aggregates and per-person history for this merchant's own deals only — a
    merchant never sees that a member also shops somewhere else.
    """
    records = build_customers(merchant.id, session)
    today = date.today()

    paths = split_by_path(records, today)
    return MerchantCustomersOut(
        summary=CustomerSummary(**customer_summary(records, session, merchant.id,
                                                   today)),
        customers=[
            CustomerOut(
                userId=c.user_id, handle=c.handle, claims=c.claims, spend=c.spend,
                cashbackPaid=c.cashback, firstClaim=c.first, lastClaim=c.last,
                sticky=c.sticky, acquisition=c.acquisition,
                referredByHandle=c.referred_by_handle,
                referredCount=c.referred_count,
            ) for c in records
        ],
        cohorts=[CohortRow(**row) for row in cohorts(records, today)],
        byPath=[PathStat(path=name, **stats) for name, stats in paths.items()],
        caveat=_POST_CAVEAT,
    )


@router.get("/network", response_model=NetworkSummary)
def network(merchant: Merchant = Depends(get_current_merchant),
            session: Session = Depends(get_session)):
    """How this merchant's referral network is performing, and who is building it."""
    return NetworkSummary(**network_summary(
        build_customers(merchant.id, session), session, merchant.id))


@router.get("/customers/{user_id}/tree", response_model=TreeNode)
def customer_tree(user_id: int,
                  merchant: Merchant = Depends(get_current_merchant),
                  session: Session = Depends(get_session)):
    """Everyone this customer brought, and everyone they brought in turn.

    Built only from claims on this merchant's own deals, so a merchant learns
    who someone referred TO THEM and nothing about where else that member shops.
    A customer who has never bought here isn't theirs to look at — 404.
    """
    tree = referral_tree(build_customers(merchant.id, session), user_id)
    if tree is None:
        raise HTTPException(status_code=404, detail="Not one of your customers.")
    return TreeNode(**tree)


_INCREMENTALITY_BASIS = (
    "An estimate, not a lift study. It treats revenue from customers who are "
    "new to you on Cirqle as the incremental part - so it ignores any repeat "
    "custom your deals also created, and it can't know whether a 'new' customer "
    "had shopped with you before joining Cirqle.")


@router.get("/benchmarks", response_model=BenchmarkOut)
def benchmarks(merchant: Merchant = Depends(get_current_merchant),
               session: Session = Depends(get_session)):
    """How this merchant's retention compares to their category, or the industry."""
    return BenchmarkOut(**compare(merchant, session))


@router.get("/incrementality", response_model=IncrementalityOut)
def incrementality_estimate(merchant: Merchant = Depends(get_current_merchant),
                            session: Session = Depends(get_session)):
    """Roughly how much of the spend bought new custom. Clearly an estimate."""
    stats = _compute_stats(merchant, session)
    records = build_customers(merchant.id, session)
    return IncrementalityOut(
        **incrementality(records, stats.revenue, stats.programmeCost, date.today()),
        basis=_INCREMENTALITY_BASIS,
    )


@router.get("/customers.csv")
def customers_csv(merchant: Merchant = Depends(get_current_merchant),
                  session: Session = Depends(get_session)):
    """The customers table as a CSV, for a merchant who wants it in a spreadsheet.

    Same columns and the same limits as the portal — Instagram handle, never a
    name or an email — so exporting can't reveal more than the screen does.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["handle", "visits", "spend", "cashback_paid", "first_claim",
                     "last_claim", "regular", "found_you", "referred_by",
                     "people_referred"])
    for c in build_customers(merchant.id, session):
        writer.writerow([
            c.handle, c.claims, f"{c.spend:.2f}", f"{c.cashback:.2f}",
            c.first.isoformat(), c.last.isoformat(),
            "yes" if c.sticky else "no", c.acquisition,
            c.referred_by_handle, c.referred_count,
        ])

    filename = f"cirqle-customers-{date.today().isoformat()}.csv"
    return Response(
        content=buffer.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/messages", response_model=list[MerchantMessageOut])
def list_messages(merchant: Merchant = Depends(get_current_merchant),
                  session: Session = Depends(get_session)):
    """This merchant's thread. Marks admin replies as read."""
    msgs = session.exec(
        select(MerchantMessage)
        .where(MerchantMessage.merchant_id == merchant.id)
        .order_by(MerchantMessage.created_at)
    ).all()
    for msg in msgs:
        if msg.sender == "admin" and not msg.read_by_merchant:
            msg.read_by_merchant = True
            session.add(msg)
    session.commit()
    return [_message_out(m) for m in msgs]


@router.post("/messages", response_model=MerchantMessageOut, status_code=201)
def send_message(data: MerchantMessageIn,
                 merchant: Merchant = Depends(get_current_merchant),
                 session: Session = Depends(get_session)):
    """Merchant sends a message or a `deal_request` to the admin."""
    body = data.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Message can't be empty.")
    kind = data.kind if data.kind in ("message", "deal_request") else "message"
    msg = MerchantMessage(
        merchant_id=merchant.id, sender="merchant", kind=kind, body=body,
        read_by_admin=False, read_by_merchant=True,
    )
    session.add(msg)
    session.commit()
    session.refresh(msg)
    return _message_out(msg)


# ── Merchant-submitted campaigns (propose a deal -> admin approves/rejects) ──
def _submission_out(sub: CampaignSubmission) -> CampaignSubmissionOut:
    return CampaignSubmissionOut(
        id=sub.id, brand=sub.brand, cardTitle=sub.card_title, cardDesc=sub.card_desc,
        longDesc=sub.long_desc, category=sub.category, rate=sub.rate, earn=sub.earn,
        spendDesc=sub.spend_desc, expiry=sub.expiry, location=sub.location,
        brandUrl=sub.brand_url, terms=sub.terms,
        referralPctReferrer=sub.referral_pct_referrer,
        referralPctReferee=sub.referral_pct_referee, status=sub.status,
        rejectionReason=sub.rejection_reason, campaignId=sub.campaign_id,
        createdAt=sub.created_at,
    )


@router.post("/campaigns", response_model=CampaignSubmissionOut, status_code=201)
def submit_campaign(data: CampaignSubmissionIn,
                    merchant: Merchant = Depends(get_current_merchant),
                    session: Session = Depends(get_session)):
    """Merchant: propose a new deal. Stored as 'pending' for admin review.

    Gated on an active membership — a lapsed or unpaid account keeps read
    access to its stats but can't add new deals until billing is sorted.
    Also gated on a ready reference receipt — every claim on this deal will
    be checked against it, so a deal can't go live with nothing to compare
    against. Not required at signup; uploaded once and reused across every
    campaign this merchant runs (see POST /merchant/reference-receipt).
    """
    if not _profile_complete(merchant):
        raise HTTPException(
            status_code=400,
            detail="Complete your account (brand name, website and category) before submitting a deal.")
    if BILLING_ENABLED and not _has_membership(merchant):
        raise HTTPException(
            status_code=409,
            detail="An active membership plan is needed to submit new deals.")
    if merchant.reference_status != "ready":
        raise HTTPException(
            status_code=409,
            detail="Upload a reference receipt before submitting a deal.")
    title = data.cardTitle.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Give your deal a title.")
    if not 0 < data.rate <= 100:
        raise HTTPException(status_code=422, detail="Cashback must be between 1% and 100%.")
    _check_referral_pcts(data.referralPctReferrer, data.referralPctReferee)
    sub = CampaignSubmission(
        merchant_id=merchant.id, brand=merchant.business_name,
        card_title=title, card_desc=data.cardDesc.strip(),
        long_desc=data.longDesc.strip(), category=data.category.strip(),
        rate=data.rate, earn=data.earn.strip(), spend_desc=data.spendDesc.strip(),
        expiry=data.expiry.strip(), location="Online · UK",
        brand_url=data.brandUrl.strip(), terms=data.terms.strip(),
        referral_pct_referrer=data.referralPctReferrer,
        referral_pct_referee=data.referralPctReferee,
    )
    session.add(sub)
    session.commit()
    session.refresh(sub)
    return _submission_out(sub)


@router.get("/campaigns", response_model=list[CampaignSubmissionOut])
def list_my_submissions(merchant: Merchant = Depends(get_current_merchant),
                        session: Session = Depends(get_session)):
    """Merchant: their own submissions (newest first), with status + any reason."""
    subs = session.exec(
        select(CampaignSubmission)
        .where(CampaignSubmission.merchant_id == merchant.id)
        .order_by(CampaignSubmission.id.desc())
    ).all()
    return [_submission_out(s) for s in subs]


@router.get("/campaigns/admin", response_model=list[CampaignSubmissionOut],
            dependencies=[Depends(require_admin)])
def admin_list_submissions(status: str = "", session: Session = Depends(get_session)):
    """Admin: all merchant campaign submissions, newest first. Optional ?status=."""
    stmt = select(CampaignSubmission).order_by(CampaignSubmission.id.desc())
    if status:
        stmt = stmt.where(CampaignSubmission.status == status)
    return [_submission_out(s) for s in session.exec(stmt).all()]


def _campaign_from_submission(sub: CampaignSubmission) -> Campaign:
    """Build a live deal from an approved submission, attributed to the merchant."""
    return Campaign(
        brand=sub.brand,
        title=sub.card_title or sub.brand,
        card_title=sub.card_title or sub.brand,
        card_desc=sub.card_desc,
        long_desc=sub.long_desc,
        emoji="🛍️",
        category=sub.category,
        rate=sub.rate,
        earn=sub.earn,
        spend_desc=sub.spend_desc,
        expiry=sub.expiry or "Ongoing",
        location=sub.location or "Online · UK",
        brand_url=sub.brand_url,
        terms=sub.terms,
        merchant_id=sub.merchant_id,
        # The brand chose these at launch; 0% on both sides means no referrals.
        referral_pct_referrer=sub.referral_pct_referrer,
        referral_pct_referee=sub.referral_pct_referee,
        referrals_enabled=(sub.referral_pct_referrer > 0 or sub.referral_pct_referee > 0),
    )


@router.post("/campaigns/{sub_id}/approve", response_model=CampaignSubmissionOut,
             dependencies=[Depends(require_admin)])
def approve_submission(sub_id: int, session: Session = Depends(get_session)):
    """Admin: approve -> publish a live deal built from the submission."""
    sub = session.get(CampaignSubmission, sub_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Submission not found.")
    if sub.status == "approved":
        raise HTTPException(status_code=400, detail="Already approved.")

    c = _campaign_from_submission(sub)
    session.add(c)
    session.commit()
    session.refresh(c)

    sub.status = "approved"
    sub.campaign_id = c.id
    sub.rejection_reason = ""
    sub.reviewed_at = datetime.utcnow()
    session.add(sub)
    session.commit()
    session.refresh(sub)
    log_activity(session, "Approved campaign submission", f"{sub.brand} - {sub.card_title} → deal #{c.id}")
    return _submission_out(sub)


@router.post("/campaigns/{sub_id}/reject", response_model=CampaignSubmissionOut,
             dependencies=[Depends(require_admin)])
def reject_submission(sub_id: int, data: RejectSubmissionIn,
                      session: Session = Depends(get_session)):
    """Admin: reject with a reason the merchant will see in their portal."""
    sub = session.get(CampaignSubmission, sub_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="Submission not found.")
    reason = data.reason.strip()
    if not reason:
        raise HTTPException(status_code=422, detail="Give a reason for the rejection.")
    sub.status = "rejected"
    sub.rejection_reason = reason
    sub.reviewed_at = datetime.utcnow()
    session.add(sub)
    session.commit()
    session.refresh(sub)
    log_activity(session, "Rejected campaign submission", f"{sub.brand} - {sub.card_title}")
    return _submission_out(sub)


# ── Admin: create merchant logins + manage message threads ──
@router.post("", response_model=MerchantCreatedOut, status_code=201,
             dependencies=[Depends(require_admin)])
def create_merchant(data: MerchantCreateIn, session: Session = Depends(get_session)):
    """Admin: turn an approved application into a merchant login.

    No password is generated. The brand gets an emailed invite link and chooses
    their own password, which also proves they own the address — so a working
    password never has to be relayed by hand over chat or email.
    """
    app = session.get(MerchantApplication, data.applicationId)
    if app is None:
        raise HTTPException(status_code=404, detail="Application not found.")
    if app.status != "approved":
        raise HTTPException(status_code=400,
                            detail="Approve the application before creating a login.")
    return create_login_for_application(session, app)


def create_login_for_application(session: Session, app: MerchantApplication,
                                 founding: bool = False,
                                 send_invite=None) -> MerchantCreatedOut:
    """Create the merchant login for an application and email the invite.
    Shared by POST /merchant, approving an application (partners.py) and
    inviting from the merchant waitlist. `send_invite(merchant, raw_token)`
    swaps in a different email; the default is the plain invite."""
    email = (app.email or "").lower().strip()
    if not email:
        raise HTTPException(status_code=400, detail="Application has no email.")
    existing = session.exec(select(Merchant).where(Merchant.email == email)).first()
    # A sign-up already has its (locked) account: approving just sends the way in.
    if existing and not (existing.application_id == app.id and existing.must_set_password):
        raise HTTPException(status_code=409,
                            detail="A merchant login already exists for this email.")

    merchant = existing or Merchant(
        application_id=app.id, email=email,
        # Unusable until they set their own via the invite link. Random rather
        # than blank so no crafted input can ever match it.
        password_hash=hash_password(secrets.token_urlsafe(32)),
        # Usually blank now: the short application doesn't ask for the brand,
        # and the portal makes them fill it in (see _profile_complete).
        business_name=app.brand, must_set_password=True,
    )
    merchant.founding_until = (datetime.utcnow() + timedelta(days=FOUNDING_DAYS)) if founding else None
    session.add(merchant)
    session.commit()
    session.refresh(merchant)

    # Older applications were published as a deal on approval; attribute it.
    if app.campaign_id is not None:
        camp = session.get(Campaign, app.campaign_id)
        if camp is not None:
            camp.merchant_id = merchant.id
            session.add(camp)
            session.commit()

    raw = tokens.issue(session, "invite", "merchant", merchant.id)
    delivered = (send_invite(merchant, raw) if send_invite else
                 mailer.send_merchant_invite(
                     merchant.email, merchant.business_name or app.first_name, raw))

    log_activity(session, "Created merchant login", merchant.business_name or merchant.email)
    return MerchantCreatedOut(
        merchant=_merchant_out(merchant),
        inviteSent=delivered,
        message=(f"Invite emailed to {merchant.email}. They set their own "
                 f"password from the link; it expires in 7 days."),
    )


def awaiting_approval(session: Session, m: Merchant) -> bool:
    """True for an account made by a sign-up (merchant_waitlist.py) that no
    admin has approved yet. It can't sign in or be sent any password link."""
    if m.application_id is None:
        return False
    app = session.get(MerchantApplication, m.application_id)
    return app is not None and app.status != "approved"


# ── Setting and resetting a merchant password ────────────────────────────────
# Mirrors the member flow in auth.py: generic answers so the endpoints can't be
# used to find out which brands have accounts, single-use links, and a password
# change that signs every other device out.

@router.post("/set-password", response_model=MessageOut,
             dependencies=[rate_limit("reset", limit=10, window=3600)])
def set_password(data: ResetPasswordIn, session: Session = Depends(get_session)):
    """Redeem an invite link: choose a password and confirm the address.

    Reaching the inbox is what proves the address belongs to the brand, so this
    completes verification as well as setting the password.
    """
    token = tokens.redeem(session, data.token, "invite")
    if token is None or token.subject_type != "merchant":
        raise HTTPException(
            status_code=400,
            detail="This link is invalid or has expired. Ask us for a new one.")
    merchant = session.get(Merchant, token.subject_id)
    if merchant is None:
        raise HTTPException(status_code=400, detail="This link is no longer valid.")
    passwords.validate(data.newPassword, merchant.email)

    merchant.password_hash = hash_password(data.newPassword)
    merchant.password_changed_at = datetime.utcnow()
    merchant.email_verified_at = datetime.utcnow()
    merchant.must_set_password = False
    session.add(merchant)
    session.commit()
    return MessageOut(message="Password set. You can now sign in to the portal.")


def _invited_merchant(session: Session, token) -> Merchant:
    """The merchant an unused invite link belongs to, or a 400."""
    merchant = session.get(Merchant, token.subject_id) if token and token.subject_type == "merchant" else None
    if merchant is None or not merchant.must_set_password:
        raise HTTPException(
            status_code=400,
            detail="This link is invalid or has expired. Ask us for a new one.")
    return merchant


@router.get("/invite", response_model=MerchantInviteOut)
def invite_info(token: str, session: Session = Depends(get_session)):
    """Pre-fill the sign-up form from an invite link, without using it up."""
    merchant = _invited_merchant(session, tokens.peek(session, token, "invite"))
    app = session.get(MerchantApplication, merchant.application_id) if merchant.application_id else None
    return MerchantInviteOut(
        email=merchant.email, businessName=merchant.business_name or (app.brand if app else ""),
        firstName=app.first_name if app else "", lastName=app.last_name if app else "",
        phone=app.phone if app else "", heard=app.heard if app else "",
        website=merchant.website, categories=_json_list(merchant.categories))


@router.post("/accept-invite", response_model=MerchantAuthOut,
             dependencies=[rate_limit("reset", limit=10, window=3600)])
def accept_invite(data: MerchantAcceptInviteIn, session: Session = Depends(get_session)):
    """The invited brand's one sign-up form: their details, their brand's
    details and a password, all at once, and they're signed straight in.
    Reaching the inbox proves the address, so this verifies it too."""
    fields = {"businessName": "your brand name", "firstName": "your first name",
              "phone": "a phone number", "website": "your website"}
    for key, label in fields.items():
        if not getattr(data, key).strip():
            raise HTTPException(status_code=422, detail=f"Please give us {label}.")
    cats = [c.strip() for c in data.categories if c and c.strip()]
    if not cats:
        raise HTTPException(status_code=422, detail="Please pick at least one category.")
    # Check the link before the password so a bad link never reveals the rules.
    merchant = _invited_merchant(session, tokens.peek(session, data.token, "invite"))
    passwords.validate(data.newPassword, merchant.email)
    _invited_merchant(session, tokens.redeem(session, data.token, "invite"))

    merchant.business_name = data.businessName.strip()
    merchant.website = data.website.strip()
    merchant.categories = json.dumps(cats)
    merchant.password_hash = hash_password(data.newPassword)
    merchant.password_changed_at = datetime.utcnow()
    merchant.email_verified_at = datetime.utcnow()
    merchant.must_set_password = False
    session.add(merchant)
    # Their own details live on the application, alongside how they came in.
    app = session.get(MerchantApplication, merchant.application_id) if merchant.application_id else None
    if app is not None:
        app.brand = merchant.business_name
        app.website = merchant.website
        app.first_name = data.firstName.strip()
        app.last_name = data.lastName.strip()
        app.phone = data.phone.strip()
        if data.heard.strip():
            app.heard = data.heard.strip()
        session.add(app)
    session.commit()
    session.refresh(merchant)
    log_activity(session, "Merchant joined", merchant.business_name)
    return MerchantAuthOut(token=create_merchant_token(merchant), merchant=_merchant_out(merchant))


@router.post("/forgot-password", response_model=MessageOut,
             dependencies=[rate_limit("forgot", limit=5, window=3600)])
def forgot_password(data: EmailIn, session: Session = Depends(get_session)):
    """Email a reset link. Always answers the same way — see auth.py."""
    m = session.exec(select(Merchant).where(Merchant.email == data.email.lower())).first()
    if m is not None and not awaiting_approval(session, m):
        # An account still on its invite gets the invite resent instead: it
        # lasts longer, and "reset" makes no sense before a password exists.
        if m.must_set_password:
            raw = tokens.issue(session, "invite", "merchant", m.id)
            mailer.send_merchant_invite(m.email, m.business_name, raw)
        else:
            raw = tokens.issue(session, "reset_password", "merchant", m.id)
            mailer.send_merchant_reset(m.email, m.business_name, raw)
    return MessageOut(message=SENT_MESSAGE)


@router.post("/reset-password", response_model=MessageOut,
             dependencies=[rate_limit("reset", limit=10, window=3600)])
def reset_password(data: ResetPasswordIn, session: Session = Depends(get_session)):
    """Set a new password from a reset link, signing every device out."""
    token = tokens.redeem(session, data.token, "reset_password")
    if token is None or token.subject_type != "merchant":
        raise HTTPException(
            status_code=400,
            detail="This link is invalid or has expired. Request a new one.")
    merchant = session.get(Merchant, token.subject_id)
    if merchant is None:
        raise HTTPException(status_code=400, detail="This link is no longer valid.")
    passwords.validate(data.newPassword, merchant.email)

    merchant.password_hash = hash_password(data.newPassword)
    merchant.password_changed_at = datetime.utcnow()
    if merchant.email_verified_at is None:
        merchant.email_verified_at = datetime.utcnow()
    session.add(merchant)
    session.commit()
    return MessageOut(message="Password updated. You can now sign in.")


@router.post("/{merchant_id}/resend-invite", response_model=MessageOut,
             dependencies=[Depends(require_admin)])
def resend_invite(merchant_id: int, session: Session = Depends(get_session)):
    """Admin: send a fresh invite link (the old one expired or never arrived)."""
    merchant = session.get(Merchant, merchant_id)
    if merchant is None:
        raise HTTPException(status_code=404, detail="No such merchant.")
    raw = tokens.issue(session, "invite", "merchant", merchant.id)
    mailer.send_merchant_invite(merchant.email, merchant.business_name, raw)
    merchant.must_set_password = True
    session.add(merchant)
    session.commit()
    log_activity(session, "Resent merchant invite", merchant.business_name)
    return MessageOut(message=f"Invite resent to {merchant.email}.")


@router.post("/{merchant_id}/founding", response_model=MessageOut,
             dependencies=[Depends(require_admin)])
def set_founding(merchant_id: int, data: FoundingIn,
                 session: Session = Depends(get_session)):
    """Admin: make a brand a founding brand — membership free for FOUNDING_DAYS
    from today — or take it away (they then need a paid plan)."""
    merchant = session.get(Merchant, merchant_id)
    if merchant is None:
        raise HTTPException(status_code=404, detail="No such merchant.")
    name = merchant.business_name or merchant.email
    if data.founding:
        if merchant.subscription_status == "active" and merchant.stripe_subscription_id:
            # Free membership on top of a live paid one would keep charging them.
            raise HTTPException(status_code=409,
                                detail=f"{name} already pays for a plan - cancel it in Stripe first.")
        merchant.founding_until = datetime.utcnow() + timedelta(days=FOUNDING_DAYS)
        merchant.founding_reminded = None     # a fresh year gets fresh reminders
        message = f"{name} is a founding brand - membership free until {merchant.founding_until:%-d %b %Y}."
    else:
        merchant.founding_until = None
        merchant.founding_reminded = None
        if not merchant.stripe_subscription_id and merchant.tier != PAYG:
            merchant.tier = ""        # their free plan goes with it
        message = f"{name} is no longer a founding brand."
    session.add(merchant)
    session.commit()
    log_activity(session, "Founding brand" if data.founding else "Removed founding brand", name)
    return MessageOut(message=message)


@router.post("/{merchant_id}/refund", response_model=BillingOut,
             dependencies=[Depends(require_admin)])
def refund_balance(merchant_id: int, data: RefundIn,
                   session: Session = Depends(get_session)):
    """Return unused prepaid balance to the merchant's card (admin action).

    Refunds against their most recent top-ups, newest first, until the amount
    is covered — so each refund reverses a real charge. The balance itself is
    reduced by the `charge.refunded` webhook, keeping Stripe the source of
    truth rather than us guessing.
    """
    merchant = session.get(Merchant, merchant_id)
    if merchant is None:
        raise HTTPException(status_code=404, detail="No such merchant.")
    amount = round(float(data.amount), 2)
    if amount <= 0:
        raise HTTPException(status_code=422, detail="Enter an amount above £0.")

    available = wallet_balance(merchant.id, session)
    if amount > available:
        raise HTTPException(
            status_code=422,
            detail=f"They only have £{available:.2f} of unused balance.")

    topups = session.exec(
        select(MerchantTransaction)
        .where(MerchantTransaction.merchant_id == merchant_id,
               MerchantTransaction.kind == "topup")
        .order_by(MerchantTransaction.id.desc())
    ).all()

    remaining = amount
    for t in topups:
        if remaining <= 0:
            break
        if not t.stripe_ref:                 # pre-Stripe demo rows can't be refunded
            continue
        take = min(remaining, t.amount)
        try:
            refund_topup(t.stripe_ref, take)
        except PaymentError as exc:
            raise HTTPException(status_code=502, detail=f"Refund failed: {exc}")
        remaining = round(remaining - take, 2)

    if remaining > 0:
        raise HTTPException(
            status_code=409,
            detail=f"Could only refund £{amount - remaining:.2f} - the rest predates card payments.")

    log_activity(session, "Refunded merchant balance",
                 f"{merchant.business_name or merchant.email} - £{amount:.2f}")
    session.refresh(merchant)
    return _billing(merchant, session)


@router.get("/messages/admin", response_model=list[MerchantThreadOut],
            dependencies=[Depends(require_admin)])
def admin_list_threads(session: Session = Depends(get_session)):
    """Admin: every merchant's thread, most-unread first."""
    merchants = session.exec(select(Merchant)).all()
    threads = []
    for m in merchants:
        msgs = session.exec(
            select(MerchantMessage)
            .where(MerchantMessage.merchant_id == m.id)
            .order_by(MerchantMessage.created_at)
        ).all()
        unread = sum(1 for msg in msgs
                     if msg.sender == "merchant" and not msg.read_by_admin)
        threads.append(MerchantThreadOut(
            merchantId=m.id, businessName=m.business_name, email=m.email,
            unread=unread, messages=[_message_out(msg) for msg in msgs],
        ))
    threads.sort(key=lambda t: t.unread, reverse=True)
    return threads


@router.post("/messages/admin", response_model=MerchantMessageOut, status_code=201,
             dependencies=[Depends(require_admin)])
def admin_reply(data: AdminMessageIn, session: Session = Depends(get_session)):
    """Admin: reply to a merchant. Marks that merchant's inbound as read."""
    merchant = session.get(Merchant, data.merchantId)
    if merchant is None:
        raise HTTPException(status_code=404, detail="Merchant not found.")
    body = data.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="Message can't be empty.")

    inbound = session.exec(
        select(MerchantMessage).where(
            MerchantMessage.merchant_id == merchant.id,
            MerchantMessage.sender == "merchant",
            MerchantMessage.read_by_admin == False,  # noqa: E712
        )
    ).all()
    for msg in inbound:
        msg.read_by_admin = True
        session.add(msg)

    reply = MerchantMessage(
        merchant_id=merchant.id, sender="admin", kind="message", body=body,
        read_by_admin=True, read_by_merchant=False,
    )
    session.add(reply)
    session.commit()
    session.refresh(reply)
    log_activity(session, "Replied to merchant", merchant.business_name)
    return _message_out(reply)

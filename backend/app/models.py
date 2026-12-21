"""Database tables and the request/response shapes for the API.

`User` (table=True) is a real database table. The other classes are just the
JSON shapes we accept and return — kept separate so we never leak the password
hash to the browser.
"""
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, EmailStr
from sqlalchemy import UniqueConstraint
from sqlmodel import SQLModel, Field


class User(SQLModel, table=True):
    """A member account. New sign-ups land as `unverified` and cannot sign in
    until they click the link we email them, which makes them `approved`. The
    admin can still block one (`rejected`) on admin.html."""
    id: Optional[int] = Field(default=None, primary_key=True)
    first_name: str
    last_name: str
    email: str = Field(index=True, unique=True)
    password_hash: str
    # Case-insensitively unique among non-blank handles — enforced by a partial
    # index in the referral-attribution migration, not expressible as a plain
    # SQLModel Field(unique=True) since blank ("" = no handle set) must repeat.
    instagram_handle: str = ""
    # False when the member doesn't use Instagram and picked a Cirqle username
    # instead. The name still has to be unique (friends type it into a referral
    # claim), but it must never be matched to real Instagram posts.
    has_instagram: bool = True
    status: str = "unverified"                       # unverified -> approved / rejected
    # Null until they click the link we email at signup, which is also what
    # activates the account, so nobody signs in with a fake or mistyped address.
    email_verified_at: Optional[datetime] = None
    pending_email: str = ""                          # a requested new address, not yet confirmed
    # Bumped on every password change or reset. Login tokens carry this value,
    # so changing the password instantly invalidates every existing session.
    password_changed_at: datetime = Field(default_factory=datetime.utcnow)
    # ── Cashing out (Stripe Connect) ──
    # Paying a member real money means Stripe must verify who they are, so each
    # one gets their own Connect account. Stripe holds the identity and bank
    # details; we only mirror whether they're cleared to receive money.
    stripe_account_id: str = Field(default="", index=True)
    payouts_enabled: bool = False        # Stripe says we can send them money
    payout_details_submitted: bool = False   # they finished the onboarding form
    # Two accounts that are really one person, spotted through Stripe's own
    # identity checks — used to refuse a referral between them. Both are HASHES:
    # enough to compare two members, useless to anyone who reads the database.
    #   payout_fingerprint   -> Stripe's fingerprint for their bank account
    #   identity_fingerprint -> their verified name + date of birth
    payout_fingerprint: str = Field(default="", index=True)
    identity_fingerprint: str = Field(default="", index=True)
    # ── The referral competition (app/leaderboard.py) ──
    # Off by default: the handle was collected to credit referrals and match
    # posts, not to be ranked in public, so appearing is a decision the member
    # makes rather than one made for them.
    leaderboard_opt_in: bool = False
    # What to call them on the table. Lets someone compete without publishing
    # the Instagram handle they signed up with; "" falls back to the handle.
    display_name: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Payout(SQLModel, table=True):
    """One withdrawal of a member's cleared cashback to their bank.

    Created when the member withdraws; `amount` is the total of the receipts
    flipped to "paid" in that withdrawal, so the ledger and the money always
    agree. Stripe moves the money in two hops — a Transfer to their connected
    account, then Stripe's own payout to their bank — which is why "sent"
    (we've transferred) is a different state from the money actually landing.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True, foreign_key="user.id")
    amount: float = 0
    status: str = "sent"                 # sent -> paid / failed
    stripe_transfer_id: str = Field(default="", index=True)
    failure_reason: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)


class Mention(SQLModel, table=True):
    """One Instagram post that tags the brand, owned by one user.

    PK is the Instagram post id (a post has a single owner, so it maps to one
    user). `user_id` links it back to its owner — the standard "one table per
    kind of user data, keyed by user_id" pattern.
    """
    id: str = Field(primary_key=True)                    # Instagram post id
    user_id: int = Field(index=True, foreign_key="user.id")
    url: Optional[str] = None
    display_url: Optional[str] = None
    caption: Optional[str] = None
    timestamp: Optional[str] = None
    owner_username: Optional[str] = None
    owner_full_name: Optional[str] = None
    likes_count: Optional[int] = None
    comments_count: Optional[int] = None
    # Snapshot of the post owner's own profile at scrape time (best-effort — a
    # separate Apify profile lookup, not part of the brand-mentions scrape, so
    # it can be null if that lookup failed or hasn't run yet).
    follower_count_at_scrape: Optional[int] = None
    following_count_at_scrape: Optional[int] = None
    # Which OTHER accounts this post tags — JSON-encoded list[str] of
    # normalised handles (the same TEXT trick as Campaign.tags). This is how we
    # know which BRAND a post is about: tagging @cirqle.co.uk is what got the
    # post scraped at all, so it tells us nothing on its own.
    #
    # NULL and "[]" mean different things and the difference matters:
    #   NULL -> we never captured this post's tags (scraped before this column
    #           existed, or the member hasn't refreshed their feed since).
    #   "[]" -> we read the post and it tagged nobody.
    # Only the second is evidence. NULL never counts against a claim — see
    # app/brandtags.py.
    tagged_handles: Optional[str] = None
    scraped_at: datetime = Field(default_factory=datetime.utcnow)


class UserTrustScore(SQLModel, table=True):
    """This user's current Account Quality Score (see app/aqs.py) — a
    write-through cache/audit surface, one row per user, upserted whenever
    it's (re)computed. Not the source of truth for payout math: AQS is always
    recomputed live from Mention data wherever it's needed."""
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True, unique=True, foreign_key="user.id")
    aqs_score: float
    aqs_computed_at: datetime = Field(default_factory=datetime.utcnow)
    aqs_inputs_snapshot: str = "{}"   # JSON-encoded dict — same trick as Campaign.tags


class Campaign(SQLModel, table=True):
    """A cashback deal shown to everyone — the global catalog (Phase 3).

    Unlike `Mention` this is NOT keyed by user; it's shared content authored
    through the admin form. `tags` and `images` hold JSON-encoded lists as TEXT
    so the shape is identical on SQLite and Postgres (no DB-specific JSON type).
    Columns are the union of what `deal.html` and `browse.html` render.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    brand: str = ""
    title: str = ""            # long detail title (deal.html hero)
    card_title: str = ""       # short listing title (browse card)
    card_desc: str = ""        # short listing description (browse card)
    long_desc: str = ""        # deal.html desc2
    emoji: str = ""            # fallback thumbnail when no images yet
    category: str = ""
    # Cashback %: a post claim pays this share of the receipt's total (see
    # app/rewards.py). `earn` below is display text only since 2026-12.
    rate: float = 20
    earn: str = ""             # e.g. "£13.00" — illustrative, not what's paid
    spend_desc: str = ""       # deal.html desc, e.g. "on a £100 spend"
    total_paid: str = ""       # e.g. "£0 paid to members" — see scripts/zero_fake_campaign_stats.py
    members: str = ""          # e.g. "1.8k"
    claims: int = 0            # browse "claims" count
    expiry: str = ""           # "30 Jun 2026" / "Ongoing" / "New members only"
    location: str = ""         # e.g. "Online · UK"
    terms: str = ""            # HTML string
    brand_url: str = ""        # outbound shop link
    # Whether this deal pays referral bonuses. Off by default: a merchant opts a
    # deal in deliberately, so nobody is enrolled by simply funding the wallet.
    referrals_enabled: bool = False
    # Whether shoppers can log a repeat visit on this deal without posting about
    # it again. Off by default for the same reason as referrals above — funding
    # a wallet must never enrol a deal the brand didn't choose.
    #
    # `visit_pct` is what one of those pays, as a % of the visit's receipt
    # total — its own figure rather than `rate`, because a repeat visit is worth
    # something different to the merchant than a first one with a post
    # attached. Capped at `rate` (routers/merchant.py:set_deal_visits).
    # `visit_earn` is the flat £ it used to pay — SUPERSEDED 2026-12, unread.
    visits_enabled: bool = False
    visit_earn: float = 0
    visit_pct: float = 10.0
    # SUPERSEDED 2026-12 and no longer read: the flat £ each side used to be
    # paid. Kept so dropping the columns is a separate, deliberate migration.
    referral_reward_referrer: float = 1.0
    referral_reward_referee: float = 0.5
    # What THIS deal's referral bonus pays each side. Referral
    # bonuses are now a % of the referred friend's receipt total, on their FIRST
    # purchase with the brand. The FRIEND (referee) gets the bigger share and
    # the REFERRER the smaller one — 15% and 10% by default. Don't swap them.
    referral_pct_referrer: float = 10.0
    referral_pct_referee: float = 15.0
    bg: str = "var(--paper-deep)"
    tags: str = "[]"           # JSON-encoded list[str]
    images: str = "[]"         # JSON-encoded list[str] of image URLs
    # JSON list of {"name", "postcode", "lat", "lng"} — the brand's physical
    # stores, for "deals near me". Coordinates come from app/geo.py when the
    # deal is saved, so the browse page can measure distance without a lookup.
    stores: str = "[]"
    merchant_id: Optional[int] = Field(default=None, foreign_key="merchant.id")
    created_at: datetime = Field(default_factory=datetime.utcnow)

    # Performance cashback (see app/aqs.py). `earn` above stays the display
    # string used by every campaign; `base_cashback` is a separate decimal
    # used only when cashback_mode == "performance" — don't conflate the two.
    cashback_mode: str = "flat"                             # "flat" | "performance"
    base_cashback: Optional[float] = None
    expected_engagement_baseline: Optional[float] = None    # combined likes+comments; None -> DEFAULT_ENGAGEMENT_BASELINE
    max_multiplier: Optional[float] = None                  # None -> ENGAGEMENT_MULTIPLIER_CEILING_DEFAULT
    per_post_cap: Optional[float] = None                    # None -> no cap beyond the multiplier ceiling
    budget_total: Optional[float] = None
    budget_remaining: Optional[float] = None


class MerchantApplication(SQLModel, table=True):
    """A brand's partnership application, submitted from contact.html.

    Public (no user account needed) — merchants aren't Cirqle users. The admin
    reviews these on admin.html; approving creates the merchant login and emails
    the invite. Lifecycle: pending -> approved (login invited) or rejected.
    `campaign_id` is only set on older applications, which were published as a
    deal on approval before the form was shortened.
    `goals` holds a JSON-encoded list[str] as TEXT (same trick as Campaign.tags).
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    brand: str = ""
    website: str = ""
    category: str = ""
    cashback_rate: float = 0          # target cashback %, becomes the deal rate
    markets: str = ""
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    role: str = ""
    revenue: str = ""
    orders: str = ""
    aov: str = ""                     # avg order value (£), kept as text (may be blank)
    budget: str = ""
    timeline: str = ""
    goals: str = "[]"                 # JSON-encoded list[str]
    heard: str = ""
    message: str = ""
    status: str = "pending"           # pending -> approved / rejected
    tier: str = ""                    # plan they picked on the form ("" = enquiry only)
    kind: str = "application"         # "application" | "enquiry" (general question)
    campaign_id: Optional[int] = Field(default=None, foreign_key="campaign.id")
    created_at: datetime = Field(default_factory=datetime.utcnow)
    reviewed_at: Optional[datetime] = None


class WaitlistSignup(SQLModel, table=True):
    """Someone who joined the early-access waitlist on join.html.

    Public (no account) and deliberately tiny: first name + email. The page is
    standalone — nothing on the site links to it — and the admin reads the list
    on admin.html. Emails are stored lowercased and unique, so signing up twice
    is a harmless no-op.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    first_name: str
    email: str = Field(index=True, unique=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class MerchantWaitlistSignup(SQLModel, table=True):
    """A brand that joined the merchant waitlist on join-brands.html.

    The brand-side twin of WaitlistSignup: brand name + contact name + email,
    same rules (standalone page, read on admin.html, emails lowercased and
    unique so signing up twice is a no-op).
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    brand_name: str
    name: str
    email: str = Field(index=True, unique=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class MerchantBooking(SQLModel, table=True):
    """A brand asking for a 15-minute slot on book.html (pop in or video call).

    The page is linked from outreach emails only. starts_at is UTC. active_slot
    mirrors starts_at while the booking is pending or confirmed and is NULL once
    declined: its unique index is what stops two brands holding the same slot,
    while a declined slot frees up again (NULLs never clash).
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    brand_name: str
    name: str
    email: str = Field(index=True)
    meeting_type: str                     # "visit" | "call"
    address: str = ""                     # where to pop in (visits only)
    notes: str = ""
    starts_at: datetime = Field(index=True)
    active_slot: Optional[datetime] = Field(default=None, unique=True)
    status: str = Field(default="pending", index=True)   # pending | confirmed | declined
    meeting_link: str = ""                # video call link, set on confirm
    created_at: datetime = Field(default_factory=datetime.utcnow)
    responded_at: Optional[datetime] = None


class Receipt(SQLModel, table=True):
    """A cashback claim: a receipt a user uploaded for a deal (Phase 4 + 5).

    Per-user data keyed by `user_id` (like Mention). Doubles as the cashback
    ledger — every £ figure on the dashboard is derived from these rows, so no
    separate transactions table is needed. Lifecycle:
      pending (uploaded) -> confirmed (admin-verified) -> paid (withdrawn);  or rejected.
    `brand`/`amount` are snapshotted from the deal at upload so the claim stays
    correct even if the campaign is later edited. `image_key` is a private storage
    key (never a public URL; owner/admin view via short-lived presigned links).
    Every claim starts 'pending': nothing is auto-approved at upload, and the
    automated check below is advisory only — an admin still decides.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(index=True, foreign_key="user.id")
    # The Instagram post this claim proves. Empty on a visit claim, which is a
    # receipt with no post behind it — see `claim_kind`.
    post_id: str = Field(default="", index=True)
    # post  -> the original kind: a purchase backed by an Instagram post.
    # visit -> just the receipt. Earns less (the merchant sets how much, and
    #          only if they opt in), but counts fully towards the merchant's
    #          customer and retention figures.
    #
    # This exists because a claim used to require a post, which meant a regular
    # who came back four times without posting was recorded once. Every
    # retention number in customers.py was really measuring repeat POSTING.
    claim_kind: str = Field(default="post", index=True)
    campaign_id: Optional[int] = Field(default=None, foreign_key="campaign.id")
    brand: str = ""                                  # snapshot of the deal's brand
    # Cashback £. A post claim is priced from basket_total × the deal's rate
    # (app/rewards.py) — provisionally once the receipt is read, and for real
    # at approval. A visit claim the same way, at the deal's visit_pct.
    amount: float = 0
    # Cirqle's fee on this cashback (payments.PLATFORM_FEE_RATE), charged to
    # the merchant's wallet on top of `amount`. Fixed at approval; 0 for a
    # founding brand and for every claim approved before the fee existed.
    platform_fee: float = 0
    image_key: str                                   # private storage key
    image_sha256: str = ""                           # content hash, for duplicate detection
    status: str = "pending"                          # pending -> confirmed -> paid / rejected
    uploaded_at: datetime = Field(default_factory=datetime.utcnow)
    # ── Referral attribution (Phase 8) ──
    # Who this member says led them to the deal. `referred_by_handle` keeps the
    # handle exactly as they typed it: the id below is the truth, but the raw
    # text is what the member saw, so it's what a dispute has to be judged on.
    referred_by_user_id: Optional[int] = Field(default=None, foreign_key="user.id")
    referred_by_handle: str = ""
    # Whether the referrer's OWN claim on this deal is approved yet, recorded at
    # upload: "" no referral | pending (they claimed it, admin hasn't approved)
    # | verified (approved). Advisory — no reward exists yet, and the real gate
    # runs again when this claim confirms, since 'pending' can still become
    # 'verified' (or be rejected) long after upload.
    referral_status: str = ""
    # ── Brand-tag agreement ──
    # Whether the post behind this claim actually tags the brand whose deal it
    # claims, decided at upload from Mention.tagged_handles (see
    # app/brandtags.py for the values). Advisory and admin-facing: a real
    # contradiction is rejected outright at upload, so a stored claim never
    # holds "mismatch". "" on a visit claim, which has no post to check.
    tag_match: str = ""
    # ── Automated check (Phase 8) ──
    # Filled in the background shortly after upload by app/verify.py. Advisory
    # only for now: the admin still approves every claim, and these columns just
    # put the reading of the receipt in front of them. `check_data` holds the
    # extracted fields and the reasons as JSON TEXT (same trick as Campaign.tags)
    # so the shape is identical on SQLite and Postgres.
    check_status: str = ""                           # "" not run | ok | error
    check_score: int = 0                             # 0-100, how well it matches the deal
    check_data: str = "{}"                           # JSON: extracted fields + reasons
    checked_at: Optional[datetime] = None
    # ── What the receipt was worth, lifted out of check_data (Phase 9) ──
    # The same numbers the check already read, kept as real columns because
    # `check_data` is JSON stored as TEXT — deliberately, so the shape matches on
    # SQLite and Postgres — and TEXT cannot be summed or grouped portably. The
    # merchant's revenue figures are aggregates over these three.
    #
    # `basket_total` is what the customer SPENT; `amount` above is what the deal
    # PAID them back. Cashback stays a flat per-campaign figure, so the two are
    # independent: this column is the revenue side, and nothing about it changes
    # what anyone is owed.
    basket_total: Optional[float] = None             # £ printed on the receipt
    basket_currency: str = ""                        # ISO code, e.g. "GBP"; "" if none printed
    # What the receipt says, NOT when it was uploaded. Retention is measured
    # between purchases, and a member can upload three receipts in one sitting.
    # Left null when the date was illegible rather than falling back to the
    # upload time, which would quietly corrupt every interval computed from it.
    purchase_date: Optional[date] = None
    # The receipt's own order/transaction number, as printed. Indexed, NOT
    # unique yet — extraction can misread, and a unique constraint would reject
    # honest uploads while this is still advisory.
    receipt_number: str = Field(default="", index=True)

    # Performance-cashback audit trail, stamped at every admin approval (see
    # routers/receipts.py:_apply_shadow_scoring), flat campaigns included —
    # so there's real historical data to compare once a campaign flips to
    # "performance" mode. `shadow_payout` is what compute_payout WOULD return;
    # it's kept separate from `amount` (what the member is actually paid) so
    # the two are never ambiguous.
    aqs_score_at_approval: Optional[float] = None
    engagement_multiplier_at_approval: Optional[float] = None
    engagement_snapshot: Optional[str] = None        # JSON-encoded dict
    algorithm_version: Optional[str] = None
    shadow_payout: Optional[float] = None

    # ── Claude-vision verification (HITL) — see app/receipt_verification.py ──
    # Replaces the automated CHECK above as the primary background pipeline.
    # `verification_status` is descriptive metadata about the Claude decision
    # — it does NOT gate cashback on its own. `status` above is what actually
    # controls clearing (see cashback.py); the auto-approve path sets BOTH.
    ocr_fields: Optional[str] = None                 # JSON: {store_name, date, total, currency, line_items}
    image_hash: Optional[str] = None                 # perceptual hash (pHash), hex — fuzzy duplicate detection
    authenticity_score: Optional[float] = None        # 0.0-1.0: does this look like the same merchant?
    authenticity_detail: Optional[str] = None         # JSON: {matched_fields, mismatches, reasoning}
    purchase_match_score: Optional[float] = None       # 0.0-1.0: plausible purchase of the campaign's product?
    purchase_match_detail: Optional[str] = None        # JSON: {product_match, amount_plausible, date_plausible, reasoning}
    overall_score: Optional[float] = None              # 0.5*authenticity + 0.5*purchase_match
    # pending -> auto_approved | pending_admin_review -> admin_approved | admin_rejected
    verification_status: str = Field(default="pending", index=True)
    verification_error: Optional[str] = None           # set if the Claude call failed after its retry
    decision_source: Optional[str] = None               # "auto" | "admin"
    decision_at: Optional[datetime] = None
    cashback_triggered_at: Optional[datetime] = None    # idempotency guard for trigger_cashback_calculation


class Merchant(SQLModel, table=True):
    """A brand's login to the merchant portal (Phase 6).

    Merchants aren't `User`s — an admin creates this from an *approved*
    `MerchantApplication` and gives the brand the generated password. Their
    deals are the `Campaign` rows whose `merchant_id` points here, so the
    portal can show real per-merchant stats.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    application_id: Optional[int] = Field(default=None, foreign_key="merchantapplication.id")
    email: str = Field(index=True, unique=True)
    password_hash: str
    business_name: str = ""
    # ── Public brand profile (Phase 6b) — how members see the brand in the app ──
    bio: str = ""
    categories: str = "[]"       # JSON-encoded list[str] (same trick as Campaign.tags)
    website: str = ""
    instagram: str = ""          # handle, stored without the leading @
    tiktok: str = ""
    youtube: str = ""
    facebook: str = ""
    tips: str = ""               # tips the brand gives shoppers (free text)
    logo_url: str = ""           # public S3 URL of the uploaded logo
    # ── Billing (Stripe) ──
    # The Stripe Customer is the anchor every payment, card and invoice hangs
    # off. `tier` is "" until they pick a plan; the rest mirrors Stripe so the
    # portal can render without calling the API on every page load (webhooks
    # keep it in sync — Stripe stays the source of truth).
    stripe_customer_id: str = Field(default="", index=True)
    tier: str = ""                                   # "" | payg | starter | growth | scale
    # "payg" while a paid plan runs out its last period before moving to Pay
    # as you go (Stripe cancels it at period end; the webhook makes the move).
    next_tier: str = ""
    stripe_subscription_id: str = ""
    subscription_status: str = "none"                # none|active|past_due|canceled
    current_period_end: Optional[datetime] = None    # next renewal
    # The free first month is once per brand, not once per subscription —
    # without this a brand could cancel and resubscribe for another one every
    # month. Set when their first checkout session is created.
    trial_used: bool = False
    # Purely presentational. subscription_status deliberately reports a
    # trialing plan as "active", because for every permission question the two
    # are the same; this says which it really is, so the portal can write
    # "first charge" instead of "renews". Never gate access on it.
    trialing: bool = False
    # Founding brand: no membership fee until this date (None = not founding).
    # Set by the admin; while it's in the future the brand counts as on a plan
    # with no Stripe subscription and no card. Top-ups are still paid for.
    founding_until: Optional[datetime] = None
    # Smallest "days left" reminder already emailed for the current founding
    # year (30, 7 or 0 = ended); None = none yet. Reset whenever founding is
    # granted or removed. See app/founding.py.
    founding_reminded: Optional[int] = None
    # ── Email verification / password (mirrors User) ──
    email_verified_at: Optional[datetime] = None
    pending_email: str = ""
    password_changed_at: datetime = Field(default_factory=datetime.utcnow)
    # True between "admin created the account" and "merchant set their own
    # password" — the invite link is the only way in until they do.
    must_set_password: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)
    # ── Reference receipt (Claude-vision verification) ──
    # What every future claim on this merchant's campaigns is compared against
    # for authenticity of origin. Not required at signup — gated instead at
    # campaign submission (see submit_campaign), and reused across every
    # campaign they run, not re-uploaded per deal.
    reference_receipt_s3_key: Optional[str] = None
    reference_fields: Optional[str] = None        # JSON: {store_name, address, phone, vat_number, format_notes}
    reference_status: str = "pending_extraction"  # pending_extraction | ready | needs_manual_fix


class MerchantTransaction(SQLModel, table=True):
    """A prepaid credit top-up on a merchant's account (Phase 6b billing).

    Merchants pre-fund a balance that pays for shopper cashback. This table is
    the top-ups only; cashback spend is derived from the merchant's `Receipt`
    rows, and the live balance = sum(top-ups) - cashback given. (No real payment
    processor yet — a top-up is recorded, not charged.)
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    merchant_id: int = Field(index=True, foreign_key="merchant.id")
    # topup         -> credit added to the spendable balance (+)
    # platform_fee  -> the old 10% top-up fee (historic rows only; today's fee
    #                  rides on each reward — Receipt/ReferralReward.platform_fee)
    # subscription  -> a monthly plan fee (no credit)
    # refund        -> credit returned to their card (-)
    kind: str = "topup"
    # Historical only: until 2026-12-13 brands had a separate
    # "referral" wallet. There's one cashback wallet now and every row counts
    # toward it whatever this says (see rewards.wallet_balance).
    wallet: str = "cashback"
    amount: float = 0            # £ of credit (negative for a refund)
    fee: float = 0               # £ platform fee charged alongside a top-up
    description: str = ""
    # The Stripe Checkout Session id (cs_...) that funded this top-up. Empty for
    # the old demo rows. Indexed + used to guarantee a webhook retry can never
    # credit the same payment twice.
    stripe_ref: str = Field(default="", index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class DealEvent(SQLModel, table=True):
    """One tracked interaction with a deal — a page view or an outbound click.

    Append-only log (Phase 6). Fired from deal.html via a beacon; aggregated
    into the merchant dashboard. Public/anonymous — no user_id.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    campaign_id: int = Field(index=True, foreign_key="campaign.id")
    kind: str = Field(index=True)                     # "view" | "click"
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SiteView(SQLModel, table=True):
    """One page load anywhere on the public site (assets/pageview.js beacon).

    Anonymous, like DealEvent: no user_id, no IP. Counted on the admin page as
    "Site views"; `path` is kept so a per-page breakdown is possible later.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    path: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow, index=True)


class ReferralReward(SQLModel, table=True):
    """One side's bonus for a referral (Phase 8).

    A genuine referral pays twice: a share of the referred friend's purchase to
    the referrer (10% by default) and to the friend (15%). Both are created together once the REFERRED claim has cleared and
    every check in app/referrals.py has passed, and both come out of the
    merchant's cashback wallet.

    Each is a row of its own rather than money added onto a Receipt so cashback
    and referral money never blur together: the merchant's statement has to show
    them separately, and cancelling a bonus must not disturb anyone's cashback.
    A claim carries at most one reward of each kind — enforced by the unique
    (receipt_id, kind), which is what makes settling safe to re-run.
    """
    __table_args__ = (UniqueConstraint("receipt_id", "kind",
                                       name="uq_referralreward_receipt_kind"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    # Who is being paid — the referrer (smaller share) or the referee (bigger).
    user_id: int = Field(index=True, foreign_key="user.id")
    kind: str = Field(index=True)      # "referrer" | "referee"
    # The referred claim both bonuses hang off: B's purchase, which is the thing
    # that has to clear before either side is paid.
    receipt_id: int = Field(index=True, foreign_key="receipt.id")
    campaign_id: Optional[int] = Field(default=None, foreign_key="campaign.id")
    # Who funded it. Kept here rather than looked up through the campaign so the
    # reward still says who paid if the campaign is later edited or deleted.
    merchant_id: Optional[int] = Field(default=None, index=True,
                                       foreign_key="merchant.id")
    amount: float = 0
    # Cirqle's fee on this bonus, charged to the cashback wallet on top.
    platform_fee: float = 0
    # available -> in the member's wallet, withdrawable
    # paid      -> withdrawn to their bank
    # cancelled -> the referred claim was rejected after the fact
    status: str = Field(default="available", index=True)
    cancel_reason: str = ""
    created_at: datetime = Field(default_factory=datetime.utcnow)


class SeasonStanding(SQLModel, table=True):
    """One member's final place in one finished season of the referral competition.

    Written once, by whichever request first loads the season after its freeze
    date, and never recomputed. A running season is worked out fresh on every
    read and has no rows here at all.

    This table exists because a prize hangs off the table. Scores are counted
    from claims that clear on a delay, so a season's standings are still moving
    for days after the season ends — and a rank that keeps moving after someone
    has been told they won is the one thing this must never do.
    """
    __table_args__ = (UniqueConstraint("season", "user_id",
                                       name="uq_seasonstanding_season_user"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    season: str = Field(index=True)                  # e.g. "2026-Q3"
    user_id: int = Field(index=True, foreign_key="user.id")
    rank: int = 0
    score: int = 0                                   # referrals that season
    frozen_at: datetime = Field(default_factory=datetime.utcnow)


class MerchantMessage(SQLModel, table=True):
    """A message in a merchant<->admin thread (Phase 6).

    Merchants message the admin (general note or a `deal_request` to get more
    deals); the admin replies. One flat thread per merchant.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    merchant_id: int = Field(index=True, foreign_key="merchant.id")
    sender: str = "merchant"                          # "merchant" | "admin"
    kind: str = "message"                             # "message" | "deal_request"
    body: str = ""
    read_by_admin: bool = False
    read_by_merchant: bool = True                     # merchant has seen their own message
    created_at: datetime = Field(default_factory=datetime.utcnow)


class CampaignSubmission(SQLModel, table=True):
    """A deal a merchant proposes from the portal, awaiting admin review (Phase 6).

    On approve, a live `Campaign` is created from these fields (attributed to the
    merchant via `merchant_id`) and `campaign_id` links to it. On reject, the
    admin's `rejection_reason` is shown back to the merchant in their portal.
    Lifecycle: pending -> approved / rejected.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    merchant_id: int = Field(index=True, foreign_key="merchant.id")
    brand: str = ""              # snapshot of the merchant's business name
    card_title: str = ""
    card_desc: str = ""
    long_desc: str = ""
    category: str = ""
    rate: float = 20             # cashback %
    earn: str = ""               # e.g. "£10.00"
    # Referral bonus %s of the friend's first purchase; 0 on both = no referrals.
    referral_pct_referrer: float = 10.0
    referral_pct_referee: float = 15.0
    spend_desc: str = ""         # e.g. "on a £50 spend"
    expiry: str = ""
    location: str = ""
    brand_url: str = ""
    terms: str = ""
    status: str = "pending"      # pending -> approved / rejected
    rejection_reason: str = ""
    campaign_id: Optional[int] = Field(default=None, foreign_key="campaign.id")
    created_at: datetime = Field(default_factory=datetime.utcnow)
    reviewed_at: Optional[datetime] = None


class AdminActivity(SQLModel, table=True):
    """A log of admin actions (approve/reject applications + campaign submissions,
    verify/reject receipt claims, create merchant logins, reply to merchants).
    Shown as a scrollable feed at the bottom of admin.html."""
    id: Optional[int] = Field(default=None, primary_key=True)
    action: str = ""      # short label, e.g. "Approved campaign submission"
    detail: str = ""      # context, e.g. "Nike — 20% off summer (deal #14)"
    created_at: datetime = Field(default_factory=datetime.utcnow)


class AuthToken(SQLModel, table=True):
    """A single-use, expiring link token: email verification, password reset,
    and confirming a change of email address.

    One table serves both members and merchants — `subject_type` says which
    table `subject_id` points into, so neither login needs its own machinery.

    Only the SHA-256 *hash* of the token is stored, never the token itself. The
    raw token is effectively a temporary password, so this means a database leak
    can't be replayed to take over accounts — the same reasoning as
    `User.password_hash`.
    """
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str                                        # verify_email | reset_password | change_email
    subject_type: str                                # user | merchant
    subject_id: int = Field(index=True)
    token_hash: str = Field(index=True, unique=True)
    new_email: str = ""                              # change_email only: the address being moved to
    expires_at: datetime
    used_at: Optional[datetime] = None               # set the moment it's redeemed
    created_at: datetime = Field(default_factory=datetime.utcnow)



# ── What the browser sends ──
class SignupIn(BaseModel):
    firstName: str
    lastName: str
    email: EmailStr
    password: str
    instagramHandle: str
    # True when instagramHandle is a Cirqle username, not an Instagram account.
    noInstagram: bool = False


class SigninIn(BaseModel):
    email: EmailStr
    password: str


class ProfileUpdateIn(BaseModel):
    # Only fields the user is allowed to change. Optional -> PATCH semantics
    # (send just what you want to update; omitted fields are left untouched).
    firstName: Optional[str] = None
    lastName: Optional[str] = None
    email: Optional[EmailStr] = None
    instagramHandle: Optional[str] = None


class PasswordChangeIn(BaseModel):
    currentPassword: str
    newPassword: str


class EmailIn(BaseModel):
    """Used by forgot-password and resend-verification. Both always answer the
    same way whether or not the address exists, so this can't be used to work
    out who has an account."""
    email: EmailStr


class TokenIn(BaseModel):
    """A token lifted from an emailed link."""
    token: str


class ResetPasswordIn(BaseModel):
    token: str
    newPassword: str


class MerchantInviteOut(BaseModel):
    """What an invite link pre-fills on merchant-set-password.html."""
    email: str
    businessName: str = ""
    firstName: str = ""
    lastName: str = ""
    phone: str = ""
    heard: str = ""
    website: str = ""
    categories: list[str] = []


class MerchantAcceptInviteIn(BaseModel):
    """The whole sign-up form an invited brand submits: their details, their
    brand's details (everything "Complete your account" asks) and a password."""
    token: str
    newPassword: str
    businessName: str
    firstName: str
    lastName: str = ""
    phone: str
    heard: str = ""
    website: str
    categories: list[str]


class MessageOut(BaseModel):
    message: str


class TokenOut(BaseModel):
    """A replacement login token. Changing a password signs out every other
    device, so the device that made the change is handed a fresh token to carry
    on with rather than being logged out of the page it's sitting on."""
    token: str


# ── What the API returns (never includes the password hash) ──
class UserOut(BaseModel):
    firstName: str
    lastName: str
    email: EmailStr
    instagramHandle: str
    createdAt: Optional[datetime] = None
    # An address the user asked to move to but hasn't confirmed yet. "" when
    # there's nothing pending. Lets account.html show "confirm the link we sent
    # to X" instead of appearing to have ignored the change.
    pendingEmail: str = ""


class AuthOut(BaseModel):
    token: str
    user: UserOut


class VerifyOut(BaseModel):
    """Confirming the signup email signs the browser straight in."""
    message: str
    token: str
    user: UserOut


class SignupOut(BaseModel):
    """Signup response. No token: the email address isn't confirmed yet, so
    there is nothing to log the browser into."""
    status: str          # "unverified"
    message: str
    user: UserOut


# ── Instagram feed (Phase 2) ──
# A trimmed post shape: only the fields the feed page renders, so we never leak
# the rest of the raw scrape to the browser.
class FeedPost(BaseModel):
    id: Optional[str] = None
    url: Optional[str] = None
    displayUrl: Optional[str] = None
    caption: Optional[str] = None
    timestamp: Optional[str] = None
    ownerUsername: Optional[str] = None
    ownerFullName: Optional[str] = None
    likesCount: Optional[int] = None
    commentsCount: Optional[int] = None
    taggedHandles: list[str] = []   # accounts tagged besides @cirqle.co.uk (the brand)


class FeedRefreshOut(BaseModel):
    posts: list[FeedPost]
    updated: Optional[datetime] = None   # None when the user has no stored posts yet


# ── Campaigns (Phase 3) ──
class StoreIn(BaseModel):
    name: str = ""
    postcode: str


class CampaignIn(BaseModel):
    """The text fields the admin form sends (as a JSON payload alongside the
    uploaded image files). Every field is optional so PATCH can send a partial
    update — the router only applies the fields that were actually provided.
    """
    brand: Optional[str] = None
    title: Optional[str] = None
    cardTitle: Optional[str] = None
    cardDesc: Optional[str] = None
    longDesc: Optional[str] = None
    emoji: Optional[str] = None
    category: Optional[str] = None
    rate: Optional[float] = None
    earn: Optional[str] = None
    spendDesc: Optional[str] = None
    totalPaid: Optional[str] = None
    members: Optional[str] = None
    claims: Optional[int] = None
    expiry: Optional[str] = None
    location: Optional[str] = None
    terms: Optional[str] = None
    brandUrl: Optional[str] = None
    bg: Optional[str] = None
    tags: Optional[list[str]] = None
    stores: Optional[list[StoreIn]] = None   # replaces the whole list when sent
    cashbackMode: Optional[str] = None
    baseCashback: Optional[float] = None
    expectedEngagementBaseline: Optional[float] = None
    maxMultiplier: Optional[float] = None
    perPostCap: Optional[float] = None
    budgetTotal: Optional[float] = None   # budgetRemaining is system-managed, never admin-set directly
    referralPctReferrer: Optional[float] = None
    referralPctReferee: Optional[float] = None


class StoreOut(BaseModel):
    name: str = ""
    postcode: str
    lat: float
    lng: float


class GeoOut(BaseModel):
    postcode: str
    lat: float
    lng: float


class CampaignOut(BaseModel):
    id: int
    brand: str
    title: str
    cardTitle: str
    cardDesc: str
    longDesc: str
    emoji: str
    category: str
    rate: float
    earn: str
    spendDesc: str
    totalPaid: str
    members: str
    claims: int
    expiry: str
    location: str
    terms: str
    brandUrl: str
    bg: str
    tags: list[str]
    images: list[str]
    stores: list[StoreOut] = []
    cashbackMode: str = "flat"
    baseCashback: Optional[float] = None
    expectedEngagementBaseline: Optional[float] = None
    maxMultiplier: Optional[float] = None
    perPostCap: Optional[float] = None
    budgetTotal: Optional[float] = None
    budgetRemaining: Optional[float] = None
    referralsEnabled: bool = False   # does this deal pay a referral bonus on top of cashback?
    referralPctReferrer: float = 10.0    # % of the friend's purchase to the referrer
    referralPctReferee: float = 15.0    # % of the friend's purchase to the friend


class PostCampaignsOut(BaseModel):
    """The deals one Instagram post is allowed to claim, and why that list.

    Feeds the deal picker on receipt.html. `reason` is what the page tells the
    member — whether we narrowed the list to the brand they tagged, or couldn't
    and are showing everything.
    """
    reason: str                       # see app/brandtags.py
    taggedHandles: list[str] = []     # the accounts we read off the post
    campaigns: list[CampaignOut] = []


# ── Receipts / cashback (Phase 4 + 5) ──
# Receipts stay private on S3; the owner (and admin) view them via short-lived
# presigned URLs only.
class ReceiptOut(BaseModel):
    id: int
    postId: str
    campaignId: Optional[int] = None
    brand: str
    amount: float
    status: str
    uploadedAt: datetime
    imageUrl: Optional[str] = None   # presigned GET (owner viewing); None in local mode
    referredByHandle: str = ""
    referralStatus: str = ""         # "" | pending | verified (see Receipt.referral_status)


class AdminReceiptOut(BaseModel):
    """Admin review view — includes who submitted it + a short-lived image URL."""
    id: int
    userEmail: str
    userName: str
    postId: str
    brand: str
    amount: float
    status: str
    uploadedAt: datetime
    imageUrl: Optional[str] = None   # presigned GET, expires shortly
    # The £ total cashback is priced from; None = not read yet, so the claim
    # can't be approved until the admin types it in.
    basketTotal: Optional[float] = None
    # Automated check, for the reviewer to read alongside the image.
    checkStatus: str = ""            # "" not run | ok | error
    checkScore: int = 0
    checkSummary: str = ""           # one line: what the check made of it
    checkReasons: list[str] = []     # the individual findings, worst first
    # Did the post tag the brand whose deal this claims? See app/brandtags.py.
    tagMatch: str = ""


class AdminVerificationReceiptOut(BaseModel):
    """Admin view of one receipt's Claude-vision verification (see
    app/receipt_verification.py) — the manual-review and auto-approved queues."""
    id: int
    userEmail: str
    userName: str
    postId: str
    brand: str
    amount: float
    verificationStatus: str
    uploadedAt: datetime
    imageUrl: Optional[str] = None
    authenticityScore: Optional[float] = None
    authenticityDetail: Optional[dict] = None
    purchaseMatchScore: Optional[float] = None
    purchaseMatchDetail: Optional[dict] = None
    overallScore: Optional[float] = None
    redFlags: list[str] = []
    reason: str = ""                 # computed: why this landed in manual review


class ActivityItem(BaseModel):
    brand: str
    amount: float
    status: str
    date: datetime
    imageUrl: Optional[str] = None   # presigned link to the user's own receipt


class PayoutStatusOut(BaseModel):
    """Whether this member can be paid, and what's stopping them if not."""
    ready: bool                  # Stripe has cleared them to receive money
    detailsSubmitted: bool       # they finished the form (checks may still run)
    wallet: float                # £ cleared and available to withdraw
    minimum: float               # £ smallest withdrawal we allow
    canWithdraw: bool            # ready AND wallet >= minimum
    reason: str = ""             # plain-English blocker, when canWithdraw is false


class OnboardLinkOut(BaseModel):
    """A one-time Stripe-hosted link for identity + bank details."""
    url: str


class PayoutOut(BaseModel):
    id: int
    amount: float
    status: str
    createdAt: datetime
    failureReason: str = ""


class ReferralItemOut(BaseModel):
    """One referral on the member's dashboard. An unpaid one carries the reason,
    so a bonus that hasn't arrived can say what it's waiting for."""
    receiptId: int
    brand: str
    role: str            # referrer (earns 10%) | referee (earns 15%), by default
    handle: str          # the other member's Instagram handle
    amount: float
    status: str          # earned | waiting | cancelled
    reason: str = ""
    date: datetime


class AccountStats(BaseModel):
    """Real per-user dashboard numbers, all derived from the user's receipts."""
    totalEarned: float   # confirmed + paid, cashback + referral bonuses
    pending: float       # awaiting verification
    wallet: float        # confirmed, available to withdraw
    paidOut: float       # already withdrawn
    referralEarnings: float = 0   # of the above, £ earned by referring people
    referralCount: int = 0        # how many referrals have been credited
    # ── The referral competition (app/leaderboard.py) ──
    season: str = ""              # the season these two figures belong to
    seasonScore: int = 0          # referrals landed this season
    referralStreak: int = 0       # consecutive weeks with a referral clearing
    leaderboardOptIn: bool = False
    brandsUsed: int
    postsCount: int
    receiptsCount: int
    activity: list[ActivityItem]


# ── Merchant partnership applications ──
# ── The referral competition (Phase 10) ──
class LeaderboardEntry(BaseModel):
    """One row of the national table."""
    rank: int
    userId: int
    name: str            # display name, or @handle, or first name
    score: int           # referrals landed this season
    isYou: bool = False
    winsPrize: bool = False


class LeaderboardOut(BaseModel):
    """A season's table. `isFinal` is the difference between what the standings
    look like right now and what they will be paid on — a running season is
    recomputed on every read, a finished one is frozen."""
    season: str
    startsOn: date
    endsOn: date
    freezesOn: date
    isFinal: bool
    prizeAmount: float
    prizePlaces: int
    entrants: int
    top: list[LeaderboardEntry]
    # The member's own row, sent separately so someone outside the top 100 can
    # still see where they stand. Null when they have no referrals this season.
    you: Optional[LeaderboardEntry] = None
    optedIn: bool = False


class LeaderboardOptIn(BaseModel):
    optIn: bool
    # None leaves the current name alone, "" clears it back to the handle.
    displayName: Optional[str] = None


class MerchantApplicationIn(BaseModel):
    """What contact.html sends. The application is deliberately short — first
    name, work email, phone, how they heard — and everything else about the
    brand is collected in the merchant portal after they're approved (see
    MerchantProfileOut.profileComplete). The old long-form fields stay
    accepted so nothing that still sends them breaks."""
    firstName: str
    email: EmailStr
    brand: str = ""
    website: str = ""
    category: str = ""
    cashbackRate: float = 0
    lastName: str = ""
    markets: str = ""
    phone: str = ""
    role: str = ""
    revenue: str = ""
    orders: str = ""
    aov: str = ""
    budget: str = ""
    timeline: str = ""
    goals: list[str] = []
    heard: str = ""
    message: str = ""
    tier: str = ""                    # plan chosen on the plans grid ("" = none)
    kind: str = "application"         # "application" | "enquiry"


class MerchantApplicationOut(BaseModel):
    """The admin review view — the full application plus its status."""
    id: int
    brand: str
    website: str
    category: str
    cashbackRate: float
    markets: str
    firstName: str
    lastName: str
    email: str
    phone: str
    role: str
    revenue: str
    orders: str
    aov: str
    budget: str
    timeline: str
    goals: list[str]
    heard: str
    message: str
    status: str
    tier: str = ""
    kind: str = "application"
    campaignId: Optional[int] = None
    createdAt: datetime
    inviteSent: Optional[bool] = None   # set only on the approve response
    hasLogin: bool = False              # a merchant account exists for this application


class WaitlistIn(BaseModel):
    """What join.html sends."""
    firstName: str
    email: EmailStr


class WaitlistOut(BaseModel):
    """One waitlist row as the admin page renders it."""
    id: int
    firstName: str
    email: str
    createdAt: datetime


class MerchantWaitlistIn(BaseModel):
    """What join-brands.html and the For Brands sign-up send. The For Brands
    form only asks for the brand and an email, so the name is optional."""
    brandName: str
    name: str = ""
    email: EmailStr


class MerchantWaitlistOut(BaseModel):
    """One merchant waitlist row as the admin page renders it."""
    id: int
    brandName: str
    name: str
    email: str
    createdAt: datetime


class MerchantBookingIn(BaseModel):
    """What book.html sends. date + time are UK (Europe/London) wall-clock."""
    brandName: str
    name: str
    email: EmailStr
    date: str                             # "2026-12-19"
    time: str                             # "14:30"
    meetingType: str                      # "visit" | "call"
    address: str = ""
    notes: str = ""


class MerchantBookingOut(BaseModel):
    """One booking as the admin page renders it. date + time are UK time."""
    id: int
    brandName: str
    name: str
    email: str
    meetingType: str
    address: str
    notes: str
    date: str
    time: str
    startsAt: datetime
    status: str
    meetingLink: str
    createdAt: datetime
    respondedAt: Optional[datetime] = None


class BookingConfirmIn(BaseModel):
    meetingLink: str = ""


# ── Merchant portal (Phase 6) ──
class MerchantSigninIn(BaseModel):
    email: EmailStr
    password: str


class MerchantOut(BaseModel):
    id: int
    email: EmailStr
    businessName: str
    applicationId: Optional[int] = None
    createdAt: datetime


class MerchantAuthOut(BaseModel):
    token: str
    merchant: MerchantOut


class MerchantCreateIn(BaseModel):
    """Admin: turn an approved application into a merchant login."""
    applicationId: int


class MerchantCreatedOut(BaseModel):
    """Returned to the admin after creating a merchant login.

    No password: the brand is emailed an invite link and chooses their own, so
    there's nothing for the admin to copy down or pass on.
    """
    merchant: MerchantOut
    inviteSent: bool
    message: str


class DealStat(BaseModel):
    campaignId: int
    brand: str
    title: str
    views: int
    clicks: int
    claims: int
    cashback: float
    referralsEnabled: bool = False   # does this deal pay referral bonuses?
    referralPctReferrer: float = 10.0    # % of the friend's purchase to the referrer
    referralPctReferee: float = 15.0    # % of the friend's purchase to the friend
    referralsPaid: float = 0         # £ of bonuses it has paid out
    revenue: float = 0               # £ shoppers spent on this deal (read off receipts)
    visitsEnabled: bool = False      # can shoppers log a repeat visit without posting?
    visitPct: float = 10.0           # % of the receipt one logged visit pays
    visitClaims: int = 0             # how many have been logged


class DealReferralsIn(BaseModel):
    """Merchant switching referral bonuses on or off for one of their deals,
    and — when turning them on — what each side is worth, as a % of the
    referred friend's first purchase.

    The percentages are ignored when enabled is False, and range-checked by the
    endpoint when it's True. The friend (referee) gets 15% and the referrer 10%
    by default.
    """
    enabled: bool
    referrerPct: float = 10.0
    refereePct: float = 15.0


class DealVisitsIn(BaseModel):
    """Merchant opening a deal to repeat visits, and saying what one is worth.

    `pct` is the % of the visit's receipt total paid back. Zero is allowed and
    means "count the visit, pay nothing" — a merchant may want the retention
    data without the outlay, though in practice nobody uploads for nothing.
    """
    enabled: bool
    pct: float = 10.0


class AdminReferralOut(BaseModel):
    """One side of one referral, for the admin's review list."""
    rewardId: Optional[int] = None      # null while nothing has been paid
    receiptId: int
    kind: str                           # referrer | referee
    memberEmail: str
    memberHandle: str
    otherHandle: str                    # the member on the other side
    brand: str
    dealTitle: str
    amount: float
    status: str                         # earned | waiting | cancelled | paid
    reason: str = ""
    date: datetime


class TimePoint(BaseModel):
    date: str          # YYYY-MM-DD
    views: int
    clicks: int
    claims: int


class MerchantStats(BaseModel):
    """Real per-merchant dashboard numbers, aggregated across the merchant's deals."""
    dealsCount: int
    views: int
    clicks: int
    claims: int
    cashbackGiven: float     # confirmed + paid
    pendingCashback: float   # awaiting verification
    conversion: float        # claims / views, as a percentage
    timeseries: list[TimePoint]
    deals: list[DealStat]
    # ── What the deals earned, not just what they cost (Phase 9) ──
    # Every figure below is measured only on claims whose receipt total was
    # legible, which is almost never all of them. `revenueCoverage` says how
    # many, and the dashboard prints it beside the money so a partial number is
    # never mistaken for the whole.
    revenue: float = 0           # £ shoppers spent, summed off their receipts
    averageBasket: float = 0     # revenue / claims it was measured on
    revenueCoverage: float = 0   # % of credited claims with a legible total
    programmeCost: float = 0     # cashback given + referral bonuses + fees paid
    returnOnCashback: float = 0  # revenue / programmeCost — £ earned per £ spent
    discountRate: float = 0      # programmeCost / revenue, as a percentage


# ── The merchant's customers, and whether they come back (Phase B) ──
class CustomerOut(BaseModel):
    """One person's history with one merchant.

    Identified by Instagram handle only. A merchant recognises a regular from
    it, and it is content the member already chose to publish — their real name
    and email are deliberately not here.
    """
    userId: int
    handle: str
    claims: int
    spend: float                     # £ they've spent (where receipts were legible)
    cashbackPaid: float              # £ this merchant paid them
    firstClaim: date
    lastClaim: date
    sticky: bool                     # came back, ≥7 days later
    acquisition: str                 # referred | direct
    referredByHandle: str = ""       # who brought them, if anyone
    referredCount: int = 0           # people they brought to THIS merchant


class CohortCell(BaseModel):
    monthsAfter: int
    rate: float
    matured: bool                    # false = not enough time has passed to say


class CohortRow(BaseModel):
    cohort: str                      # YYYY-MM of the customers' first claim
    size: int
    enough: bool                     # false = too few people to report on
    cells: list[CohortCell]


class PathStat(BaseModel):
    """Retention for one acquisition path — the referred-vs-direct comparison."""
    path: str                        # referred | direct
    customers: int
    enough: bool
    repeatRate: float
    thirdClaimRate: float
    longRunRate: float               # still claiming 90+ days after their first
    spendPerCustomer: float


class CustomerSummary(BaseModel):
    customers: int
    sticky: int
    repeatRate: float
    thirdClaimRate: float
    returnRate30: float
    returnRate60: float
    returnRate90: float
    medianDaysToSecond: Optional[int] = None
    claimsPerCustomer: float
    revenuePerCustomer: float
    lapsed: int
    referredCustomers: int
    referralBonusesPaid: float


class MerchantCustomersOut(BaseModel):
    summary: CustomerSummary
    customers: list[CustomerOut]
    cohorts: list[CohortRow]
    byPath: list[PathStat]
    # Every figure here counts claims, and a claim needs an Instagram post — so
    # a regular who returns without posting is invisible. The portal prints this
    # rather than letting a merchant assume the numbers are a full census.
    caveat: str = ""


# ── The referral network and its tree (Phase C) ──
class TreeNode(BaseModel):
    """One customer in a referral chain, with everyone they brought nested below.

    `peopleBelow` / `spendBelow` roll up the whole subtree, which is what turns
    "referred three people" into "worth £1,240 to you".
    """
    userId: int
    handle: str
    claims: int
    spend: float
    sticky: bool
    firstClaim: date
    peopleBelow: int
    spendBelow: float
    truncated: bool = False          # more below than we sent (depth or width cap)
    referred: list["TreeNode"] = []


TreeNode.model_rebuild()


class ReferrerScore(BaseModel):
    """One member's track record at bringing people to this merchant."""
    userId: int
    handle: str
    referred: int
    stickyReferred: int
    qualityScore: float              # % of their referees who came back
    referredSpend: float             # £ their direct referees spent
    networkSpend: float              # £ their whole chain spent
    networkPeople: int
    bonusesPaid: float               # £ of referrer bonuses this merchant funded
    returnOnBonus: float             # network spend per £1 of bonus


class NetworkSummary(BaseModel):
    multiplier: float                # referred customers per referring member
    depth: int                       # longest chain; >1 means real word of mouth
    referrers: int
    referredCustomers: int
    referredSpend: float
    bonusesPaid: float
    returnOnBonus: float
    topReferrers: list[ReferrerScore]


# ── Benchmarks and incrementality (Phase E) ──
class BenchmarkMeasure(BaseModel):
    measure: str                     # repeatRate | returnRate30 | claimsPerCustomer
    value: float                     # this merchant's figure
    comparedTo: float                # the reference they're held against
    source: str                      # cirqle (peer median) | industry (published)
    strong: float                    # what a strong performer looks like
    ahead: bool


class BenchmarkOut(BaseModel):
    measures: list[BenchmarkMeasure]
    peerCategory: str = ""           # "" when there aren't enough peers to say
    peerCount: int = 0


class IncrementalityOut(BaseModel):
    """An ESTIMATE of how much of this spend bought genuinely new custom.

    Not a lift study — there is no control group. Everything that renders these
    numbers has to say so.
    """
    newCustomers: int
    newShare: float
    incrementalRevenue: float
    costPerIncrementalPound: float
    costPerNewCustomer: float
    basis: str = ""                  # the caveat, rendered next to the figures


class MerchantMessageIn(BaseModel):
    body: str
    kind: str = "message"    # "message" | "deal_request"


class MerchantMessageOut(BaseModel):
    id: int
    sender: str
    kind: str
    body: str
    createdAt: datetime


class MerchantThreadOut(BaseModel):
    """Admin view of one merchant's message thread."""
    merchantId: int
    businessName: str
    email: str
    unread: int              # messages from the merchant the admin hasn't read
    messages: list[MerchantMessageOut]


class AdminMessageIn(BaseModel):
    merchantId: int
    body: str


# ── Deal-event tracking (Phase 6) ──
class EventIn(BaseModel):
    campaignId: int
    kind: str                # "view" | "click"


class PageViewIn(BaseModel):
    path: str = ""


# ── Merchant-submitted campaigns (Phase 6) ──
class CampaignSubmissionIn(BaseModel):
    """What the merchant portal sends to propose a new deal. Brand is taken from
    the merchant's account, not the form."""
    cardTitle: str
    cardDesc: str = ""
    longDesc: str = ""
    category: str = ""
    rate: float = 20
    earn: str = ""
    spendDesc: str = ""
    expiry: str = ""
    brandUrl: str = ""
    terms: str = ""
    referralPctReferrer: float = 10.0    # 0 on both = no referral bonuses
    referralPctReferee: float = 15.0


class CampaignSubmissionOut(BaseModel):
    id: int
    brand: str
    cardTitle: str
    cardDesc: str
    longDesc: str
    category: str
    rate: float
    earn: str
    spendDesc: str
    expiry: str
    location: str
    brandUrl: str
    terms: str
    referralPctReferrer: float = 10.0
    referralPctReferee: float = 15.0
    status: str
    rejectionReason: str
    campaignId: Optional[int] = None
    createdAt: datetime


class RejectSubmissionIn(BaseModel):
    reason: str


# ── Merchant brand profile (Phase 6b) ──
class MerchantProfileIn(BaseModel):
    """Fields the merchant can edit on their brand profile. All optional so a
    PATCH only touches what's sent (the logo is uploaded separately)."""
    businessName: Optional[str] = None
    bio: Optional[str] = None
    categories: Optional[list[str]] = None
    website: Optional[str] = None
    instagram: Optional[str] = None
    tiktok: Optional[str] = None
    youtube: Optional[str] = None
    facebook: Optional[str] = None
    tips: Optional[str] = None


class MerchantProfileOut(BaseModel):
    id: int
    email: EmailStr
    businessName: str
    bio: str
    categories: list[str]
    website: str
    instagram: str
    tiktok: str
    youtube: str
    facebook: str
    tips: str
    logoUrl: str
    createdAt: datetime
    # False until the brand name, website and a category are filled in. A new
    # merchant's application doesn't carry them, so the portal asks first.
    profileComplete: bool = False


class ReferenceReceiptOut(BaseModel):
    """The merchant's on-file reference receipt (see app/receipt_verification.py)
    — what every future claim on their campaigns is compared against."""
    referenceStatus: str             # pending_extraction | ready | needs_manual_fix
    referenceFields: Optional[dict] = None
    imageUrl: Optional[str] = None   # presigned GET, expires shortly; None in local mode


# ── Posts tagging the merchant (Phase 6b) ──
class TaggedPostOut(BaseModel):
    """One Instagram post that tagged this merchant (via a shopper's claim),
    with its engagement counts. `views` is only known for videos/reels — it's
    None for photo posts, which Instagram doesn't expose a view count for."""
    postId: str
    imageUrl: Optional[str] = None
    caption: str = ""
    ownerUsername: str = ""
    likes: Optional[int] = None
    comments: Optional[int] = None
    views: Optional[int] = None
    url: Optional[str] = None
    dealTitle: str = ""
    date: Optional[str] = None


# ── Referral attribution (Phase 8) ──
class ReferralStat(BaseModel):
    """One referrer's track record on one campaign: claims they referred and
    the originating post, for the merchant's "top referring posts" panel."""
    referrerUserId: int
    referrerHandle: str
    campaignId: int
    brand: str
    dealTitle: str
    postId: Optional[str] = None      # referrer's own claimed post for this campaign, if found
    imageUrl: Optional[str] = None
    claims: int                        # number of claims they referred
    # What those claims COST the merchant in cashback — not what the referrer
    # earned, and not revenue. The portal labels it "Cashback paid" for exactly
    # that reason; the field name is left alone so nothing reading it breaks.
    referredCashback: float


# ── Merchant billing / prepaid balance (Phase 6b) ──
class BillingTxnOut(BaseModel):
    kind: str            # "topup" | "cashback" | "referral"
    amount: float        # positive for a top-up, negative for money paid out
    description: str
    date: datetime


# ── Membership plans (merchant subscriptions) ──
class PlanOut(BaseModel):
    """One membership tier, as shown on the plans grid + in the portal."""
    id: str                  # starter | growth | scale
    name: str
    fee: float               # £ per month
    cap: Optional[float] = None   # £ of rewards per month; None = no cap
    feeRate: float           # Cirqle's fee, as a fraction of each reward paid
    listFeeRate: Optional[float] = None   # crossed-out launch-offer rate (Pay as you go)
    blurb: str
    trialDays: int = 0       # free days on a first subscription; 0 = no trial


class SubscriptionOut(BaseModel):
    """The merchant's current plan state."""
    tier: str = ""                              # "" when they haven't chosen one
    planName: str = ""
    status: str = "none"                        # none|active|past_due|canceled
    fee: float = 0
    cap: Optional[float] = None                 # £ of rewards per month; None = no cap
    capUsed: float = 0                          # £ of rewards paid so far this month
    overCap: bool = False                       # past the cap: rewards carry overFeeRate till the 1st
    overFeeRate: float = 0                      # fee above the cap (Pay as you go's)
    overListFeeRate: Optional[float] = None     # its crossed-out launch-offer rate
    feeRate: float = 0                          # fee on rewards; 0 while founding
    renewsAt: Optional[datetime] = None
    canTopUp: bool = False                      # false without an active plan
    # `status` collapses Stripe's "trialing" into "active", because for every
    # permission question they mean the same thing. These two exist so the
    # portal can still say "first charge" rather than "renews" during a trial,
    # and can stop offering a free month to someone who has had one.
    trialing: bool = False
    trialAvailable: bool = False
    # Founding brand: on Scale for free until foundingUntil, no card needed.
    founding: bool = False
    foundingUntil: Optional[datetime] = None
    # A founding brand who added a card, or chose Pay as you go: the plan
    # it moves to at foundingUntil ("" = not chosen yet).
    laterPlanName: str = ""
    laterFee: float = 0
    listFeeRate: Optional[float] = None         # crossed-out rate beside feeRate
    onStripePlan: bool = False                  # a paid plan Stripe bills for
    switchingToPayg: bool = False               # paid plan ends at renewsAt, then Pay as you go


class TopUpQuote(BaseModel):
    """What a given top-up will actually cost, before they commit to it."""
    credit: float            # £ that lands in their balance
    fee: float               # always 0 now — the fee rides on rewards instead
    total: float             # £ their card is charged


class BillingOut(BaseModel):
    # The one cashback wallet: it pays cashback and referral bonuses alike.
    balance: float           # top-ups - every reward paid (with Cirqle's fee)
    totalToppedUp: float
    cashbackGiven: float     # confirmed + paid
    referralPaid: float      # referral bonuses paid out of the same wallet
    pendingCashback: float   # awaiting verification (not yet deducted)
    feesPaid: float          # platform + subscription fees charged to date
    subscription: SubscriptionOut
    transactions: list[BillingTxnOut]


class TopUpIn(BaseModel):
    amount: float


class RefundIn(BaseModel):
    """Admin: return unused prepaid balance to the merchant's card."""
    amount: float


class SubscribeIn(BaseModel):
    """Which membership plan the merchant is signing up for."""
    tier: str          # starter | growth | scale


class FoundingIn(BaseModel):
    """Admin: make a brand a founding brand (12 months' membership free), or not."""
    founding: bool


class CheckoutSessionOut(BaseModel):
    """The hosted Stripe page to send the merchant to (Checkout or Portal)."""
    url: str


# ── Admin: member payouts ──
class AdminPayoutOut(BaseModel):
    id: int
    userId: int
    userName: str
    userEmail: str
    amount: float
    status: str              # sent -> paid / failed
    createdAt: datetime
    failureReason: str = ""


class AdminPayoutsOut(BaseModel):
    """Withdrawals plus whether the Stripe balance can actually cover what
    members are owed — merchant top-ups are what funds member payouts, so a
    shortfall here means withdrawals will start failing."""
    balanceAvailable: Optional[float] = None   # None when Stripe can't be reached
    balancePending: Optional[float] = None
    walletOwed: float                          # cleared cashback members can withdraw
    shortfall: float                           # owed minus available (0 = funded)
    totalPaidOut: float
    failedCount: int
    payouts: list[AdminPayoutOut]


# ── Admin member administration (approval gate) ──
class AdminMemberOut(BaseModel):
    """Admin view of one member account: the approval queue and account admin.

    `claims`/`posts` are shown so the admin can see what a delete would take
    with it.
    """
    userId: int
    firstName: str
    lastName: str
    email: str
    instagramHandle: str
    status: str
    createdAt: datetime
    claims: int
    posts: int


# ── Admin activity log (Phase 6) ──
class AdminActivityOut(BaseModel):
    id: int
    action: str
    detail: str
    createdAt: datetime


# ── Admin analytics (Phase 7) ──
# All derived from the tables above on read — nothing extra is stored.
class AdminTimePoint(BaseModel):
    date: str          # YYYY-MM-DD
    views: int
    clicks: int
    claims: int
    signups: int       # new member accounts that day
    siteViews: int = 0 # page loads anywhere on the site that day


class AdminCompanyStat(BaseModel):
    """One onboarded company (a merchant login) and everything it has done."""
    merchantId: int
    name: str
    email: str
    joinedAt: datetime
    logoUrl: str = ""
    tier: str = ""                 # membership plan ("" = none chosen)
    planName: str = ""
    subscriptionStatus: str = "none"
    foundingUntil: Optional[datetime] = None   # set = founding brand (may have lapsed)
    deals: int                 # live deals attributed to this company
    pendingSubmissions: int    # deals it has proposed, awaiting review
    views: int
    clicks: int
    claims: int
    ctr: float                 # clicks / views, as a percentage
    conversion: float          # claims / views, as a percentage
    cashbackGiven: float       # confirmed + paid
    pendingCashback: float     # claims still clearing / awaiting approval
    toppedUp: float
    balance: float             # top-ups - cashback given
    unreadMessages: int
    shortfall: float           # pending cashback the prepaid balance can't cover (0 = funded)
    atRisk: bool               # True when shortfall > 0
    lastActiveAt: Optional[datetime] = None
    daysSinceActive: Optional[int] = None
    status: str                # "active" (7d) | "quiet" (30d) | "dormant"
    spark: list[int]           # daily activity (views+clicks+claims), last 30 days


class AdminCategoryStat(BaseModel):
    category: str
    deals: int
    views: int
    claims: int
    cashback: float


class AdminDealStat(BaseModel):
    campaignId: int
    brand: str
    title: str
    company: str               # owning merchant, or "" for in-house deals
    views: int
    clicks: int
    claims: int
    cashback: float


class AdminMemberStat(BaseModel):
    """One member and their cashback ledger — the admin's view of a shopper."""
    userId: int
    name: str
    email: str
    instagramHandle: str = ""
    status: str = "approved"   # pending -> approved / rejected
    joinedAt: datetime
    posts: int
    claims: int
    earned: float              # cleared cashback ever (confirmed + paid)
    wallet: float              # cleared and still withdrawable
    paidOut: float             # already withdrawn
    pending: float             # awaiting approval / still clearing
    expired: float             # lapsed unapproved
    rejected: int              # rejected claims
    brandsUsed: int
    lastClaimAt: Optional[datetime] = None


class AdminFraudSignal(BaseModel):
    """One thing worth a second look before cashback goes out.

    These are heuristics, not verdicts — every one has an innocent explanation
    and is meant to be reviewed, not auto-rejected.
    """
    kind: str                  # repeat_claims | fresh_account | duplicate_image | shared_post
    severity: str              # "high" | "watch"
    title: str
    detail: str
    member: str = ""           # "Name — email" of the member involved
    amount: float = 0          # £ across the flagged claims (some may already be paid)
    count: int = 0
    receiptIds: list[int] = []


class AdminCheckBucket(BaseModel):
    """One score band, and how the admin actually decided the claims in it."""
    label: str                 # "80-89"
    approved: int
    rejected: int


class AdminCheckCalibration(BaseModel):
    """Evidence for setting an auto-approve threshold (Phase 3).

    Compares what the automated check scored against what the admin actually
    decided, so the cut-off comes from real decisions instead of a guess.
    """
    decided: int               # claims the admin approved or rejected AND that were checked
    unchecked: int             # decided claims with no check — invisible to this report
    approved: int
    rejected: int
    buckets: list[AdminCheckBucket]
    # The single number that matters: the best score the admin ever REJECTED.
    # Any auto-approve threshold must sit above it, or the machine would have
    # approved something a human turned down.
    highestRejectedScore: Optional[int] = None
    suggestedThreshold: Optional[int] = None
    # How many of the admin's approvals that threshold would have handled.
    wouldAutoApprove: int = 0
    coveragePct: int = 0
    verdict: str = ""          # plain-English read of the numbers


class ReceiptTotalIn(BaseModel):
    """Admin typing in a receipt's total (£) when the reading missed it."""
    total: float


class AdminBulkVerifyIn(BaseModel):
    ids: list[int]


class AdminBulkVerifyOut(BaseModel):
    """Result of a bulk approve — per-claim outcomes, since some may be too old."""
    approved: int
    failed: int
    errors: list[str] = []


class AdminQueue(BaseModel):
    """What is waiting on the admin right now."""
    pendingReceipts: int
    pendingApplications: int
    pendingSubmissions: int
    unreadMessages: int
    expiringSoon: int          # claims that lapse within 24h unless approved


class AdminAnalyticsOut(BaseModel):
    # Companies
    companiesOnboard: int
    companiesActiveInWindow: int
    companiesNewInWindow: int
    companiesDormant: int
    # Pipeline (applications)
    applicationsTotal: int
    applicationsPending: int
    applicationsApproved: int
    applicationsRejected: int
    approvalRate: float        # approved / (approved + rejected), %
    avgReviewHours: Optional[float] = None
    # Members + catalog
    members: int
    membersNewInWindow: int
    deals: int
    dealsFromCompanies: int    # deals attributed to a merchant login
    # Engagement
    siteViews: int = 0           # page loads on the whole site, all-time
    siteViewsInWindow: int = 0   # ...within the selected window
    views: int
    clicks: int
    claims: int
    ctr: float
    conversion: float
    # Money
    cashbackGiven: float
    pendingCashback: float
    expiredCashback: float
    rejectedClaims: int
    toppedUp: float
    outstandingBalance: float  # total prepaid credit not yet spent
    avgClaimValue: float
    companiesAtRisk: int       # companies whose balance can't cover pending cashback
    totalShortfall: float
    # Members
    walletOwed: float          # cleared cashback members can still withdraw
    paidOut: float             # already withdrawn
    # Breakdowns
    windowDays: int            # the trend/activity window these numbers use
    queue: AdminQueue
    timeseries: list[AdminTimePoint]
    companies: list[AdminCompanyStat]
    topMembers: list[AdminMemberStat]
    fraud: list[AdminFraudSignal]
    categories: list[AdminCategoryStat]
    topDeals: list[AdminDealStat]
    generatedAt: datetime

"""Merchant (brand) waitlist: the brand-side twin of waitlist.py.

join-brands.html (standalone, name asked) and the For Brands sign-up (brand
and email only) both post here. Same rules as the member waitlist: submitting
is public, reading the list is admin-gated (X-Admin-Key), and only a new
sign-up gets a confirmation email.

A new sign-up also gets its merchant account straight away, locked behind a
pending application: it can't sign in or ask for a password link until an
admin approves it (Send invite here, or Approve on the application).
"""
import secrets
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlmodel import Session, select

from .. import mailer
from ..activity import log_activity
from ..db import get_session
from ..models import (Merchant, MerchantApplication, MerchantWaitlistIn,
                      MerchantWaitlistOut, MerchantWaitlistSignup)
from ..ratelimit import rate_limit
from ..security import hash_password
from .campaigns import require_admin
from .merchant import create_login_for_application

router = APIRouter(prefix="/merchant-waitlist", tags=["waitlist"])


# Same 20/hour as the member waitlist: brands at one event share the wifi IP.
@router.post("", status_code=201,
             dependencies=[rate_limit("merchant_waitlist_join", limit=20, window=3600)])
def join_merchant_waitlist(data: MerchantWaitlistIn, background: BackgroundTasks,
                           session: Session = Depends(get_session)):
    """Public: add a brand to the waitlist. Re-joining with the same email is
    accepted silently (same 201), so the page never reveals who's already on it."""
    brand = data.brandName.strip()
    name = data.name.strip()
    if not brand:
        raise HTTPException(status_code=422, detail="Please give us your brand name.")
    email = str(data.email).strip().lower()
    existing = select(MerchantWaitlistSignup).where(MerchantWaitlistSignup.email == email)
    if session.exec(existing).first() is None:
        session.add(MerchantWaitlistSignup(brand_name=brand[:120], name=name[:100], email=email))
        session.commit()
        if session.exec(select(Merchant).where(Merchant.email == email)).first() is None:
            _create_locked_account(session, brand[:120], name[:100], email)
        # After the response, so a slow SES call never holds up the page.
        background.add_task(mailer.send_merchant_waitlist_welcome, email, name[:100], brand[:120])
    return Response(status_code=201)


def _create_locked_account(session: Session, brand: str, name: str, email: str) -> None:
    """The account a sign-up gets at once. The pending application is the
    lock (see merchant.awaiting_approval); no token is issued, so the only
    way in is the set-password email that approving sends."""
    first, _, last = name.partition(" ")
    app = MerchantApplication(brand=brand, first_name=first, last_name=last,
                              email=email, heard="Merchant waitlist")
    session.add(app)
    session.commit()
    session.refresh(app)
    session.add(Merchant(application_id=app.id, email=email, business_name=brand,
                         password_hash=hash_password(secrets.token_urlsafe(32)),
                         must_set_password=True))
    session.commit()
    log_activity(session, "Brand signed up (awaiting approval)", brand)


@router.get("", response_model=list[MerchantWaitlistOut],
            dependencies=[Depends(require_admin)])
def list_merchant_waitlist(session: Session = Depends(get_session)):
    """Admin: every brand on the waitlist, newest first."""
    rows = session.exec(select(MerchantWaitlistSignup)
                        .order_by(MerchantWaitlistSignup.id.desc())).all()
    return [MerchantWaitlistOut(id=w.id, brandName=w.brand_name, name=w.name,
                                email=w.email, createdAt=w.created_at)
            for w in rows]


@router.post("/{signup_id}/invite", status_code=204,
             dependencies=[Depends(require_admin)])
def invite_from_merchant_waitlist(signup_id: int, founding: bool = Query(default=True),
                                  session: Session = Depends(get_session)):
    """Admin: invite this brand in. Pressing the button IS the approval, so it
    does what approving an application does: records an approved application,
    creates the merchant login and emails a link straight to setting a
    password. ?founding=false skips the founding year."""
    w = session.get(MerchantWaitlistSignup, signup_id)
    if w is None:
        raise HTTPException(status_code=404, detail="Waitlist sign-up not found.")
    m = session.exec(select(Merchant).where(Merchant.email == w.email)).first()
    app = session.get(MerchantApplication, m.application_id) if m and m.application_id else None
    if m is not None and (app is None or app.status != "pending"):
        raise HTTPException(status_code=409, detail="This brand already has a merchant login.")

    if app is None:     # signed up before sign-ups came with an account
        first, _, last = w.name.partition(" ")
        app = MerchantApplication(brand=w.brand_name, first_name=first, last_name=last,
                                  email=w.email, heard="Merchant waitlist")
    app.status, app.reviewed_at = "approved", datetime.utcnow()
    session.add(app)
    session.commit()
    session.refresh(app)
    created = create_login_for_application(
        session, app, founding=founding,
        send_invite=lambda m, raw: mailer.send_merchant_waitlist_invite(
            m.email, w.name, w.brand_name, raw, founding))
    log_activity(session, "Invited from merchant waitlist",
                 w.brand_name + (" · founding brand" if founding else ""))
    if not created.inviteSent:
        raise HTTPException(status_code=502,
                            detail="Login created, but the invite email failed to send.")
    return Response(status_code=204)

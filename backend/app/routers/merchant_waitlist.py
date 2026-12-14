"""Merchant (brand) waitlist: the brand-side twin of waitlist.py.

join-brands.html is a standalone page (not linked from the site) where brands
leave their brand name, their name and an email. Same rules as the member
waitlist: submitting is public, reading the list is admin-gated (X-Admin-Key),
and only a new sign-up gets a confirmation email.
"""
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlmodel import Session, select

from .. import mailer
from ..activity import log_activity
from ..db import get_session
from ..models import (Merchant, MerchantApplication, MerchantWaitlistIn,
                      MerchantWaitlistOut, MerchantWaitlistSignup)
from ..ratelimit import rate_limit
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
    if not name:
        raise HTTPException(status_code=422, detail="Please give us your name.")
    email = str(data.email).strip().lower()
    existing = select(MerchantWaitlistSignup).where(MerchantWaitlistSignup.email == email)
    if session.exec(existing).first() is None:
        session.add(MerchantWaitlistSignup(brand_name=brand[:120], name=name[:100], email=email))
        session.commit()
        # After the response, so a slow SES call never holds up the page.
        background.add_task(mailer.send_merchant_waitlist_welcome, email, name[:100], brand[:120])
    return Response(status_code=201)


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
    if session.exec(select(Merchant).where(Merchant.email == w.email)).first():
        raise HTTPException(status_code=409, detail="This brand already has a merchant login.")

    first, _, last = w.name.partition(" ")
    app = MerchantApplication(brand=w.brand_name, first_name=first, last_name=last,
                              email=w.email, heard="Merchant waitlist",
                              status="approved", reviewed_at=datetime.utcnow())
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

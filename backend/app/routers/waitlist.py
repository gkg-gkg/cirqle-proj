"""Early-access waitlist.

join.html is a standalone page (not linked from the site) where people leave a
first name and email. Submitting is public; reading the list is admin-gated,
reusing the campaigns admin key (X-Admin-Key header). A new sign-up gets a
confirmation email; a repeat sign-up doesn't (so the form can't be used to
spam someone's inbox).
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from sqlmodel import Session, select

from .. import mailer
from ..db import get_session
from ..models import WaitlistIn, WaitlistOut, WaitlistSignup
from ..ratelimit import rate_limit
from .campaigns import require_admin

router = APIRouter(prefix="/waitlist", tags=["waitlist"])


# 20/hour rather than the partner form's 5: people at an event may all share
# one wifi IP.
@router.post("", status_code=201,
             dependencies=[rate_limit("waitlist_join", limit=20, window=3600)])
def join_waitlist(data: WaitlistIn, background: BackgroundTasks,
                  session: Session = Depends(get_session)):
    """Public: add someone to the waitlist. Re-joining with the same email is
    accepted silently (same 201), so the page never reveals who's already on it."""
    name = data.firstName.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Please give us your first name.")
    email = str(data.email).strip().lower()
    if session.exec(select(WaitlistSignup).where(WaitlistSignup.email == email)).first() is None:
        session.add(WaitlistSignup(first_name=name[:100], email=email))
        session.commit()
        # After the response, so a slow SES call never holds up the page.
        background.add_task(mailer.send_waitlist_welcome, email, name[:100])
    return Response(status_code=201)


@router.get("", response_model=list[WaitlistOut],
            dependencies=[Depends(require_admin)])
def list_waitlist(session: Session = Depends(get_session)):
    """Admin: everyone on the waitlist, newest first."""
    rows = session.exec(select(WaitlistSignup).order_by(WaitlistSignup.id.desc())).all()
    return [WaitlistOut(id=w.id, firstName=w.first_name, email=w.email, createdAt=w.created_at)
            for w in rows]

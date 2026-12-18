"""Merchant bookings: brands pick a 15-minute slot for Garv to pop in or call.

book.html is a standalone page (not linked from the site) that goes out in
outreach emails. It asks for the same brand + name + email as join-brands.html,
plus a day and time from the slots below. All slot maths happens here in UK
time (Europe/London) so the page never has to handle time zones or the clocks
changing; the database stores UTC.

Public: read free slots, request one. Admin (X-Admin-Key): list, confirm,
decline. Each step emails the brand; a new request also emails us.
"""
from datetime import date as Date, datetime, time as Time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from .. import mailer
from ..activity import log_activity
from ..db import get_session
from ..models import (BookingConfirmIn, MerchantBooking, MerchantBookingIn,
                      MerchantBookingOut, MerchantWaitlistSignup)
from ..ratelimit import rate_limit
from .campaigns import require_admin

router = APIRouter(prefix="/merchant-bookings", tags=["bookings"])

UK = ZoneInfo("Europe/London")
SLOT = timedelta(minutes=15)
FIRST_START = Time(9, 0)
LAST_START = Time(19, 45)                 # so the last slot ends at 20:00
DAYS_AHEAD = 28
MIN_NOTICE = timedelta(hours=2)
TYPES = {"visit", "call"}


def _now() -> datetime:
    """UTC now, naive like every datetime in the database. Patched in tests."""
    return datetime.utcnow()


def to_utc(day: Date, at: Time) -> datetime:
    return datetime.combine(day, at, tzinfo=UK).astimezone(timezone.utc).replace(tzinfo=None)


def to_uk(utc: datetime) -> datetime:
    return utc.replace(tzinfo=timezone.utc).astimezone(UK)


def _day_starts(day: Date) -> list[Time]:
    out, t = [], datetime.combine(day, FIRST_START)
    while t.time() <= LAST_START:
        out.append(t.time())
        t += SLOT
    return out


def free_slots(session: Session) -> dict[Date, list[Time]]:
    """Every bookable slot from today (UK) for DAYS_AHEAD days, keyed by day.
    A slot is free if it's at least MIN_NOTICE away and nobody holds it."""
    now = _now()
    earliest = now + MIN_NOTICE
    today = to_uk(now).date()
    taken = set(session.exec(select(MerchantBooking.active_slot)
                             .where(MerchantBooking.active_slot >= now)).all())
    days = {}
    for i in range(DAYS_AHEAD):
        day = today + timedelta(days=i)
        days[day] = [t for t in _day_starts(day)
                     if (utc := to_utc(day, t)) >= earliest and utc not in taken]
    return days


def _out(b: MerchantBooking) -> MerchantBookingOut:
    local = to_uk(b.starts_at)
    return MerchantBookingOut(
        id=b.id, brandName=b.brand_name, name=b.name, email=b.email,
        meetingType=b.meeting_type, address=b.address, notes=b.notes,
        date=local.strftime("%Y-%m-%d"), time=local.strftime("%H:%M"),
        startsAt=b.starts_at, status=b.status, meetingLink=b.meeting_link,
        createdAt=b.created_at, respondedAt=b.responded_at)


@router.get("/availability")
def availability(session: Session = Depends(get_session)):
    """Public: free slots per day, as UK dates and times. Days with nothing
    free are still listed so the calendar can show them greyed out."""
    return {"timezone": "Europe/London", "slotMinutes": 15,
            "days": [{"date": d.isoformat(), "slots": [t.strftime("%H:%M") for t in ts]}
                     for d, ts in free_slots(session).items()]}


@router.post("", status_code=201,
             dependencies=[rate_limit("merchant_booking", limit=10, window=3600)])
def book(data: MerchantBookingIn, background: BackgroundTasks,
         session: Session = Depends(get_session)):
    """Public: request a slot. 409 if someone else got there first."""
    brand, name = data.brandName.strip()[:120], data.name.strip()[:100]
    address, notes = data.address.strip()[:300], data.notes.strip()[:1000]
    if not brand:
        raise HTTPException(status_code=422, detail="Please give us your company name.")
    if not name:
        raise HTTPException(status_code=422, detail="Please give us your name.")
    if data.meetingType not in TYPES:
        raise HTTPException(status_code=422, detail="Please choose pop in or video call.")
    if data.meetingType == "visit" and not address:
        raise HTTPException(status_code=422, detail="Please tell us where to pop in.")
    try:
        day = Date.fromisoformat(data.date)
        at = Time.fromisoformat(data.time)
    except ValueError:
        raise HTTPException(status_code=422, detail="Please pick a day and time.")
    if at not in free_slots(session).get(day, []):
        raise HTTPException(status_code=409,
                            detail="Sorry, that time is no longer available. Please pick another.")

    email = str(data.email).strip().lower()
    starts = to_utc(day, at)
    b = MerchantBooking(brand_name=brand, name=name, email=email,
                        meeting_type=data.meetingType,
                        address=address if data.meetingType == "visit" else "",
                        notes=notes, starts_at=starts, active_slot=starts)
    session.add(b)
    try:
        session.commit()
    except IntegrityError:                # lost a race for the same slot
        session.rollback()
        raise HTTPException(status_code=409,
                            detail="Sorry, that time was just taken. Please pick another.")
    session.refresh(b)

    # Brands who book also land on the merchant waitlist, so "Send invite"
    # works for them later. No waitlist welcome: the booking email covers it.
    if session.exec(select(MerchantWaitlistSignup)
                    .where(MerchantWaitlistSignup.email == email)).first() is None:
        session.add(MerchantWaitlistSignup(brand_name=brand, name=name, email=email))
        session.commit()

    when = to_uk(starts)
    log_activity(session, "Booking requested",
                 f"{brand} · {'pop in' if b.meeting_type == 'visit' else 'video call'} · "
                 f"{mailer.fmt_when(when)}")
    background.add_task(mailer.send_booking_received, email, name, brand, b.meeting_type, when)
    background.add_task(mailer.send_booking_alert, brand, name, email, b.meeting_type,
                        when, address if b.meeting_type == "visit" else "", notes)
    return _out(b)


@router.get("", response_model=list[MerchantBookingOut],
            dependencies=[Depends(require_admin)])
def list_bookings(session: Session = Depends(get_session)):
    """Admin: every booking, soonest first."""
    rows = session.exec(select(MerchantBooking).order_by(MerchantBooking.starts_at)).all()
    return [_out(b) for b in rows]


def _get(session: Session, booking_id: int) -> MerchantBooking:
    b = session.get(MerchantBooking, booking_id)
    if b is None:
        raise HTTPException(status_code=404, detail="Booking not found.")
    return b


@router.post("/{booking_id}/confirm", response_model=MerchantBookingOut,
             dependencies=[Depends(require_admin)])
def confirm(booking_id: int, data: BookingConfirmIn, session: Session = Depends(get_session)):
    """Admin: confirm and email the brand. Confirming again resends the email
    (e.g. with a video link added). A declined booking can't come back: its
    slot may have gone to someone else, so they rebook instead."""
    b = _get(session, booking_id)
    if b.status == "declined":
        raise HTTPException(status_code=409, detail="This booking was declined.")
    b.status, b.responded_at = "confirmed", datetime.utcnow()
    b.meeting_link = data.meetingLink.strip()[:500]
    session.add(b)
    session.commit()
    session.refresh(b)
    log_activity(session, "Booking confirmed", f"{b.brand_name} · {mailer.fmt_when(to_uk(b.starts_at))}")
    if not mailer.send_booking_confirmed(b.email, b.name, b.brand_name, b.meeting_type,
                                         to_uk(b.starts_at), b.address, b.meeting_link):
        raise HTTPException(status_code=502,
                            detail="Confirmed, but the email to the brand failed to send.")
    return _out(b)


@router.post("/{booking_id}/decline", response_model=MerchantBookingOut,
             dependencies=[Depends(require_admin)])
def decline(booking_id: int, session: Session = Depends(get_session)):
    """Admin: decline (or cancel a confirmed booking). Frees the slot and
    emails the brand a link to pick another time."""
    b = _get(session, booking_id)
    if b.status == "declined":
        raise HTTPException(status_code=409, detail="This booking was already declined.")
    b.status, b.responded_at, b.active_slot = "declined", datetime.utcnow(), None
    session.add(b)
    session.commit()
    session.refresh(b)
    log_activity(session, "Booking declined", f"{b.brand_name} · {mailer.fmt_when(to_uk(b.starts_at))}")
    if not mailer.send_booking_declined(b.email, b.name, b.brand_name, to_uk(b.starts_at)):
        raise HTTPException(status_code=502,
                            detail="Declined, but the email to the brand failed to send.")
    return _out(b)

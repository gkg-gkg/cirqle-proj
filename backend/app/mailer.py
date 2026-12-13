"""Sending transactional email (verification links, password resets).

Two modes, chosen by CIRQLE_EMAIL_MODE — the same "real service in production,
local fallback in dev" split that `storage.py` uses for images:

  • console (default) -> nothing is sent; the whole message is printed to the
    server log. The links are clickable in the terminal, so the full signup and
    reset flows are testable locally with no AWS setup at all.
  • ses               -> sent for real through Amazon SES in AWS_REGION.

Nothing here ever raises. A mail outage must not turn a working signup into a
500 — the caller gets False back and carries on, and the failure is logged.
"""
import os
import sys
from html import escape as html_escape
from urllib.parse import urlencode

FROM_DEFAULT = "Cirqle <noreply@cirqle.co.uk>"


def _mode() -> str:
    return os.environ.get("CIRQLE_EMAIL_MODE", "console").strip().lower()


def _sender() -> str:
    return os.environ.get("CIRQLE_EMAIL_FROM", FROM_DEFAULT)


def site_base() -> str:
    """Base URL of the *website* (not the API) used to build links in emails.

    The links point at pages like /reset-password.html, which are served by the
    frontend, so this is deliberately separate from the API's own address.
    """
    return os.environ.get("CIRQLE_SITE_BASE", "https://cirqle.co.uk").rstrip("/")


def send_email(to: str, subject: str, text: str, html: str = "") -> bool:
    """Send one message. Returns True if it went out, False if it didn't.

    `text` is the plain-text version and is required — some mail clients show it
    instead of the HTML, and having it improves spam scores.
    """
    if _mode() != "ses":
        print(
            f"\n─── EMAIL (console mode, not sent) ───\n"
            f"To:      {to}\n"
            f"From:    {_sender()}\n"
            f"Subject: {subject}\n\n"
            f"{text}\n"
            f"──────────────────────────────────────\n",
            file=sys.stderr, flush=True,
        )
        return True

    try:
        import boto3  # imported lazily so local dev never needs boto3/AWS
        body = {"Text": {"Data": text, "Charset": "UTF-8"}}
        if html:
            body["Html"] = {"Data": html, "Charset": "UTF-8"}
        region = os.environ.get("AWS_REGION", "eu-west-2")
        boto3.client("ses", region_name=region).send_email(
            Source=_sender(),
            Destination={"ToAddresses": [to]},
            Message={"Subject": {"Data": subject, "Charset": "UTF-8"}, "Body": body},
        )
        return True
    except Exception as exc:                                  # noqa: BLE001
        # Bad address, SES sandbox rejection, missing IAM permission, network —
        # all handled the same way: log it and let the request succeed.
        print(f"[mailer] failed to send to {to}: {exc}", file=sys.stderr, flush=True)
        return False


# ── The messages we actually send ────────────────────────────────────────────
# Styling is inline because email clients strip <style> blocks. Kept plain and
# text-first: transactional mail that looks like marketing lands in spam.

def _layout(heading: str, intro: str, button: str, url: str, footer: str) -> str:
    return f"""\
<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;
            max-width:480px;margin:0 auto;padding:32px 24px;color:#1a1a1a">
  <div style="font-size:20px;font-weight:600;letter-spacing:-0.02em">Cirqle</div>
  <h1 style="font-size:22px;font-weight:600;margin:28px 0 12px">{heading}</h1>
  <p style="font-size:15px;line-height:1.6;color:#444;margin:0 0 24px">{intro}</p>
  <a href="{url}" style="display:inline-block;background:#1a1a1a;color:#fff;
     text-decoration:none;padding:13px 24px;border-radius:8px;font-size:15px;
     font-weight:500">{button}</a>
  <p style="font-size:13px;line-height:1.6;color:#888;margin:28px 0 0">
    Or paste this into your browser:<br>
    <span style="color:#555;word-break:break-all">{url}</span>
  </p>
  <p style="font-size:13px;line-height:1.6;color:#888;margin:20px 0 0;
            border-top:1px solid #eee;padding-top:20px">{footer}</p>
</div>"""


def send_verification(to: str, first_name: str, token: str) -> bool:
    url = f"{site_base()}/verify-email.html?token={token}"
    name = first_name or "there"
    text = (f"Hi {name},\n\n"
            f"Confirm your email address to finish setting up your Cirqle account:\n\n"
            f"{url}\n\n"
            f"This link expires in 24 hours.\n\n"
            f"If you didn't sign up for Cirqle, you can ignore this email.")
    html = _layout(
        "Confirm your email",
        f"Hi {name}, confirm this address to finish setting up your Cirqle account.",
        "Confirm email", url,
        "This link expires in 24 hours. If you didn't sign up for Cirqle, "
        "you can safely ignore this email.")
    return send_email(to, "Confirm your Cirqle email address", text, html)


def send_password_reset(to: str, first_name: str, token: str) -> bool:
    url = f"{site_base()}/reset-password.html?token={token}"
    name = first_name or "there"
    text = (f"Hi {name},\n\n"
            f"Reset your Cirqle password here:\n\n"
            f"{url}\n\n"
            f"This link expires in 1 hour and can only be used once.\n\n"
            f"If you didn't request this, you can ignore this email - your "
            f"password hasn't changed.")
    html = _layout(
        "Reset your password",
        f"Hi {name}, use the button below to choose a new Cirqle password.",
        "Reset password", url,
        "This link expires in 1 hour and can only be used once. If you didn't "
        "request it, you can ignore this email - your password hasn't changed.")
    return send_email(to, "Reset your Cirqle password", text, html)


def send_email_change(to: str, first_name: str, token: str) -> bool:
    """Sent to the NEW address — clicking it is what proves they own it."""
    url = f"{site_base()}/verify-email.html?token={token}&change=1"
    name = first_name or "there"
    text = (f"Hi {name},\n\n"
            f"Confirm this address as the new email on your Cirqle account:\n\n"
            f"{url}\n\n"
            f"This link expires in 1 hour. Until you confirm, your account keeps "
            f"its current email address.\n\n"
            f"If you didn't request this, you can ignore this email.")
    html = _layout(
        "Confirm your new email",
        f"Hi {name}, confirm this address to make it the new email on your "
        f"Cirqle account.",
        "Confirm new email", url,
        "This link expires in 1 hour. Until you confirm, your account keeps its "
        "current email address. If you didn't request this, ignore this email.")
    return send_email(to, "Confirm your new Cirqle email address", text, html)


def send_waitlist_welcome(to: str, first_name: str) -> bool:
    """Confirms a join.html sign-up. No button: there's nothing to do yet."""
    name = first_name or "there"
    safe = html_escape(name)        # typed into a public form, so escape for the HTML part
    text = (f"Hi {name},\n\n"
            f"Thanks for signing up. You're on the Cirqle waitlist.\n\n"
            f"Cirqle pays you to share your shopping with your friends. We'll "
            f"email you as soon as you can get in.\n\n"
            f"The Cirqle team\n\n"
            f"If you didn't sign up, you can ignore this email.")
    html = f"""\
<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;
            max-width:480px;margin:0 auto;padding:32px 24px;color:#1a1a1a">
  <div style="font-size:20px;font-weight:600;letter-spacing:-0.02em">Cirqle</div>
  <h1 style="font-size:22px;font-weight:600;margin:28px 0 12px">You're on the waitlist</h1>
  <p style="font-size:15px;line-height:1.6;color:#444;margin:0 0 16px">
    Hi {safe}, thanks for signing up. You're on the Cirqle waitlist.</p>
  <p style="font-size:15px;line-height:1.6;color:#444;margin:0">
    Cirqle pays you to share your shopping with your friends. We'll email you
    as soon as you can get in.</p>
  <p style="font-size:13px;line-height:1.6;color:#888;margin:28px 0 0;
            border-top:1px solid #eee;padding-top:20px">
    If you didn't sign up, you can ignore this email.</p>
</div>"""
    return send_email(to, "You're on the Cirqle waitlist", text, html)


def send_merchant_waitlist_welcome(to: str, name: str, brand_name: str) -> bool:
    """Confirms a join-brands.html sign-up. No button: there's nothing to do yet."""
    name = name or "there"
    safe, safe_brand = html_escape(name), html_escape(brand_name)   # public form input
    text = (f"Hi {name},\n\n"
            f"Thanks for signing up. {brand_name} is on the Cirqle brand waitlist.\n\n"
            f"Cirqle turns happy customers into new sales: they share your brand "
            f"with their friends and get cashback for it. We'll be in touch "
            f"soon about bringing {brand_name} on board.\n\n"
            f"The Cirqle team\n\n"
            f"If you didn't sign up, you can ignore this email.")
    html = f"""\
<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;
            max-width:480px;margin:0 auto;padding:32px 24px;color:#1a1a1a">
  <div style="font-size:20px;font-weight:600;letter-spacing:-0.02em">Cirqle</div>
  <h1 style="font-size:22px;font-weight:600;margin:28px 0 12px">You're on the waitlist</h1>
  <p style="font-size:15px;line-height:1.6;color:#444;margin:0 0 16px">
    Hi {safe}, thanks for signing up. {safe_brand} is on the Cirqle brand waitlist.</p>
  <p style="font-size:15px;line-height:1.6;color:#444;margin:0">
    Cirqle turns happy customers into new sales: they share your brand with
    their friends and get cashback for it. We'll be in touch soon about
    bringing {safe_brand} on board.</p>
  <p style="font-size:13px;line-height:1.6;color:#888;margin:28px 0 0;
            border-top:1px solid #eee;padding-top:20px">
    If you didn't sign up, you can ignore this email.</p>
</div>"""
    return send_email(to, "You're on the Cirqle brand waitlist", text, html)


def send_merchant_waitlist_invite(to: str, name: str, brand_name: str) -> bool:
    """Sent from admin.html's merchant waitlist: invites the brand to apply. The
    link opens contact.html with their waitlist details already filled in."""
    first = (name or "").split()[0] if (name or "").strip() else "there"
    url = (f"{site_base()}/contact?"
           + urlencode({"brand": brand_name, "name": first, "email": to}))
    text = (f"Hi {first},\n\n"
            f"Thanks for joining the Cirqle brand waitlist. We're ready to bring "
            f"{brand_name} on board.\n\n"
            f"We've filled in your details from the waitlist, so applying takes "
            f"under a minute:\n\n"
            f"{url}\n\n"
            f"Once we've approved your application, you'll get an email to set up "
            f"your merchant portal and add your first deal.\n\n"
            f"The Cirqle team\n\n"
            f"If you didn't join the waitlist, you can ignore this email.")
    safe, safe_brand = html_escape(first), html_escape(brand_name)   # public form input
    html = _layout(
        f"You're invited to bring {safe_brand} to Cirqle",
        f"Hi {safe}, thanks for joining the Cirqle brand waitlist. We're ready to "
        f"bring {safe_brand} on board. We've filled in your details from the "
        f"waitlist, so applying takes under a minute. Once we've approved it, "
        f"you'll get an email to set up your merchant portal and add your first deal.",
        "Finish your application", html_escape(url),
        "If you didn't join the waitlist, you can ignore this email.")
    return send_email(to, f"You're invited to bring {brand_name} to Cirqle", text, html)


def send_merchant_invite(to: str, business_name: str, token: str) -> bool:
    """Sent when an admin creates a merchant login. The link is the ONLY way in
    — no password is generated, so nothing has to be relayed by hand."""
    url = f"{site_base()}/merchant-set-password.html?token={token}"
    name = business_name or "there"
    text = (f"Hi {name},\n\n"
            f"Your Cirqle merchant portal account is ready. Set your password to "
            f"get started:\n\n"
            f"{url}\n\n"
            f"This link expires in 7 days. If it does, ask us for a new one.")
    html = _layout(
        "Your merchant portal is ready",
        f"Hi {name}, set a password to start using your Cirqle merchant portal - "
        f"track your deals, see referrals and manage billing.",
        "Set your password", url,
        "This link expires in 7 days. If it expires, contact us for a new one.")
    return send_email(to, "Set up your Cirqle merchant account", text, html)


def send_founding_reminder(to: str, business_name: str, until, days_left: int,
                           plan_name: str = "", plan_fee: float = 0) -> bool:
    """A founding brand's free year is ending (days_left 30 or 7) or has ended
    (0), and they haven't added a card. Sent by app/founding.py."""
    url = f"{site_base()}/merchant#billing"
    name = business_name or "there"
    day = f"{until:%-d %B %Y}"
    plan = (f"your {plan_name} plan (£{plan_fee:,.0f} a month)" if plan_name
            else "a membership plan")
    if days_left > 0:
        subject = f"Your free Cirqle membership ends in {days_left} days"
        heading = f"Your free year ends on {day}"
        intro = (f"Hi {name}, as a founding brand your Cirqle membership has been "
                 f"free. That ends on {day}. To keep your deals running, add a card "
                 f"for {plan} before then. You won't be charged until {day}.")
        button = "Add a card"
    else:
        subject = "Your free Cirqle membership has ended"
        heading = "Your founding year has ended"
        intro = (f"Hi {name}, your free founding membership ended on {day}. "
                 f"Choose a plan and add a card to keep adding credit and "
                 f"submitting new deals. Your balance and stats are safe.")
        button = "Choose a plan"
    text = f"{intro}\n\n{button}: {url}"
    html = _layout(heading, intro, button, url,
                   "You're getting this because you're a founding Cirqle partner.")
    return send_email(to, subject, text, html)


def send_merchant_reset(to: str, business_name: str, token: str) -> bool:
    url = f"{site_base()}/merchant-set-password.html?token={token}&reset=1"
    name = business_name or "there"
    text = (f"Hi {name},\n\n"
            f"Reset your Cirqle merchant portal password here:\n\n"
            f"{url}\n\n"
            f"This link expires in 1 hour and can only be used once.\n\n"
            f"If you didn't request this, ignore this email - nothing has changed.")
    html = _layout(
        "Reset your portal password",
        f"Hi {name}, use the button below to choose a new password for your "
        f"Cirqle merchant portal.",
        "Reset password", url,
        "This link expires in 1 hour and can only be used once. If you didn't "
        "request it, ignore this email - nothing has changed.")
    return send_email(to, "Reset your Cirqle merchant password", text, html)


def _report_rows(rows: list) -> str:
    """The figures table for the monthly report, as inline-styled HTML.

    Every row is (label, value, note). The note carries the caveat that makes
    the number honest — coverage on revenue, the maturity of a retention rate —
    because a figure in an email has no tooltip to hover.
    """
    cells = []
    for label, value, note in rows:
        cells.append(
            f'<tr>'
            f'<td style="padding:10px 0;border-bottom:1px solid #eee;'
            f'font-size:14px;color:#444">{label}'
            + (f'<div style="font-size:12px;color:#999;margin-top:2px">{note}</div>'
               if note else "")
            + f'</td>'
            f'<td style="padding:10px 0;border-bottom:1px solid #eee;'
            f'font-size:16px;font-weight:600;text-align:right;'
            f'white-space:nowrap">{value}</td>'
            f'</tr>')
    return ('<table style="width:100%;border-collapse:collapse;margin:8px 0 24px">'
            + "".join(cells) + '</table>')


def send_merchant_report(to: str, business_name: str, period: str,
                         rows: list, headline: str) -> bool:
    """The monthly performance summary for a brand.

    This is the only time most merchants see their numbers — a brand that funded
    a campaign and then never logs in still has to know what it bought, and an
    email is the one channel that reaches them. It links back to the portal for
    everything it doesn't fit.
    """
    url = f"{site_base()}/merchant.html"
    name = business_name or "there"

    text_rows = "\n".join(
        f"  {label}: {value}" + (f"  ({note})" if note else "")
        for label, value, note in rows)
    text = (f"Hi {name},\n\n"
            f"Your Cirqle summary for {period}.\n\n"
            f"{headline}\n\n"
            f"{text_rows}\n\n"
            f"See the full picture, including which customers came back and who "
            f"referred them:\n{url}\n\n"
            f"Reply to this email if anything looks wrong - we read every one.")

    html = f"""\
<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;
            max-width:480px;margin:0 auto;padding:32px 24px;color:#1a1a1a">
  <div style="font-size:20px;font-weight:600;letter-spacing:-0.02em">Cirqle</div>
  <h1 style="font-size:22px;font-weight:600;margin:28px 0 6px">Your {period} summary</h1>
  <p style="font-size:15px;line-height:1.6;color:#444;margin:0 0 20px">{headline}</p>
  {_report_rows(rows)}
  <a href="{url}" style="display:inline-block;background:#1a1a1a;color:#fff;
     text-decoration:none;padding:13px 24px;border-radius:8px;font-size:15px;
     font-weight:500">Open your dashboard</a>
  <p style="font-size:13px;line-height:1.6;color:#888;margin:28px 0 0;
            border-top:1px solid #eee;padding-top:20px">
    Revenue is read from the receipts shoppers uploaded, so it covers the claims
    we could read a total from — the dashboard shows exactly how many. Reply to
    this email if anything looks wrong.
  </p>
</div>"""
    return send_email(to, f"Cirqle - your {period} summary", text, html)

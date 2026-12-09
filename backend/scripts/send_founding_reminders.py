"""Email founding brands whose free membership year is ending (30 and 7 days
before) or has just ended, if they haven't added a card yet.

Run daily — the server's systemd timer does this (deploy/setup.sh):

    python scripts/send_founding_reminders.py              # send
    python scripts/send_founding_reminders.py --dry-run    # print, send nothing

Each email goes out once per founding year (Merchant.founding_reminded).
"""
import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

# Before app.db / app.mailer, which read their configuration at import time.
from dotenv import load_dotenv                                  # noqa: E402
load_dotenv(BACKEND_DIR / ".env")

from sqlmodel import Session                                    # noqa: E402

from app.db import engine                                       # noqa: E402
from app.founding import send_due_reminders                     # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print instead of emailing")
    args = ap.parse_args()
    with Session(engine) as session:
        counts = send_due_reminders(session, dry_run=args.dry_run)
    print(f"founding reminders: {counts['sent']} sent, {counts['failed']} failed")
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

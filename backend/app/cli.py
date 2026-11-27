"""Admin commands.

python -m app.cli create-user you@example.com       create the login user / reset password
python -m app.cli create-api-token you@example.com  token for the Apple Shortcut
python -m app.cli seed-companies                    add the starter list of company boards
python -m app.cli discover-commoncrawl --ats greenhouse --limit 200
                                                    queue boards found in Common Crawl
python -m app.cli verify-discoveries --limit 100    check queued boards (one API call each)
python -m app.cli generate-vapid                    web push keys to paste into .env
python -m app.cli check-alerts                      read the LinkedIn alert inbox once
"""

import argparse
import getpass
import json
import sys
from pathlib import Path

from sqlalchemy import select

from app.ats import board_url
from app.db import SessionLocal
from app.models import Company, User
from app.security import create_session, hash_password

SEED_FILE = Path(__file__).parent / "seed" / "companies.json"


def create_user(email: str) -> None:
    password = getpass.getpass("Password (min 12 characters): ")
    if len(password) < 12:
        sys.exit("Password too short.")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("Passwords don't match.")
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.lower()))
        if user:
            user.password_hash = hash_password(password)
            print(f"Updated password for {email}")
        else:
            db.add(User(email=email.lower(), password_hash=hash_password(password)))
            print(f"Created user {email}")
        db.commit()


def create_api_token(email: str, days: int) -> None:
    """A long-lived session token, sent as `Authorization: Bearer <token>`."""
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.lower()))
        if user is None:
            sys.exit(f"No user {email}. Run create-user first.")
        token = create_session(db, user, days=days)
    print(f"API token (valid {days} days; shown once, store it in the Shortcut):")
    print(token)


def seed_companies(path: Path = SEED_FILE) -> int:
    """Add seed companies that aren't in the database yet. Never changes existing rows."""
    entries = json.loads(path.read_text(encoding="utf-8"))
    added = 0
    with SessionLocal() as db:
        known = {(c.ats, c.ats_token) for c in db.scalars(select(Company))}
        for entry in entries:
            key = (entry["ats"], entry["token"])
            if key in known:
                continue
            db.add(
                Company(
                    name=entry["name"],
                    ats=entry["ats"],
                    ats_token=entry["token"],
                    careers_url=board_url(*key),
                    discovered_via="seed",
                    tier=2,
                    watch=False,
                    enabled=True,
                    consecutive_failures=0,
                )
            )
            known.add(key)
            added += 1
        db.commit()
    print(f"Added {added} companies ({len(entries) - added} already present).")
    return added


def discover_commoncrawl(ats: list[str], limit: int, max_pages: int | None) -> None:
    from app.agents import commoncrawl

    with SessionLocal() as db:
        stats = commoncrawl.seed(db, commoncrawl.make_client(), ats, limit, max_pages)
    print(f"Crawl {stats.index}: {stats.urls_seen} URLs, {stats.boards_found} boards, "
          f"{stats.queued} new queued for verification.")  # fmt: skip
    if stats.blocked:
        print("robots.txt refused: " + ", ".join(stats.blocked))
    print("Run `python -m app.cli verify-discoveries` (or wait for the hourly task).")


def verify_discoveries(limit: int) -> None:
    from app.agents import discovery
    from app.http.polite_fetch import get_client

    with SessionLocal() as db:
        stats = discovery.verify_pending(db, get_client(), limit)
    print(stats.as_dict())
    for board in stats.added:
        print("  added", board)


def vapid_keys() -> tuple[str, str]:
    """A new P-256 key pair for web push (VAPID), base64url without padding:
    (public key as the browser wants it: the uncompressed point, private key: raw 32 bytes).
    """
    import base64

    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    def b64(data: bytes) -> str:
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    private = key.private_numbers().private_value.to_bytes(32, "big")
    return b64(public), b64(private)


def generate_vapid() -> None:
    """Print keys for .env. Nothing is saved: the private key must never be committed."""
    public, private = vapid_keys()
    print("# Web push keys: paste into .env on the server (never commit them).")
    print("# Changing them later means every device has to subscribe again.")
    print(f"VAPID_PUBLIC_KEY={public}")
    print(f"VAPID_PRIVATE_KEY={private}")
    print("VAPID_SUBJECT=mailto:you@example.com  # your contact, required by push services")


def check_alerts() -> None:
    from app.agents import linkedin_alerts
    from app.config import get_settings
    from app.db import utcnow

    s = get_settings()
    if not s.imap_configured():
        sys.exit("Set IMAP_HOST, IMAP_USER and IMAP_APP_PASSWORD in .env first.")
    mailbox = linkedin_alerts.open_mailbox()
    try:
        with SessionLocal() as db:
            result = linkedin_alerts.read_alerts(db, mailbox, utcnow(), s.imap_max_messages)
    finally:
        mailbox.close()
    print(result.as_dict())


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create-user", help="create the login user, or reset its password").add_argument(
        "email"
    )
    token = sub.add_parser("create-api-token", help="token for the Apple Shortcut")
    token.add_argument("email")
    token.add_argument("--days", type=int, default=365)
    sub.add_parser("seed-companies", help="add the starter list of company job boards")
    from app.agents.commoncrawl import CDX_PATTERNS

    cc = sub.add_parser("discover-commoncrawl", help="queue job boards found in Common Crawl")
    cc.add_argument("--ats", action="append", choices=list(CDX_PATTERNS),
                    help="repeatable; default: every ATS")  # fmt: skip
    cc.add_argument("--limit", type=int, default=200, help="new boards per ATS")
    cc.add_argument("--max-pages", type=int, default=None, help="CDX pages per URL pattern")
    verify = sub.add_parser("verify-discoveries", help="check queued job boards")
    verify.add_argument("--limit", type=int, default=100)
    sub.add_parser("generate-vapid", help="print new web push (VAPID) keys for .env")
    sub.add_parser("check-alerts", help="read the LinkedIn alert inbox once (IMAP)")
    args = parser.parse_args()
    if args.command == "create-user":
        create_user(args.email)
    elif args.command == "create-api-token":
        create_api_token(args.email, args.days)
    elif args.command == "seed-companies":
        seed_companies()
    elif args.command == "discover-commoncrawl":
        discover_commoncrawl(args.ats or list(CDX_PATTERNS), args.limit, args.max_pages)
    elif args.command == "verify-discoveries":
        verify_discoveries(args.limit)
    elif args.command == "generate-vapid":
        generate_vapid()
    elif args.command == "check-alerts":
        check_alerts()


if __name__ == "__main__":
    main()

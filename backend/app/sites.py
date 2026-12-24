"""A practice's own web address: the owner enters it, adds DNS records, and it goes live once DNS proves it is theirs.

The TXT record is the proof. An A record alone is not enough: it shows the address points at Saarthi, not whose it is.
Caddy asks `/internal/domain-check` before it requests a certificate, so only live addresses of public practices get one.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

import dns.exception
import dns.resolver
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.db import get_db
from backend.app.launch_flow import _practice, owner_only
from backend.app.models import AuditLog, Practice, User
from backend.app.ratelimit import rate_limit
from backend.app.schemas import BaseModel

router = APIRouter()
domain_check_limit = rate_limit("domain_check", "RATE_LIMIT_DOMAIN_CHECK_PER_MIN", 10)
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}$")
LOCAL_ENDINGS = (".local", ".localhost", ".internal", ".invalid", ".test", ".example")


class DnsLookupError(Exception):
    """The name servers could not be asked, which says nothing about the records."""


class SiteDomainIn(BaseModel):
    domain: str


class SiteRecord(BaseModel):
    type: str
    name: str
    data: str
    ok: bool | None = None  # None until it was checked


class SiteDomainOut(BaseModel):
    ready: bool  # this server knows its own address, so records can be given
    domain: str | None = None
    live: bool = False
    public: bool = False  # the page is published and verified, so visitors can open it
    records: list[SiteRecord] = []


class SiteOut(BaseModel):
    slug: str | None = None
    name: str | None = None


def server_ip() -> str:
    return (os.getenv("SAARTHI_SERVER_IP") or "").strip()


def own_host() -> str:
    base = os.getenv("PUBLIC_BASE_URL") or f"https://{os.getenv('DOMAIN', 'localhost')}"
    return (urlsplit(base).hostname or "localhost").removeprefix("www.")


def proof(practice_id: int, domain: str) -> str:
    return "saarthi-" + hmac.new(settings.jwt_secret.encode(), f"domain:{practice_id}:{domain}".encode(), hashlib.sha256).hexdigest()[:32]


def records(practice_id: int, domain: str) -> list[SiteRecord]:
    return [SiteRecord(type="A", name=domain, data=server_ip()),
            SiteRecord(type="TXT", name=f"_saarthi.{domain}", data=proof(practice_id, domain))]


def lookup(name: str, kind: str) -> list[str]:
    try:
        answer = dns.resolver.resolve(name, kind, lifetime=5)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except dns.exception.DNSException as exc:
        raise DnsLookupError from exc
    return [b"".join(r.strings).decode(errors="replace") if kind == "TXT" else r.to_text() for r in answer]


def _out(p: Practice, checked: list[SiteRecord] | None = None) -> SiteDomainOut:
    return SiteDomainOut(ready=bool(server_ip()), domain=p.custom_domain, live=p.domain_live_at is not None,
                         public=p.status == "published" and p.verified,
                         records=checked or (records(p.id, p.custom_domain) if p.custom_domain and server_ip() else []))


def _live(db: Session, host: str) -> Practice | None:
    host = host.lower().rstrip(".").removeprefix("www.")
    return db.scalar(select(Practice).where(Practice.custom_domain == host, Practice.domain_live_at.is_not(None),
                                            Practice.status == "published", Practice.verified.is_(True))) if host else None


@router.get("/owner/practices/{practice_id}/domain", response_model=SiteDomainOut)
def get_domain(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner_only)) -> SiteDomainOut:
    return _out(_practice(db, practice_id, user))


@router.put("/owner/practices/{practice_id}/domain", response_model=SiteDomainOut)
def set_domain(practice_id: int, payload: SiteDomainIn, db: Session = Depends(get_db), user: User = Depends(owner_only)) -> SiteDomainOut:
    practice = _practice(db, practice_id, user)
    raw = payload.domain.strip().lower()
    host = (urlsplit(raw if "//" in raw else f"//{raw}").hostname or "").rstrip(".").removeprefix("www.")
    if not HOST_RE.match(host) or host.endswith(LOCAL_ENDINGS):
        raise HTTPException(status_code=422, detail="Enter an address you own, such as mypractice.in")
    if host == own_host() or host.endswith("." + own_host()):
        raise HTTPException(status_code=422, detail="That address belongs to Saarthi. Enter one you own.")
    if host != practice.custom_domain:
        practice.custom_domain, practice.domain_confirmed_at, practice.domain_live_at = host, datetime.now(timezone.utc), None
        db.add(AuditLog(action="domain.set", actor_id=user.id, entity_type="practice", entity_id=practice.id, details={"domain": host}))
        db.commit()
    return _out(practice)


@router.post("/owner/practices/{practice_id}/domain/check", response_model=SiteDomainOut, dependencies=[Depends(domain_check_limit)])
def check_domain(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner_only)) -> SiteDomainOut:
    practice = _practice(db, practice_id, user)
    domain = practice.custom_domain
    if not domain:
        raise HTTPException(status_code=409, detail="Enter your address first")
    if not server_ip():
        raise HTTPException(status_code=409, detail="Own web addresses are not switched on for this server yet")
    checked = records(practice.id, domain)
    try:
        for r in checked:
            found = lookup(r.name, r.type)
            r.ok = r.data in found and (r.type != "A" or set(found) == {r.data})  # a second A record sends some visitors elsewhere
    except DnsLookupError:
        raise HTTPException(status_code=503, detail="The records could not be looked up just now. Try again in a minute.") from None
    if all(r.ok for r in checked) and practice.domain_live_at is None:
        # Proof in DNS today beats an older claim: the address may have changed hands.
        db.execute(update(Practice).where(Practice.custom_domain == domain, Practice.id != practice.id)
                   .values(custom_domain=None, domain_confirmed_at=None, domain_live_at=None))
        practice.domain_live_at = datetime.now(timezone.utc)
        db.add(AuditLog(action="domain.live", actor_id=user.id, entity_type="practice", entity_id=practice.id, details={"domain": domain}))
        db.commit()
    return _out(practice, checked)


@router.delete("/owner/practices/{practice_id}/domain", response_model=SiteDomainOut)
def remove_domain(practice_id: int, db: Session = Depends(get_db), user: User = Depends(owner_only)) -> SiteDomainOut:
    practice = _practice(db, practice_id, user)
    if practice.custom_domain:
        db.add(AuditLog(action="domain.remove", actor_id=user.id, entity_type="practice", entity_id=practice.id, details={"domain": practice.custom_domain}))
        practice.custom_domain = practice.domain_confirmed_at = practice.domain_live_at = None
        db.commit()
    return _out(practice)


@router.get("/site", response_model=SiteOut)
def site(request: Request, db: Session = Depends(get_db)) -> SiteOut:
    """Which practice this web address belongs to, if any. The home page shows that practice instead of Saarthi's own."""
    practice = _live(db, (request.headers.get("host") or "").split(":")[0])
    return SiteOut(slug=practice.slug, name=practice.name) if practice else SiteOut()


@router.get("/internal/domain-check", status_code=204, response_class=Response)
def domain_check(domain: str, db: Session = Depends(get_db)) -> Response:
    """Asked by Caddy before it requests a certificate. It reveals only what opening the address would."""
    if _live(db, domain) is None:
        raise HTTPException(status_code=404, detail="Unknown address")
    return Response(status_code=204)

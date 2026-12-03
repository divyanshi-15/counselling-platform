import smtplib
from datetime import timedelta
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from backend.app import outbox
from backend.app.db import SessionLocal
from backend.app.models import ContactMessage, OutboxEvent


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k, v in {"SMTP_HOST": "smtp.test", "SMTP_PORT": "1025", "SMTP_SECURE": "none", "SMTP_USER": "", "SMTP_PASS": "",
                 "SMTP_FROM": "box@test.in", "OUTBOX_BACKOFF_BASE_SECONDS": "0", "OUTBOX_RELAY_MIN_AGE_SECONDS": "0"}.items():
        monkeypatch.setenv(k, v)
    yield
    with SessionLocal() as db:
        db.execute(delete(OutboxEvent).where(OutboxEvent.idempotency_key.like("t-%")))
        db.commit()


@pytest.fixture
def smtp():
    conn = MagicMock()
    conn.__enter__.return_value = conn
    with patch("smtplib.SMTP", return_value=conn):
        yield conn


def key() -> str:
    return f"t-{uuid4().hex}"


def mail(db, k, **kw):
    return outbox.add(db, "email", k, {"to": "a@example.com", "subject": "Hi", "body": "Secret body"}, **kw)


def row(event_id) -> OutboxEvent:
    with SessionLocal() as db:
        return db.get(OutboxEvent, event_id)


def test_same_key_is_one_event_and_one_send(smtp) -> None:
    k = key()
    with SessionLocal() as db:
        a, b = mail(db, k), mail(db, k)
        db.commit()
        assert a.id == b.id
    assert outbox.dispatch(a.id) == "sent"
    assert outbox.dispatch(a.id) == "sent"  # already final: nothing sent again
    assert smtp.send_message.call_count == 1


def test_event_is_only_stored_if_the_business_transaction_commits(smtp) -> None:
    k = key()
    with SessionLocal() as db:
        mail(db, k)
        db.rollback()  # the change that would have caused the email failed
    with SessionLocal() as db:
        assert db.scalar(select(OutboxEvent).where(OutboxEvent.idempotency_key == k)) is None
    smtp.send_message.assert_not_called()


def test_a_crash_between_commit_and_send_loses_nothing(smtp) -> None:
    with SessionLocal() as db:
        event = mail(db, key())
        db.commit()
    # ... the process dies here, before dispatch. The relay finds the event.
    assert row(event.id).status == "pending" and smtp.send_message.call_count == 0
    assert outbox.relay_due() >= 1
    assert row(event.id).status == "sent"
    sent_so_far = smtp.send_message.call_count  # other tests may leave events behind; they go out too
    outbox.relay_due()
    assert smtp.send_message.call_count == sent_so_far  # and nothing is sent twice


def test_provider_outage_retries_with_backoff_then_sends(smtp, monkeypatch) -> None:
    monkeypatch.setenv("OUTBOX_BACKOFF_BASE_SECONDS", "60")
    smtp.send_message.side_effect = OSError("connection refused")
    with SessionLocal() as db:
        event = mail(db, key())
        db.commit()
    assert outbox.dispatch(event.id) == "pending"
    waiting = row(event.id)
    assert waiting.attempts == 1 and waiting.next_attempt_at > waiting.updated_at and waiting.last_error == "OSError"
    assert outbox.dispatch(event.id) == "pending" and row(event.id).attempts == 1  # not due yet: not attempted
    smtp.send_message.side_effect = None
    with SessionLocal() as db:
        db.execute(update(OutboxEvent).where(OutboxEvent.id == event.id).values(next_attempt_at=outbox._now() - timedelta(seconds=1)))
        db.commit()
    assert outbox.relay_due() >= 1 and row(event.id).status == "sent" and row(event.id).attempts == 2


def test_event_dies_after_max_tries_and_a_refused_recipient_dies_at_once(smtp) -> None:
    smtp.send_message.side_effect = OSError("down")
    with SessionLocal() as db:
        event = mail(db, key(), max_tries=2)
        db.commit()
    assert outbox.dispatch(event.id, force=True) == "pending"
    assert outbox.dispatch(event.id, force=True) == "dead"
    smtp.send_message.side_effect = smtplib.SMTPRecipientsRefused({})
    with SessionLocal() as db:
        refused = mail(db, key())
        db.commit()
    assert outbox.dispatch(refused.id) == "dead" and row(refused.id).last_error == "recipient refused"


def test_final_states_scrub_the_payload(smtp) -> None:
    with SessionLocal() as db:
        event = mail(db, key())
        db.commit()
    outbox.dispatch(event.id)
    final = row(event.id)
    assert final.status == "sent" and "Secret body" not in str(final.payload) and "a@example.com" not in str(final.payload)


def test_not_configured_is_final_and_sends_nothing(smtp, monkeypatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "")
    with SessionLocal() as db:
        event = mail(db, key())
        db.commit()
    assert outbox.dispatch(event.id) == "not_configured"
    smtp.send_message.assert_not_called()


def test_a_process_that_died_mid_send_is_recovered_by_the_relay(smtp) -> None:
    with SessionLocal() as db:
        event = mail(db, key())
        db.commit()
    with SessionLocal() as db:  # claimed as `sending`, then the process was killed
        db.execute(update(OutboxEvent).where(OutboxEvent.id == event.id).values(
            status="sending", attempts=1, updated_at=outbox._now() - timedelta(minutes=10)))
        db.commit()
    outbox.relay_due()
    assert row(event.id).status == "sent" and smtp.send_message.call_count >= 1  # at-least-once: this is the resend window


def test_final_hook_updates_the_row_that_caused_the_event(smtp) -> None:
    from backend.app import contact  # noqa: F401  (registers the hook)

    with SessionLocal() as db:
        msg = ContactMessage(name="A", email="a@example.com", message=f"t-{uuid4().hex}", idempotency_key=key(), email_status="pending")
        db.add(msg)
        db.flush()
        event = mail(db, key(), ref_type="contact_message", ref_id=msg.id)
        db.commit()
        msg_id = msg.id
    outbox.dispatch(event.id)
    with SessionLocal() as db:
        assert db.get(ContactMessage, msg_id).email_status == "sent"
        db.execute(delete(ContactMessage).where(ContactMessage.id == msg_id))
        db.commit()


def test_dns_events_are_never_retried_in_the_background(monkeypatch) -> None:
    from backend.app import domains

    calls = []

    def failing(self, domain, records):
        calls.append(domain)
        raise domains.DnsWriteError("GoDaddy could not be reached")

    monkeypatch.setattr(domains.GoDaddyProvider, "apply_records", failing)
    with SessionLocal() as db:
        event = outbox.add(db, "dns", key(), {"domain": "example.com", "records": [{"type": "A", "name": "@", "data": "192.0.2.1", "ttl": 600}]},
                           auto_retry=False)
        db.commit()
    assert outbox.dispatch(event.id, force=True) == "pending"
    assert outbox.relay_due() == 0 and calls == ["example.com"]  # the relay left it alone
    assert row(event.id).last_error == "GoDaddy could not be reached"
    monkeypatch.setattr(domains.GoDaddyProvider, "apply_records", lambda self, d, r: calls.append("ok"))
    assert outbox.dispatch(event.id, force=True) == "sent"  # the owner tried again
    assert outbox.dispatch(event.id, force=True) == "sent" and calls == ["example.com", "ok"]  # and a repeat writes nothing

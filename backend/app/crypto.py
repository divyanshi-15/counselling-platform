"""Encryption of clinical text before it reaches the database (docs/adr/0006).

AES-256-GCM with a random nonce per value. Each column has its own key, derived from the active master key, and the
column's name is authenticated, so a value copied into another column does not decrypt. A stored value names the master
key that made it, so keys can be rotated: put the new key first in CLINICAL_KEYS, keep the old one, and run
`python -m backend.scripts.reencrypt`.

CLINICAL_KEYS="k2:<base64 of 32 bytes>,k1:<base64 of 32 bytes>". Losing the keys loses the text: back them up apart from
the database."""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import json
import os
import re
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import JSON, Text, TypeDecorator
from sqlalchemy.engine import Connection
from sqlalchemy.sql import text as sql_text

PREFIX = "enc:"
# Development and test data only. It is public, so production refuses to start without a real key; it stays readable so
# that data written before a key was set can be moved to the new key.
_DEV_KEY = ("dev", hashlib.sha256(b"saarthi development key, never for real data").digest())
_KEY_ID = re.compile(r"[a-z0-9]{1,12}")


class KeyConfigError(RuntimeError):
    pass


class DecryptionError(RuntimeError):
    """Wrong or missing key, or a value that was changed outside the app."""


@functools.lru_cache(maxsize=4)
def _parse_keys(raw: str) -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    for part in filter(None, (p.strip() for p in raw.split(","))):
        key_id, _, encoded = part.partition(":")
        try:
            key = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise KeyConfigError(f"CLINICAL_KEYS: key '{key_id}' is not valid base64") from exc
        if not _KEY_ID.fullmatch(key_id) or key_id == "dev" or key_id in keys or len(key) != 32:
            raise KeyConfigError("CLINICAL_KEYS must be id:base64 pairs with unique lowercase ids and 32-byte keys")
        keys[key_id] = key
    return keys


def _keys() -> dict[str, bytes]:
    """Active key first."""
    return _parse_keys(os.getenv("CLINICAL_KEYS", "")) | dict([_DEV_KEY])


def assert_keys_configured() -> None:
    if not _parse_keys(os.getenv("CLINICAL_KEYS", "")) and os.getenv("APP_ENV", "development") == "production":
        raise KeyConfigError("CLINICAL_KEYS must be set when APP_ENV=production (see .env.example)")


@functools.lru_cache(maxsize=256)
def _derive(master: bytes, purpose: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"saarthi-clinical-v1", info=purpose.encode()).derive(master)


def active_key_id() -> str:
    return next(iter(_keys()))


def derive_key(purpose: str, key_id: str) -> bytes:
    """A key for something other than encryption, such as sealing the audit log. A key that is no longer configured is a KeyError."""
    return _derive(_keys()[key_id], purpose)


def encrypt(value: str, column: str) -> str:
    key_id, master = next(iter(_keys().items()))
    nonce = os.urandom(12)
    sealed = AESGCM(_derive(master, column)).encrypt(nonce, value.encode(), column.encode())
    return f"{PREFIX}{key_id}:{base64.b64encode(nonce + sealed).decode()}"


def decrypt(stored: str, column: str) -> str:
    """Text without the prefix was written before encryption existed and is returned as it is."""
    if not stored.startswith(PREFIX):
        return stored
    key_id, _, encoded = stored[len(PREFIX):].partition(":")
    master = _keys().get(key_id)
    if master is None:
        raise DecryptionError(f"No key '{key_id}' in CLINICAL_KEYS for {column}")
    try:
        blob = base64.b64decode(encoded, validate=True)
        return AESGCM(_derive(master, column)).decrypt(blob[:12], blob[12:], column.encode()).decode()
    except (InvalidTag, ValueError) as exc:
        raise DecryptionError(f"A stored value in {column} could not be decrypted") from exc


def encrypt_bytes(data: bytes, purpose: str) -> bytes:
    """For files: `<key id>:<nonce><sealed bytes>`."""
    key_id, master = next(iter(_keys().items()))
    nonce = os.urandom(12)
    return f"{key_id}:".encode() + nonce + AESGCM(_derive(master, purpose)).encrypt(nonce, data, purpose.encode())


def decrypt_bytes(blob: bytes, purpose: str) -> bytes:
    key_id, _, rest = blob.partition(b":")
    master = _keys().get(key_id.decode(errors="replace"))
    if master is None:
        raise DecryptionError(f"No key for a {purpose} file")
    try:
        return AESGCM(_derive(master, purpose)).decrypt(rest[:12], rest[12:], purpose.encode())
    except InvalidTag as exc:
        raise DecryptionError(f"A {purpose} file could not be decrypted") from exc


def seal_json(value: Any, column: str, clear: tuple[str, ...] = ()) -> dict[str, Any]:
    """`clear` keys stay outside the envelope because queries filter on them; they may only ever be ids."""
    visible = {k: value[k] for k in clear if k in value} if isinstance(value, dict) else {}
    return visible | {"enc": encrypt(json.dumps(value, ensure_ascii=False), column)}


def open_json(stored: Any, column: str) -> Any:
    if isinstance(stored, dict) and isinstance(stored.get("enc"), str) and stored["enc"].startswith(PREFIX):
        return json.loads(decrypt(stored["enc"], column))
    return stored


class EncryptedText(TypeDecorator):
    impl = Text
    cache_ok = True

    def __init__(self, column: str) -> None:
        super().__init__()
        self.column = column

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        return None if value is None else encrypt(value, self.column)

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:
        return None if value is None else decrypt(value, self.column)


class EncryptedJSON(TypeDecorator):
    impl = JSON
    cache_ok = True

    def __init__(self, column: str, clear: tuple[str, ...] = ()) -> None:
        super().__init__()
        self.column, self.clear = column, clear

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return None if value is None else seal_json(value, self.column, self.clear)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        return open_json(value, self.column)


# ---------- searching encrypted case notes ----------

def blind_tokens(lexemes: list[str], client_id: int) -> list[str]:
    """Keyed hashes of a note's words, different for every client, so full-text search works without storing the words.
    What remains visible is which of one client's own notes share a word."""
    master = next(iter(_keys().values()))
    key = _derive(master, f"case_memory_chunks.tsv:{client_id}")
    return sorted({"h" + hmac.new(key, w.encode(), hashlib.sha256).hexdigest()[:20] for w in lexemes})


# ---------- moving stored values to the active key ----------

def rewrite(conn: Connection, table: str, column: str, kind: str, clear: tuple[str, ...] = (), *, to_plain: bool = False,
            batch: int = 500) -> int:
    """Encrypt what is still plain and re-encrypt what an older key sealed. Safe to stop and run again."""
    name, active, done, last = f"{table}.{column}", next(iter(_keys())), 0, 0
    while True:
        rows = conn.execute(sql_text(f'SELECT id, "{column}" FROM {table} WHERE id > :last AND "{column}" IS NOT NULL ORDER BY id LIMIT :n'),
                            {"last": last, "n": batch}).all()
        if not rows:
            return done
        for row_id, stored in rows:
            last = row_id
            sealed = stored.get("enc") if kind == "json" and isinstance(stored, dict) else stored
            is_sealed = isinstance(sealed, str) and sealed.startswith(PREFIX)
            if (to_plain and not is_sealed) or (not to_plain and is_sealed and str(sealed).startswith(f"{PREFIX}{active}:")):
                continue
            if kind == "json":
                value = open_json(stored, name)
                if value is None:
                    continue
                new = json.dumps(value if to_plain else seal_json(value, name, clear))
                conn.execute(sql_text(f'UPDATE {table} SET "{column}" = CAST(:v AS json) WHERE id = :id'), {"v": new, "id": row_id})
            else:
                plain = decrypt(stored, name)
                conn.execute(sql_text(f'UPDATE {table} SET "{column}" = :v WHERE id = :id'),
                             {"v": plain if to_plain else encrypt(plain, name), "id": row_id})
            done += 1


def reindex_case_memory(conn: Connection) -> int:
    """Rebuild the hashed search tokens with the active key."""
    rows = conn.execute(sql_text("SELECT id, client_id, text FROM case_memory_chunks")).all()
    for row_id, client_id, stored in rows:
        words = conn.scalar(sql_text("SELECT tsvector_to_array(to_tsvector('english', :t))"), {"t": decrypt(stored, "case_memory_chunks.text")})
        conn.execute(sql_text("UPDATE case_memory_chunks SET tsv = array_to_tsvector(CAST(:w AS text[])) WHERE id = :id"),
                     {"w": blind_tokens(words, client_id), "id": row_id})
    return len(rows)

"""Print a new key for browser notifications: python -m backend.scripts.make_push_key. Put it in .env and keep it:
changing it later turns notifications off in every browser that had them."""
from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric import ec


def new_key() -> str:
    value = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return base64.urlsafe_b64encode(value.to_bytes(32, "big")).rstrip(b"=").decode()


if __name__ == "__main__":
    print(f"VAPID_PRIVATE_KEY={new_key()}")

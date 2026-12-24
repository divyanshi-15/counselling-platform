"""Accounts: sign-in, sessions and passwords."""
from __future__ import annotations


def test_the_app_hashes_passwords_at_full_strength(cheap_password_hashing) -> None:
    real = cheap_password_hashing  # what the app uses outside tests
    assert real.time_cost >= 3 and real.memory_cost >= 64 * 1024 and real.type.name == "ID"

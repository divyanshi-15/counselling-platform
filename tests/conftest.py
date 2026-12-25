from __future__ import annotations

import os

os.environ["WARM_SAFETY_MODEL"] = "0"  # tests load the model when they need it
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JOBS_INLINE", "1")  # background jobs run in-process so tests see their effects at once
os.environ["SMTP_HOST"] = ""  # .env may hold real mail credentials; tests that need SMTP set their own fake
os.environ["JWT_SECRET"] = "test-only-signing-secret-never-used-elsewhere"
os.environ["CLINICAL_KEYS"] = "t1:" + "dGVzdC1vbmx5LWtleS1uZXZlci11c2VkLWVsc2V3aGU="
os.environ["TRANSCRIBER"] = "fake"
os.environ["LLM_CACHE"] = "0"  # replies are never cached unless a test turns the cache on
import tempfile

os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="saarthi-test-uploads-")  # always: compose points it at the real uploads volume
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/counselling_test")

import pytest
from alembic import command
from alembic.config import Config


@pytest.fixture(scope="session", autouse=True)
def migrate_test_schema() -> None:
	config = Config("backend/alembic.ini")
	command.upgrade(config, "head")


@pytest.fixture(scope="session", autouse=True)
def cheap_password_hashing():
	"""Seeding hashes many passwords; production-strength Argon2 made that most of the suite's run time.
	tests/test_accounts.py checks the strength the app really uses."""
	from argon2 import PasswordHasher

	from backend.app import auth

	original, auth.pwd_context = auth.pwd_context, PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
	yield original
	auth.pwd_context = original


@pytest.fixture(scope="session", autouse=True)
def fake_embedder():
	"""Unit tests never load or download the real embedding model."""
	from backend.app import embeddings

	def _forbidden(*args, **kwargs):
		raise RuntimeError("Real embedding model must not load in tests")

	original = embeddings.FastEmbedEmbedder
	embeddings.FastEmbedEmbedder = _forbidden
	embeddings.set_embedder(embeddings.FakeEmbedder())
	# FakeEmbedder is lexical: unrelated text scores ~0.5, so tests use a stricter cut-off than production (0.5). Judge wording with eval_risk, not here.
	from backend.app import safety
	safety.RISK_THRESHOLD = 0.85
	yield
	embeddings.FastEmbedEmbedder = original
	embeddings.set_embedder(None)


@pytest.fixture(autouse=True)
def reset_rate_limits():
	from backend.app import llm_cache, ratelimit

	ratelimit.reset()
	llm_cache.reset()
	yield
	ratelimit.reset()

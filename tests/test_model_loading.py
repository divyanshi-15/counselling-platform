"""The safety model is slow to load, so it is loaded once, however many people arrive while it loads."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.app import embeddings, safety


def test_requests_that_arrive_together_share_one_load(monkeypatch: pytest.MonkeyPatch) -> None:
    loads: list[int] = []

    class Slow(embeddings.FakeEmbedder):
        def __init__(self) -> None:
            loads.append(1)
            time.sleep(0.05)

    monkeypatch.setattr(embeddings, "FastEmbedEmbedder", Slow)
    monkeypatch.setattr(embeddings, "_embedder", None)
    with ThreadPoolExecutor(8) as pool:
        assert len({id(e) for e in pool.map(lambda _: embeddings.get_embedder(), range(8))}) == 1
    assert loads == [1]


def test_a_model_that_cannot_load_does_not_stop_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise OSError("no model file")

    monkeypatch.setattr(embeddings, "FastEmbedEmbedder", broken)
    monkeypatch.setattr(embeddings, "_embedder", None)
    safety.warm_up()
    assert safety.risk_scan("I want to end my life")["flagged"] is True

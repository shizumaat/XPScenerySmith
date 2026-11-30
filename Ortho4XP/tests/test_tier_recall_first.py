"""#2343: the reuse decision reads what the storage tier brought back."""
from __future__ import annotations

from o4_engine import session as SESSION


def test_the_tier_gives_back_the_tile_before_the_reuse_decision(monkeypatch):
    calls = []
    monkeypatch.setattr(SESSION, "_recall_from_tier",
                        lambda tile: calls.append("recall"))

    def decide(tile, key):
        calls.append("decide")
        return "run", "why"
    monkeypatch.setattr(SESSION.FASTPATH, "step_decision", decide)
    engine = SESSION.EngineSession.__new__(SESSION.EngineSession)
    assert engine._reuse_step(object(), (64, -52), "vector", 0.0, 1.0) is False
    assert calls == ["recall", "decide"]

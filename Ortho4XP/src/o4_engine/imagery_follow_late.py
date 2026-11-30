"""Tiers that landed after X-Plane read their square (#2320): what it keeps
showing coarse until a scenery reload.

A spawn's own squares are judged when its episode settles
(``O4_Imagery_Spawn``).  In flight a tier lands late all the time, and only
the user's reload shows it; nothing said so after the spawn's offer was
taken.  :class:`LateSquares` keeps those squares and answers the ones the
camera still sees coarse, so the follow job can OFFER a reload again
(``reload_offer``; X-Plane is never asked unless the user clicks).

Pure: no I/O, no clock; the follow job passes the time and its rows.
"""
from __future__ import annotations

import O4_Imagery_OnDemand_Index as INDEX
import O4_Imagery_Spawn as SPAWN
import O4_Imagery_Tier_Plan as PLAN

__all__ = ["LateSquares"]


class LateSquares:
    """The squares waiting for a reload: ``{key: tier X-Plane read}``."""

    def __init__(self):
        self.waiting: dict[str, int] = {}
        self._pending = False           # an offer was pending at the last look
        self._asked_at = float("-inf")  # the last offer, or the user's reload

    def note(self, key: str, had_tier: int) -> None:
        """``key`` landed late; X-Plane holds its ``had_tier`` file."""
        self.waiting.setdefault(key, had_tier)

    def read_again(self) -> None:
        """X-Plane read its textures again: nothing waits."""
        self.waiting.clear()

    def due(self, rows, lat: float, lon: float, now: float,
            pending: bool) -> list:
        """The squares a reload offered now would sharpen: none while an
        offer is ``pending``, nor for ``RELOAD_QUIET_S`` after one or after
        the user took it."""
        if self._pending and not pending:       # the user reloaded
            self.waiting.clear()
            self._asked_at = now
        self._pending = pending
        if pending or now - self._asked_at < SPAWN.RELOAD_QUIET_S:
            return []
        seen = sorted(key for key, had in self.waiting.items()
                      if key in rows and self._inside(rows[key], had, lat, lon))
        if seen:
            self._asked_at = now
        return seen

    @staticmethod
    def _inside(row, had: int, lat: float, lon: float) -> bool:
        """Does a camera here want a finer file than X-Plane read?"""
        if had + 1 >= len(PLAN.CROSSING_S):
            return False
        radius = PLAN.CROSSING_S[had + 1] * float(row.get("load_size_m") or 0.0)
        return INDEX.distance_m(row, lat, lon) <= radius

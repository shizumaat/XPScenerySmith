"""A LANE'S ENGINE NEVER WRITES THE USER'S ANSWERS.

``~/.ortho4xp`` holds the answers the user gave the app: the packs' choices,
the Gateway answers, the rebuilds still owed (``pack_choice.store_path``).
An :class:`~o4_engine.session.EngineSession` run from a lane's checkout (a
LINKED git worktree: its ``.git`` is a file) with the user's own HOME reads
them and writes into them.  Such a session is REFUSED when it is made; the
run gives itself a HOME of its own.  The packaged app and the main checkout
are never refused, and a run whose stores are redirected is not."""
from __future__ import annotations

import os
import sys

__all__ = ["LaneHomeRefused", "require_private_home"]


class LaneHomeRefused(RuntimeError):
    """A lane's engine session over the user's own ``~/.ortho4xp``."""


def _account_home() -> str:
    """The account's home folder, whatever ``HOME`` says."""
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError, AttributeError):     # Windows
        return os.path.expanduser("~")


def _linked_worktree(start: str) -> str:
    """The linked git worktree ``start`` is in, ``""`` for none."""
    folder = os.path.abspath(start)
    while True:
        git = os.path.join(folder, ".git")
        if os.path.exists(git):
            return folder if os.path.isfile(git) else ""
        up = os.path.dirname(folder)
        if up == folder:
            return ""
        folder = up


def require_private_home() -> None:
    """Raise :class:`LaneHomeRefused` in a lane's checkout whose answers
    stores are the user's own."""
    if getattr(sys, "frozen", False):
        return
    tree = _linked_worktree(os.path.dirname(os.path.abspath(__file__)))
    if not tree:
        return
    from auto_patch_v2.airport import pack_choice as _PC
    stores = os.path.dirname(_PC.store_path("x"))
    users = os.path.join(_account_home(), ".ortho4xp")
    if os.path.realpath(stores) != os.path.realpath(users):
        return
    raise LaneHomeRefused(
        f"REFUSED: an EngineSession in the lane checkout {tree} would read and "
        f"write the user's own answers in {users}.  Run it with a HOME of its "
        f"own (HOME=<scratch folder>, ORTHO4XP_DATA_ROOT=<its data folder>).")

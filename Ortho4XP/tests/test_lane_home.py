"""A lane's EngineSession never reads or writes the user's ``~/.ortho4xp``
(``o4_engine.lane_home``); the suite's own stores are a tmp folder."""
from __future__ import annotations

import os
import sys

import O4_File_Names as FNAMES
import pytest
from auto_patch_v2.airport import pack_choice as PC
from o4_engine import lane_home as LH
from o4_engine.session import EngineSession


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A pretend account home whose stores the engine would write."""
    monkeypatch.setattr(LH, "_account_home", lambda: str(tmp_path / "home"))
    monkeypatch.setattr(FNAMES, "data_root_pointer_file",
                        str(tmp_path / "home" / ".ortho4xp" / "data_root.txt"))
    return tmp_path


def test_a_lane_session_over_the_users_home_is_refused(home, monkeypatch):
    monkeypatch.setattr(LH, "_linked_worktree", lambda start: "/lane")
    with pytest.raises(LH.LaneHomeRefused, match="HOME of its own"):
        EngineSession()
    assert not os.path.exists(home / "home")


def test_a_home_of_its_own_the_app_and_the_main_checkout_run(home, monkeypatch):
    monkeypatch.setattr(LH, "_linked_worktree", lambda start: "")
    EngineSession()
    monkeypatch.setattr(LH, "_linked_worktree", lambda start: "/lane")
    with monkeypatch.context() as mp:
        mp.setattr(sys, "frozen", True, raising=False)
        EngineSession()
    monkeypatch.setattr(LH, "_account_home", lambda: str(home / "other"))
    EngineSession()


def test_a_linked_worktree_is_one_whose_git_is_a_file(tmp_path):
    inner = tmp_path / "tree" / "Ortho4XP" / "src"
    inner.mkdir(parents=True)
    git = tmp_path / "tree" / ".git"
    git.write_text("gitdir: x\n", encoding="utf-8", newline="\n")
    assert LH._linked_worktree(str(inner)) == str(tmp_path / "tree")
    git.unlink()
    git.mkdir()
    assert LH._linked_worktree(str(inner)) == ""


def test_the_suites_answers_are_not_the_users():
    assert not PC.store_path("x").startswith(
        os.path.join(LH._account_home(), ".ortho4xp"))

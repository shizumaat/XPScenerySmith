"""The coastline band's detail per tier (owner 2026-11-28, #2318).

Near (< 10 km of an airport), mid (< 30 km) and far each pick their own
detail (``coastline_detail_near_m`` / ``_mid_m`` / ``_far_m``, default
"auto" = 10 / 20 / 30 m, the graded ladder unchanged); the reaches stay
fixed.  The older single ``coastline_elevation_level`` pins every tier left
at "auto".  A fine level warns in both UIs and in the build log, in the
engine's words.  Headless: the synthetic band of ``test_elevation_coastline``
through ``test_coastline_elevation_level._run_band``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "src")
)
sys.path.insert(0, os.path.dirname(__file__))

import O4_Cfg_Vars  # noqa: E402
import O4_Coastline_Band_Detail as DETAIL  # noqa: E402
import O4_Elevation_Level as ELEVATION_LEVEL  # noqa: E402
import O4_File_Names as FNAMES  # noqa: E402
import O4_Settings_Model as SM  # noqa: E402
import test_coastline_elevation_level as LEVEL  # noqa: E402
import test_elevation_coastline as COAST  # noqa: E402

NEAR, MID, FAR = (name for _tier, name in DETAIL.TIER_SETTINGS)
REPO = Path(__file__).resolve().parents[2]


def _by_cell(records):
    return {r["cell"]: (r["resolution_m"], os.path.basename(r["path"]))
            for r in records}


def _tiers(monkeypatch, tmp_path):
    """cell -> tier, read off the "auto" band's graded resolutions."""
    records, _stamp, _cells = LEVEL._run_band(
        monkeypatch, tmp_path, COAST._install_laddered_provider)
    tier_of = {COAST.NEAR_RESOLUTION_M: "near", COAST.MID_RESOLUTION_M: "mid",
               COAST.FAR_RESOLUTION_M: "far"}
    tiers = {r["cell"]: tier_of[r["resolution_m"]] for r in records}
    assert set(tiers.values()) == {"near", "mid", "far"}
    return tiers


# --- the settings ------------------------------------------------------
def test_three_tile_settings_default_auto_with_the_old_words():
    for tier, name in DETAIL.TIER_SETTINGS:
        spec = O4_Cfg_Vars.cfg_vars[name]
        assert spec["default"] == "auto"
        assert spec["value_labels"]["auto"] == \
            DETAIL.TIER_DEFAULT_M[tier] + " m (default)"
        assert name in O4_Cfg_Vars.list_vector_vars
        setting = SM.get_setting(name)
        assert setting.scope == "tile" and not setting.advanced
        assert name in SM.CURATED_TILE_SETTINGS


@pytest.mark.parametrize("tier, value, warned", [
    ("near", "2", True), ("near", "1", True), ("near", "0.5", True),
    ("near", "5", False), ("near", "auto", False),
    ("mid", "2", True), ("mid", "5", False), ("mid", "10", False),
    ("far", "1", True), ("far", "5", False), ("far", "auto", False),
])
def test_warning_thresholds(tier, value, warned):
    try:
        level_m = float(value)
    except ValueError:
        level_m = None
    assert DETAIL.warns(tier, level_m) is warned
    name = dict(DETAIL.TIER_SETTINGS)[tier]
    words = SM.get_setting(name).warning_for(value)
    assert words == (DETAIL.FINE_DETAIL_WARNING if warned else "")


def test_the_old_setting_warns_on_its_fine_levels():
    setting = SM.get_setting("coastline_elevation_level")
    assert setting.warning_for("1") == DETAIL.FINE_DETAIL_WARNING
    assert setting.warning_for("0.5") == DETAIL.FINE_DETAIL_WARNING
    assert setting.warning_for("5") == ""


def test_a_default_tile_stamps_nothing_new():
    import auto_patch.provenance as PROV

    for _tier, name in DETAIL.TIER_SETTINGS:
        assert name in PROV.DEM_TILE_SETTINGS
        assert PROV._STAMPED_WHEN_SET[name] == "auto"


def test_the_mac_app_reads_the_same_warning():
    snapshot = json.loads((REPO / "Sources" / "SceneryKit" / "Resources"
                           / "o4_schema_snapshot.json").read_text("utf-8"))
    for _tier, name in DETAIL.TIER_SETTINGS:
        assert snapshot["vars"][name]["valueWarnings"] == \
            O4_Cfg_Vars.cfg_vars[name]["value_warnings"]
    view = (REPO / "Sources" / "XPTerrainBuilder" / "SettingsView.swift"
            ).read_text("utf-8")
    assert "variable.warning(" in view


# --- the band ----------------------------------------------------------
@LEVEL.needs_gdal
def test_tiers_at_auto_are_byte_identical_to_the_settings_absent(
        monkeypatch, tmp_path):
    absent = LEVEL._run_band(monkeypatch, tmp_path, COAST._install_provider)
    auto = LEVEL._run_band(monkeypatch, tmp_path, COAST._install_provider,
                           **{NEAR: "auto", MID: "auto", FAR: "auto"})
    assert _by_cell(absent[0]) == _by_cell(auto[0])
    assert absent[1] == auto[1] and absent[2] == auto[2]


@LEVEL.needs_gdal
def test_the_old_pin_sets_every_tier(monkeypatch, tmp_path):
    old = LEVEL._run_band(
        monkeypatch, tmp_path, COAST._install_laddered_provider, "5")
    new = LEVEL._run_band(
        monkeypatch, tmp_path, COAST._install_laddered_provider,
        **{NEAR: "5", MID: "5", FAR: "5"})
    assert _by_cell(old[0]) == _by_cell(new[0])
    assert old[1] == new[1] and old[2] == new[2]
    # A tier's own setting wins over the old pin.
    mixed = LEVEL._run_band(
        monkeypatch, tmp_path, COAST._install_laddered_provider, "5",
        **{FAR: "30"})
    tiers = _tiers(monkeypatch, tmp_path)
    for cell, (resolution_m, _name) in _by_cell(mixed[0]).items():
        assert resolution_m == (30.0 if tiers[cell] == "far" else 5.0)


@LEVEL.needs_gdal
def test_each_tier_reaches_its_own_cells(monkeypatch, tmp_path):
    tiers = _tiers(monkeypatch, tmp_path)
    records, stamp, _cells = LEVEL._run_band(
        monkeypatch, tmp_path, COAST._install_laddered_provider,
        **{NEAR: "1", FAR: "20"})
    lidar = FNAMES.rung_path_token(COAST.LIDAR_RUNG_LABEL)
    expected = {"near": 1.0, "mid": COAST.MID_RESOLUTION_M, "far": 20.0}
    by_cell = _by_cell(records)
    assert set(by_cell) == set(tiers)
    for cell, (resolution_m, name) in by_cell.items():
        assert resolution_m == expected[tiers[cell]], cell
        assert (lidar in name) is (tiers[cell] == "near"), cell
    # The pinned 1 m near cells densify the grid like a 1 m level.
    assert stamp["factor"] == 9 and stamp["finest_resolution_m"] == 1.0
    # A mid-only pin keeps the auto near tier's factor 3 under its own 6.
    _records, mid_stamp, _cells = LEVEL._run_band(
        monkeypatch, tmp_path, COAST._install_laddered_provider,
        **{MID: "5"})
    assert mid_stamp["factor"] == 6


@LEVEL.needs_gdal
def test_the_build_log_warns_with_the_fine_cell_count(monkeypatch, tmp_path):
    tiers = _tiers(monkeypatch, tmp_path)
    lines = []
    monkeypatch.setattr(ELEVATION_LEVEL.UI, "vprint",
                        lambda _level, *words: lines.append(
                            " ".join(str(word) for word in words)))
    LEVEL._run_band(monkeypatch, tmp_path, COAST._install_laddered_provider,
                    **{NEAR: "1"})
    near_cells = sum(1 for tier in tiers.values() if tier == "near")
    warnings = [line for line in lines if "finer than 5 m" in line]
    assert len(warnings) == 1
    assert ("%d coastline band cell(s)" % near_cells) in warnings[0]
    assert DETAIL.FINE_DETAIL_WARNING in warnings[0]
    lines.clear()
    LEVEL._run_band(monkeypatch, tmp_path, COAST._install_laddered_provider,
                    **{NEAR: "5"})
    assert not [line for line in lines if "finer than 5 m" in line]

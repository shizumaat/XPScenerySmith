"""#2335: a requested level takes the covering provider whose native
resolution is closest to it without being coarser, before priority.

Synthetic definitions only: a 0.5 m provider ranked above a 1 m one (the
FRANCE50CM / FRANCE1M shape), and a 30 m one below both."""

import O4_Elevation_Ladder as LADDER
import O4_Elevation_Level as LEVEL
import pytest

FINE = {"code": "FINE50CM", "native_resolution_m": "0.5"}
ONE = {"code": "ONE1M", "native_resolution_m": "1"}
COARSE = {"code": "COARSE30", "native_resolution_m": "30"}


@pytest.fixture
def ladder(monkeypatch):
    """Ladder order FINE, ONE, COARSE; each provider has one rung."""
    def providers(definitions):
        monkeypatch.setattr(LEVEL, "_band_cell_providers",
                            lambda box, class_m, config: list(definitions))

    def rungs(definition):
        yield LEVEL.SurroundRung(
            "native", definition,
            float(definition["native_resolution_m"]), "native")

    monkeypatch.setattr(LEVEL, "_surround_rungs", rungs)
    providers([FINE, ONE, COARSE])
    return providers


def _codes(level_m, class_m=10.0):
    rung = LEVEL.ApproachRung(float("inf"), class_m, "near")
    return [(source["code"], source["resolution_m"])
            for source in LEVEL._band_cell_sources(
                43.0, -2.0, 0, 0, rung, level_m, "auto")]


def test_a_1m_request_takes_the_1m_provider_over_the_05m_one(ladder):
    assert _codes(1.0)[:2] == [("ONE1M", 1.0), ("FINE50CM", 1.0)]


def test_only_a_05m_provider_still_serves_a_1m_request(ladder):
    ladder([FINE, COARSE])
    assert _codes(1.0)[0] == ("FINE50CM", 1.0)


def test_a_level_finer_than_every_source_takes_the_finest(ladder):
    assert _codes(0.25)[0] == ("FINE50CM", 0.5)


def test_an_auto_tier_takes_the_source_closest_to_its_class(ladder):
    # The 10 m class: both lidar sources deliver it; the 1 m one is
    # closest; the 30 m one is coarser than the class (no rung for it).
    assert _codes(None)[0] == ("ONE1M", 10.0)


def test_auto_leaves_the_ladder_order_alone():
    entries = [FINE, ONE, COARSE]
    assert LADDER.prefer_requested_level(
        entries, None, lambda d: float(d["native_resolution_m"]),
        lambda d: False, lambda d: False) == entries


def test_coarser_sources_follow_finest_first_and_unknown_last():
    entries = [COARSE, {"code": "UNKNOWN"}, ONE, FINE]
    ordered = LADDER.prefer_requested_level(
        entries, 0.25,
        lambda d: (float(d["native_resolution_m"])
                   if "native_resolution_m" in d else None),
        lambda d: False, lambda d: False)
    assert [d["code"] for d in ordered] == [
        "FINE50CM", "ONE1M", "COARSE30", "UNKNOWN"]


def test_held_data_goes_before_a_download_and_the_closest_is_downloaded(monkeypatch):
    """RULINGS 2026-11-30e, a 30 m ring cell."""
    import O4_Airport_Elevation_Insets as INSETS
    monkeypatch.setattr(INSETS, "elevation_providers_dict", {
        "SURVEY": {"country": "USA"}, "GLOBE": {"country": "GLOBAL"},
        "STEREO": {"country": "GRL", INSETS.STEREO_SURFACE_MODEL: True}})
    entries = [("GLOBE", 30.0), ("STEREO", 2.0), ("SURVEY", 10.0), ("COARSE", 90.0)]

    def order(*held):
        return [code for code, _native in LADDER.prefer_requested_level(
            entries, 30.92, lambda e: e[1], lambda e: LEVEL._stands_in(e[0]),
            lambda e: e[0] in held)]
    assert order() == ["GLOBE", "SURVEY", "STEREO", "COARSE"]
    assert order("SURVEY")[0] == "SURVEY"
    assert order("GLOBE", "SURVEY")[0] == "SURVEY"       # the survey is kept
    assert order("GLOBE")[0] == "GLOBE"
    assert order("COARSE")[0] == "GLOBE"                 # too coarse for the level

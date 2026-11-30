"""The Qt layout of a tile failure / warning (issue #562, #564): the engine's
three sentences reach the console, the run report and the run's one box;
the technical detail stays behind the disclosure.  Pure — no Qt import."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import O4_Qt_Tile_Failures as QTFAIL  # noqa: E402
import O4_Tile_Failures as FAIL  # noqa: E402
from o4_engine import session as SESSION  # noqa: E402


def _failed():
    return SESSION.build_done(45, -123, False, [FAIL.record(
        "elevation_download_failed",
        "ElevationDownloadRefused: REFUSING to build this tile")])


def _warned():
    return SESSION.build_done(47, -123, True, [
        FAIL.record("pack_dump_stale", "(build) [v2] stale", airport=a)
        for a in ("AAAA", "BBBB")])


def test_the_module_imports_no_qt():
    source = open(QTFAIL.__file__, encoding="utf-8").read()
    assert "\nfrom PySide6" not in source and "\nimport PySide6" not in source
    assert source.index("# --- Qt ---") < source.index("from PySide6")


def test_console_block_is_what_why_remedy_then_detail():
    lines = QTFAIL.console_lines(_failed())
    assert lines[0] == ("*** Tile +45-123 was not built: its elevation data "
                        "could not be downloaded.")
    assert "internet connection" in lines[2]
    assert lines[3].startswith("      detail: ElevationDownloadRefused")
    assert QTFAIL.console_lines(_warned())[0].startswith(
        "Warning: Tile +47-123 was built, but scenery for airports AAAA "
        "and BBBB")
    assert QTFAIL.console_lines(SESSION.build_done(1, 2, True, [])) == []


def test_report_phrase():
    assert QTFAIL.report_phrase(_failed()) == (
        "its elevation data could not be downloaded.")
    assert QTFAIL.report_phrase(_warned()) == "with warnings"
    assert QTFAIL.report_phrase(SESSION.build_done(1, 2, True, [])) == ""


def test_one_box_per_run_with_the_detail_behind_the_disclosure():
    assert QTFAIL.box_texts([SESSION.build_done(1, 2, True, [])]) is None
    (title, body, detail) = QTFAIL.box_texts([_failed(), _warned()])
    assert title == "1 tile was not built, 1 built with warnings"
    assert "REFUSING" not in body and "[v2]" not in body
    assert "REFUSING" in detail and "AAAA: (build) [v2] stale" in detail
    assert body.count("\n\n") == 1


def test_run_report_says_built_with_warnings():
    import pytest
    pytest.importorskip("PySide6")
    import O4_Qt_GUI as GUI
    (summary, _lines) = GUI._compose_run_report(
        [(47, -123)], {(47, -123): (True, "with warnings", 60.0)},
        {(47, -123): ("done", "", 100)}, 61.0, stopped=False)
    assert summary == "Tile +47-123 finished in 1 m 00 s with warnings."


def test_the_report_button_gets_the_engines_redacted_report(tmp_path,
                                                            monkeypatch):
    """#565: the in-process form of the ``failure_report`` command, fed the
    BuildDone's own entries unchanged; "Save report file" writes it."""
    import O4_File_Names as FNAMES
    monkeypatch.setattr(FNAMES, "data_path", lambda rel: str(tmp_path / rel))
    result = QTFAIL.tile_report(_failed(), app_version="9.9")
    assert "+45-123" in result["title"]
    assert "elevation_download_failed" in result["report"]
    assert result["issue_url"].startswith("https://github.com/")
    assert result["saved_path"] == ""
    target = tmp_path / "out" / result["file_name"]
    target.parent.mkdir()
    saved = QTFAIL.tile_report(_failed(), save_path=str(target))
    assert saved["saved_path"] == str(target) and target.is_file()


def test_the_button_copy_matches_the_mac_app():
    swift = os.path.join(os.path.dirname(__file__), "..", "..", "Sources",
                         "SceneryKit", "TileFailure.swift")
    if not os.path.exists(swift):
        import pytest
        pytest.skip("Swift sources not present in this tree")
    with open(swift, encoding="utf-8") as handle:
        source = handle.read()
    for text in (QTFAIL.REPORT_BUTTON, QTFAIL.SAVE_REPORT_BUTTON,
                 QTFAIL.REPORT_PREVIEW_TITLE, QTFAIL.OPEN_ISSUE_BUTTON,
                 QTFAIL.BUILT_WITH_WARNINGS, QTFAIL.REOPEN_TOOLTIP):
        assert '"%s"' % text in source, text


def _noted():
    return SESSION.build_done(47, -123, True, [], notes=[FAIL.record(
        "elevation_substituted", "d", cell="+47-124", source="Source A",
        fallback="Source B")])


def _matched():
    import dataclasses

    from o4_engine import tile_rebuild_pending as TRP
    return dataclasses.replace(SESSION.build_done(47, -123, True, []), notes=[
        TRP.note({"tile": "+47-123", "pack": "Pack", "change": "hidden"})])


def test_notes_sit_under_the_warnings_and_count_as_built_with_warnings():
    """Owner RULINGS 2026-10-12e: stand-in elevation is shown in the same
    box, under the warnings; a tile with only a note is "with warnings"."""
    noted = _noted()
    lines = QTFAIL.console_lines(noted)
    assert lines[0] == ("Note: Tile +47-123 was built with stand-in "
                        "elevation for cell +47-124.")
    assert QTFAIL.report_phrase(noted) == "with warnings"
    (title, body, _detail) = QTFAIL.box_texts([_warned(), noted])
    assert title == "2 built with warnings"
    assert body.index("was built, but") < body.index("stand-in elevation")


def test_a_rebuilt_to_match_note_is_no_warning():
    """Owner 2026-11-30T20:40Z: the note's own key says so, not its
    severity; both apps read it."""
    matched = _matched()
    assert QTFAIL.console_lines(matched)[0].startswith("Note: ")
    assert QTFAIL.report_phrase(matched) == ""
    assert QTFAIL.box_texts([matched])[0] == "Every tile was built"
    assert QTFAIL.box_texts([_noted(), matched])[0] == "1 built with warnings"
    swift = os.path.join(os.path.dirname(__file__), "..", "..", "Sources",
                         "SceneryKit", "TileFailure.swift")
    if os.path.exists(swift):
        with open(swift, encoding="utf-8") as handle:
            assert 'entry["problem"] as? Bool ?? true' in handle.read()


def test_the_box_of_a_rebuilt_to_match_note_offers_no_report():
    import pytest
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox
    _app = QApplication.instance() or QApplication([])
    for (events, icon, reports) in (([_matched()], QMessageBox.Information, False),
                                    ([_noted()], QMessageBox.Warning, True)):
        box = QTFAIL.issues_box(events)
        texts = [b.text() for b in box.buttons()]
        assert box.icon() == icon
        assert (QTFAIL.REPORT_BUTTON in texts) == reports
        assert (QTFAIL.SAVE_REPORT_BUTTON in texts) == reports
        box.deleteLater()


def test_a_tile_behind_an_unmounted_drive_offers_the_link_removal():
    """#668: the box offers "Remove the link…" for the tile whose Custom
    Scenery folder is a dangling link — and for nothing else."""
    link = "/XP/Custom Scenery/zOrtho4XP_-12-078"
    behind = SESSION.build_done(-12, -78, False, [FAIL.record(
        "output_link_unmounted", "x", link=link,
        target="/Volumes/Drive/zOrtho4XP_-12-078", volume="Drive")])
    assert behind.failures[0]["link"] == link
    found = QTFAIL.removable_links([_failed(), _warned(), behind])
    assert [(e.lat, l) for (e, l) in found] == [(-12, link)]
    assert QTFAIL.REMOVE_LINK_BUTTON.startswith(
        "Remove the link and build on this ")
    if sys.platform == "darwin":
        swift = os.path.join(os.path.dirname(__file__), "..", "..",
                             "Sources", "SceneryKit", "TileFailure.swift")
        if os.path.exists(swift):
            with open(swift, encoding="utf-8") as handle:
                assert '"%s"' % QTFAIL.REMOVE_LINK_BUTTON in handle.read()

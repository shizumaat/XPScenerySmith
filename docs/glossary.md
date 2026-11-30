# Glossary — the words the apps show

One shared table of user-facing words, used by the Mac app, the Qt app and
these docs (issue #831). The engine's internal names, the wire protocol and
the law vocabulary stay as they are; only what a user reads changes.

The machine-readable tables are `Ortho4XP/src/O4_Glossary.py` (Qt app) and
`Sources/SceneryKit/Glossary.swift` (Mac app).
`Ortho4XP/tests/test_glossary_parity.py` fails when the two differ, when a
wording below is missing from them, or when a retired word comes back as a
primary label in either app.

## The owner's table (issue #831, verbatim)

| Shown today (example location) | Plain wording |
|---|---|
| "Build ZL", ZL16 (`BuildPane.swift:343`) | ~~"Detail: Standard (~2 m per pixel)", ZL as secondary text~~ — superseded by the owner's ruling of 2026-10-18 (below): "Detail: ZL16 · ~2 m per pixel" |
| DSF, "Imagery & DSF" (`BuildPane.swift:352`) | "Scenery file" / "Imagery and scenery file" |
| "Triangulate 3D mesh" (`OrthoBuildRunner.swift:43`) | "Shape the ground" |
| "Draw water masks" (`:44`) | "Blend coastlines and water" |
| "Assemble vector data" (`:42`) | "Map data, elevation and airports" |
| "Auto-patch airports (runway slopes)" (`SettingsLayout.swift:96`) | "Grade airports to official standards (FAA / ICAO / EASA)" |
| "Modify custom airports (reseat objects)" (`SettingsLayout.swift:100`) | "Fit custom airport buildings to the new ground" |
| Patch, "Save Patch", "Revert to auto…" (`PatchSaveBar.swift`) | "Airport ground shape", "Save", "Undo" |
| CIFP / AIRAC (`MapMainView.swift:379`, `SettingsLayout.swift:49`) | "X-Plane's runway data" |
| Overlays / "Extract overlays" (`BuildPane.swift:354`) | "Roads, forests and buildings from X-Plane" |
| Lidar insets / DEM | "High-resolution airport elevation" / "Elevation source" |
| Bathymetry | "Underwater depth near the shore" |
| Overpass server | "Map data server" |
| Curvature tolerance, min_angle, limit_tris, mask_zl, texture mode | Expert-only labels (see the Settings issue) |
| Census, law families, airside, terrace | Not shown in the UI. If a summary is shown: "Airport surface check: N spots outside the rules" |

## Derived wording (not in the owner's table)

| Where | Plain wording |
|---|---|
| A progress row while airports are graded | "Grading airports" |
| The Build-pane toggle that runs the first three steps | "Map data, ground shape and water" |
| Settings ▸ Imagery's build zoom (moved from General by #1985, where "Detail" now names the airport Detail choice) | "Imagery detail" |
| A tile kept at full resolution: the tile pane's switch, the tiles table's action and badge, the map's star (was "pin", RULINGS 2026-11-10c (1)) | "Favorite" |
| The map toolbar's segmented control and the side pane it shows (RULINGS 2026-11-11k; 10j's third mode, Library, is retired): today's view; flights and the scenery made for them | "Build", "Fly" |
| Fly mode's map (spec flight-manager-and-world §14, #2001): the checkbox that shows each square's installed imagery; the legend's word for a tile the app has not built, which X-Plane draws itself (never "placeholder") | "Live flight preview", "X-Plane's own scenery" |
| The Build pane's line under "Roads, forests and buildings from X-Plane", which every full tile now gets automatically (#2021, RULINGS 2026-11-12e) | "Added to every full tile, except where installed scenery such as simHeaven X-World already brings them" |
| Settings ▸ Storage's one disk budget (RULINGS 2026-11-10d) | "How much disk space may XPTerrainBuilder use (GB)?" |
| Settings ▸ Storage's row (Library ▸ Storage from RULINGS 2026-11-10j to 11k) of the tiles X-Plane loads from Custom Scenery | "Installed ortho tiles" |
| Settings ▸ Imagery's switch for imagery on demand in one of simHeaven's X-World regions (RULINGS 2026-11-10e (3)) | "On demand in {region}?" |
| Detail levels (ZL12–ZL21) | The ZL number, with its pixel size at the equator as secondary text: "ZL16 · ~2 m per pixel" (~40 m at ZL12 … ~0.07 m at ZL21) |

## Owner ruling 2026-10-18: detail levels keep their ZL numbers

"Accept all recommendations, except keep using ZL numbers rather than
trying to name them." (Noah, 2026-10-18.) Detail levels are shown as
"ZL16", never as an invented name (the draft's "Very coarse … Standard …
Maximum" scale is withdrawn); the pixel size may follow as secondary text.

## Rules

- A **primary label** (a title, button, toggle, menu item or row name) uses
  the plain wording. The old word may stay in secondary text: help,
  tooltips, file names, and the pixel size after a ZL number.
- **Settings rows** (issue #823) are worded in ONE table,
  `Ortho4XP/src/O4_Settings_Model.py` `_LAYOUT`, mirrored row for row by
  `Sources/XPTerrainBuilder/SettingsLayout.swift`
  (`Ortho4XP/tests/test_settings_layout_parity.py` keeps them equal). A row
  outside Expert is a plain question (or a term from this glossary) with a
  one-line hint and the recommended value (the shipped default). Its label
  never names a config key or a technical word (`O4_Glossary.RETIRED_WORDS`:
  ZL, DEM, DSF, mesh, mask, lidar, bathymetry …).
- **Expert settings** — the mesh, mask and texture-format tuning and the
  other technical knobs — sit in each category's Expert section, collapsed
  by default. They keep their technical labels and show the config key
  (`curvature_tol`, `mask_zl` …) as secondary text, so forum advice still
  maps to them. Search matches the plain label, the hint and the key.
- Config KEYS and stored values never change with the wording.
- **Step names** reach the apps from the engine's `StepProgress` events. The
  wire values (`step_key`, `label`) never change; each app maps them to the
  plain step name where it shows them.

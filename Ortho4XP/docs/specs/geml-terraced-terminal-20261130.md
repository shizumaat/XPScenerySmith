# GEML: the terraced terminal (#2349) — what does not hold, and what needs a rule

Lane lgemlu, 2026-11-30, base 8703d6524 (+ the deck-warp fix of this branch). Law: RULINGS 2026-10-22o/q, 11-18h, 11-19o, 11-25m/n. All
numbers: build geml603 (drawn mesh, written pack copy) and replays of its object plan on that mesh; tunnel mouths and the runway-33 walls
(`GEML_Misc2`) left out (lane lgemlm2).

## 1. What the author drew

32 object files on ONE anchor (35.277442, -2.957791), one frame, cut by material: every file holds pieces of every building. The frame models
two terraces on flat ground: the forecourt, terminal floor, curbs and car park at y = 0, the apron at y = -3, and the wall and stairs between
(`GEML_BT1..4`; foundations to y -7). Our ground (SPAIN5M): forecourt 53.9-54.0, apron 51.0 — 3.0 m apart, as authored. At zero 53.95 the
whole forecourt level fits the real ground (1,470 stations, p25-p75 53.85-54.78). The SOLVED apron at the terminal is 48.8-49.9: 1.2-2.2 m
under the real apron (runway and taxiway grades), so the terrace is 4.1-5.2 m high in our world, 3.0 m in the author's.

## 2. Census (drawn 603 / with the deck-warp fix), underside stations over 0.5 m

| class | stations | float st (max) | poke st (max) |
|---|---|---|---|
| terminal | 615 | 233 (6.62) / 78 (5.04) | 122 (2.67) / 314 (4.28) |
| walls, stairs, plinth | 544 | 202 (4.84) / 51 (4.84) | 134 (8.35) / 376 (8.35) |
| car park | 445 | 19 (1.27) / 5 (1.27) | 148 (6.73) / 215 (6.73) |
| fences, posts, lamps | 179 | 1 (1.15) / 0 | 93 (3.81) / 98 (3.81) |
| stairs/misc | 48 | 2 (0.80) / 2 | 24 (2.71) / 24 |
| fire station | 38 | 0 | 13 (2.77) |
| other buildings, clutter | 48 | 0 | 2 (3.92) |
| total | 1,917 | 457 / 136 | 536 / 1,042 |

Seats in the block: 76 of 192 bodies (165 underside units) at 52.14 (`fu:1:8`, 22q airside floor), the rest at their own ground 48.1-60.1 (19 at 54.37, 11 at 54.40, 10 at
54.03). Every one of the 316 underside units is S3 `exception: no pad`.

## 3. Mechanisms

- **M1 (fixed here).** The 22o group of the terminal was read as a LONG DECK by `deck_profile` (its roofs, glass and upper walls are
  "elevated") and bent like a guideway, 0 m at the SE to +3.2 m at the NW end, 921 wall feet stretched. Intervention: a 22o group whose own
  standing buildings cover more plan than its elevated pieces (4,014 m2 against 3,051; HECA's guideway 2,908 against 27,902) is a building →
  every body straight at 52.14. Owner's "floating" at the NW half. Alone it trades the float for a 1.85 m burial: land it with M3/M4.
- **M2. No pad, so no datum.** The map is derived (316 units) but none has a D: the pad gates read one file's cluster at a time
  (`min_tall_base_fill` 4e-5, `building_evidence`) and no file holds a whole building. So 25m (4)'s one seat, the kerb row (C12: verdict `held`,
  rise 3.1, 249 band vertices, `block: null`) and the pad's own ground never run.
- **M3. The perimeter and the seat use two zeros.** A no-pad unit's perimeter is graded at the median of `g - h` of OUR DEM (53.0-54.9 per
  unit), while the object stage seats its group at 52.14 after the mesh: our ground is held 1.85 m over the floor. One record does not feed both
  (25m (5)).
- **M4. The patch half of 25m (2) does not exist** (underside spec §10 MISS): 813 of 2,387 stations lie on patch faces, above all the OSM and
  pack roads through the forecourt and under the terminal (53.9-54.5). Prototype (the follower pass with G' at 52.14, ramp rows withdrawn):
  497 followers, hard set settled, 0 airside movers; group stations poking in the patch 351 → 234, but the 54.4 groups beside float 10 → 185, and
  158 followers miss their target (nearest-station target reads the wall's y -3 foot beside a y 0 road).
- **M5. One frame, many zeros.** 116 of 192 bodies of the same frame take other zeros than the terminal beside them (car-park canopies 54.4-57.4, curbs
  54.0-55.6): no §16g contact joins them, so their authored relation to the terminal's curb is lost (up to 2.2-5 m).
- **M6. Buried foundations read as feet.** Apron light masts (foot at y -7.0, author's ground -3.0), lamp and fence posts (foot -1.6, ground 0):
  seated on the foundation they rise by their buried depth (`fu:1:12` 56.60, `fu:1:34` 56.89, posts 55.6-58.8) and carry the apron stairs
  with them: float 5.04 m at 35.277924, -2.957241.

## 4. What one zero for the frame gives (all stations, only airside held, tile posting)

| zero of the frame | poke st | float st | at the airside edge |
|---|---|---|---|
| A 52.14 (apron) | 790 (7.6) | 120 (2.2) | 20 float, 38 poke of 144 |
| B 53.95 (real terrace) | 252 (6.6) | 279 (4.0) | 127 float, 6 poke: wall foot 1.2-2.2 m over the apron |

Neither reaches the bar with the ~10 m tile raster: the terrace needs patch faces (pads with declared walls), not raster postings.

## 5. Proposed rules (none built; each needs the owner or a census)

- R1 (M2, M5). An ORIGIN SET authored as one terraced scene — several files on one anchor, one lift, whose feet hold two or more populated
  planes a storey apart (`unit_storey` verdict `held`) — is ONE object group: one underside map, one zero, its pad the union of its
  ground-contact plans per plane, the step between planes a declared wall (`terrace_joints`). Pieces that fit at no zero within a storey of
  our ground stay with their own seat (25f).
- R2 (M2, 25n Q2). Such a group with airside contacts and no pad block takes D from them: `floor_plane` of `solved airside - h` (22q's own
  reading), between stage 1 and stage 2 (`stage2_rewrite`); C12's kerb row then reads that constant instead of `datum_vertices`.
- R3 (M3). `unit_perimeter._zero` reads the zero the seat will write (R2's), never the DEM median, for every unit of a group seated at one zero.
- R4 (M4). Groundside vertices inside the plan or the kerb band take the PLANE they stand on (not the nearest station) plus D as their
  ground-follow value, in stage 2; a road under the building follows the floor less `UNDER_M`.
- R5 (M6). A foot lower than the author's ground of its frame there (the plane its touching or nearest frame pieces stand on) by more than a
  storey tolerance is a FOUNDATION: it seats nothing.
- Movers to census before any of these lands: held units with no block today — CYYZ unit:186/191, ELLX 132/179, KATL 304 (certified), LOWS 4 —
  and every no-pad group whose seat and DEM zero differ by 0.5 m.

## 6. Owner questions

- Q1. GEML's apron is drawn 1.2-2.2 m lower than the real one, because the runway and taxiway grades ask for it. The author's terminal floor
  stands 3 m over his apron. Do we (A) keep the terminal on the apron and cut the whole forecourt, front road and car park down about 1.9 m to
  meet its floor (today's law, 10-22q), or (B) leave the terminal and forecourt at their real height and bank the ground from the apron up to
  the foot of the author's wall, which then stands 1.2-2.2 m over the apron? Recommended: A, with the cut feathered into the hill.
- Q2. Do the car park, curbs, lamps and fences the author placed in the same scene move with the terminal (one group, R1), or does each stay
  on its own ground? Recommended: move with it, within a storey.
- Q3. May a foot buried under the author's own ground (a mast's foundation) be ignored when an object is seated (R5)? Recommended: yes.

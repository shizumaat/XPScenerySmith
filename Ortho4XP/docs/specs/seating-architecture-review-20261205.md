# Custom-object seating: architecture review and recommendations

Read-only review, 2026-12-05 UTC (Fable scout, owner request 05:27Z/05:34Z/05:38Z). Nothing was built or replayed; every number comes from existing frames, plans, logs, code and ruling text. Code read at `origin/claude/project-thread-uw60z9` d8222ae0d (tree `m607`), plus the unmerged `claude/la2` 801a04663 and `claude/lb2s2c` 0ede515e3. `S/` means `Ortho4XP/src/auto_patch_v2/`. Unverified items are listed in section 9.

## 0. The short version

- **The direction you ruled on 12-04 is right, and it is not yet what the code does.** "Airside first, then seat each group once as a rigid unit, then shape the ground to its underside" is the correct architecture. Today the height of a building is still decided in two halves that do not share one answer: a part before the ground mesh is built, and the rest after it, on a mesh that was already shaped without knowing where the building would sit.
- **The one-seat work so far has added a new mechanism on top of the old ones; it has not replaced them.** The two unmerged branches add about 1,550 net lines. The object stage still runs the full per-piece chain and then overrides it for grouped bodies.
- **The new pre-mesh seat currently reaches few groups.** In the latest replays it fixes the seat of 0 to 15 % of groups per airport, and of almost no terminal that fronts an apron. LDSP, one of the airports that started this work, has 0 of 123.
- **The hardest open problem is reading "where did the author expect ground" from a 3D model.** Six of the nine patch-half rounds since 12-04 missed or stopped there. Geometry alone cannot tell a raised terrace from an overhanging upper floor. Recommendation: a level which moves the ground by a storey or more needs a second, independent witness (real terrain, pavement, or the airside), otherwise the ground stays and the site is listed.
- **There is no airport-wide measurement of what you actually judge.** The pieces exist in five tools; none is the gate. The first thing to land should be one observer scorecard per airport, built from those tools.
- **Before S2d lands, change three things** (section 7.2): hold upper levels behind a witness, run its census on all 23 airports instead of six, and make "feet on their pad" a bar instead of a report.
- **A larger rewrite is justified and can be staged.** The target in section 2 removes roughly twenty seat mechanisms and nine level writers. About 3 rounds fit Beta 9, about 8 to 10 are Beta 10, and about 5 are 1.0.

## 1. The observer test, made measurable

The test is the owner's list (RULINGS 12-05g). Each line needs a number, a bar and an instrument. Bars are the standing visibility bars (RULINGS 2026-09-12y): 0.05 m on rolled-on pavement, 0.5 m elsewhere.

| # | What the observer sees | Measurement, per object group, on the mesh and pack X-Plane loads | Bar | Closest existing instrument |
|---|---|---|---|---|
| O1 | One rigid building, no sheared wing, floor or bridge | Spread of the written zero across the group's bodies; end gap of each connector against the two buildings it joins | 0.01 m inside a group; 0.05 m at a connector end | `tools/seat_feet_census.py --rigidity` |
| O2 | Apron flush at airside doors, jet bridges, stands | At each airside-facing perimeter station: object bottom minus drawn apron | 0.05 m | `tools/drawn_site.py` (per site only) |
| O3 | Each lower floor has flat ground at its doors and driveways | Share of a group's ground-contact cells within the bar of the drawn ground; road or lot height at its junction with the pad | 0.05 m at pavement, 0.5 m elsewhere | `group_seat` report `feet`; `seat_feet_census --mesh` |
| O4 | Steps only at the building's wall or an authored retaining wall | Ground steps over 0.5 m within 60 m of the outline that lie on no wall line and no declared wall | 0 | `tools/harness/census.py` terrace families (not per group) |
| O5 | Ground under columns and raised decks where the posts end | Post-bottom minus drawn ground | float/bury up to 0.5 m | `drawn_site.py` lowest-surface read |
| O6 | Not floating | Largest gap under any wall, door-line or foot | 0.5 m (0.05 m on pavement) | `seat_feet_census --mesh` histogram |
| O7 | Not buried, no ground through a slab or garage floor | Drawn ground above a floor underside inside the footprint (pits/basements excepted by class) | 0.5 m | none airport-wide |
| O8 | Apron not tilted or bumped near the building; ramps drivable | Law-true airside rows within 30 m of pads; road and ramp grades | no new row; road caps | `census.py`, `tools/seat_bars.py` |
| O9 | Roofs are just roofs; no ground stopping at odd heights | Pad levels with no floor contact under them; ground raised over 0.5 m under an overhang | 0 | `tools/underside_census.py water_lines` (candidates only) |

**Testable definition:** a build is plausible when, for every group inside the taxi-plus-approach view (09-12y), O1 to O9 pass. The airport's score is the count of failing groups per line, each with a landmark and coordinates. An approved airport stays approved when no line gets worse (turns 12-01e's third bar into a number).

## 2. Target architecture

**Decide once, before the ground is built; shape the ground to that decision; write the objects; then check what the sim will draw.** Nothing decides a height after the mesh exists.

1. **One group record, built once when the pack is read.** Members, class (building, long connector, fence/wall line, vegetation, pit/portal, terrain shell, bridge, small isolated object), member relations (rigid, rides, connects two groups, bends with terrain, sits inside). One contact map (what the underside touches, at what authored height). Perimeter stretch by stretch (authored bottom height; faces apron, road/lot, or bare ground). Strength of each authored relationship: exact (pieces of one file; MSL rows) or assumed (separately placed on-ground rows). Saved in the plan, read by both halves; neither re-derives groups or contacts.
2. **Level candidates with evidence.** The contact map proposes levels as planes (flat, or sloped up to the pavement limit, 11-19o) with footprint and area. Within one storey of the seat: accepted on the model alone. A storey or more away: needs one independent witness (real terrain on that side, groundside pavement meeting that side, the solved airside, or a connector to a group already seated there). Without a witness the ground stays at the seat level and the site is listed.
3. **One seat per group, as one unknown in the ground solve.** After the airside solve: a group with an airside contact gets its zero from the solved airside at that contact (same contact map); any other group's pads are one rigid set with one free height in the groundside solve, pulled first by pavement that must reach it within grade, then by median ground (12-04b (2)). Groups joined by a long connector are coupled through the connector's slope cap. Every non-excepted group gets its zero before the mesh.
4. **Ground shaped to the pads everywhere.** Inside the patch the pads are hard levels in the groundside solve; outside it the same pad list drives the raster grading. Steps between a group's own levels sit on its wall lines (12-04f). Away from the group the mesh blends to natural ground (12-04b (4)).
5. **A writer that decides nothing.** Every row is written at its group's zero plus its authored offset. Connectors warped between their two seats, lines bend to the ground, vegetation stands on its ground. No file is cut inside a rigid group.
6. **A verifier on what X-Plane loads.** The section 1 scorecard runs on the drawn mesh and written pack; it is the lane and integration gate, and a short version goes into the app's build report.

**What disappears:** the per-piece seat chain for grouped bodies and roughly twenty seat modules; the object stage's own zero derivation; pad ownership by "which group has most cells"; the second partition (classify clusters) that pads are cut from today; the remaining old level writers; the "admitted units only" pre-mesh path; two of the three separate readings of the airside door height.

**Why this shape:** today's failures are almost all order or duplication failures (sections 3 and 4): the ground is shaped before the seat is known, or two readers answer one question differently. The target has one reader per question and one direction of flow.

## 3. Item by item: where today fails, and the optimal design

| Observer item | Where the current system fails (mechanism, code) | Evidence | Optimal design |
|---|---|---|---|
| **Rigid building; no shearing** (O1) | About twenty passes can move a body after its group zero is chosen: `S/airport/placement_plan.py build_splits` (m607 :230-1603), incl. `touch_seat.py:175 _seat`, `split_bar.py:211 keep_whole`, `placement_seat_tilt.py:615 seat_tilt`. On `la2` the chain still runs (`_seat_chain` :1324) with the group zero applied last (:1344-1346) and five post-passes after it (:1632-1670), skipping grouped bodies. Across a tile edge, rows are baked against the airport DEM and drawn on the neighbour's mesh (`airport/tile_route.py:146 airport_ground`). | Shares > 0.5 m apart: KATL 12 (366 bodies), KMCI 37 (864), HECA 52 (730), LGAV 43 (149); KATL g124446 spans 286.12-301.34 m. #2381 HECA terminals "exploded"; #2383 KATL garage/road decks (33.641008, -84.418220); #2129 EDDH terminal -11.7..+3.0 m; #2079 RJTT T3 floor 22 m low. | Grouped bodies bypass the chain: one writer path, zero plus authored offset. Tile-edge groups take the one published zero in both tiles. O1 is the bar. |
| **Apron flush at doors, jet bridges, stands; apron not bumped** (O2, O8) | Three readers of one height: the pavement solve's held datum (`S/constraints/no_step.py:456 hold_interval`, `platform.py:871 hold_sets`); the object stage's "foundation floor" of stand-side feet on the mesh (`airport/airside_group_seat.py`, `geom/foot_planes.py:28 floor_plane`); the underside's airside-contact floor (`airport/underside_seat.py`). The new seat does not publish held-only groups because its value differed from the object stage's by 0.15-0.73 m (`lb2s2c constraints/group_seat.py` docstring). Voting feet are only parts with base within 0.5 m of the object's zero (`airport/contact.py:838-846 _grounded`; `law/structures.toml:956`). | Published seats by source, S2b replays: held 0-1 and airside 0-1 at all six airports. LDSP apron-side wall bottoms at authored +2.97 m, root from a handful of cells; #2386 "seated ~3 m high". #2383 item 2: pad for an unmodelled extension dents the KATL apron (33.644070, -84.424928). #2380 CYYZ T1 jetway connectors sunk (43.679368, -79.616147). | One door-line read from the group's contact map: the modal authored bottom of the airside-facing perimeter. Zero = held datum minus that height, computed once before the mesh. Pavement solve unchanged. Disagreement beyond pavement flex is the 12-04e warning. |
| **Each lower floor on its own flat ground; no ground through slabs; roads meet the pad** (O3, O7) | Pad outlines come from classify clusters, not groups (`S/classify/evidence.py:590 cluster_pad_pieces`; `airport/placement_family.py:536 plan_clusters`), then assigned to groups by majority. Levels came from nine writers; the lower ones are replaced on `lb2s2c`, the upper ones kept (`low_level.py:562 plan_up`, `:930 _upper_split`, `upper_level.py:119 past_the_wall`). Most groups own no pad region at all. | Share of a group's contact cells within 0.05 m of their pad level (S2b replays): KATL 16 %, KMCI 38 %, PHLI 42 %, CYYZ 45 %, HECA 68 %, LDSP 3 %. #2371 RJTT 29 ha pad at -9 m over the T1-T2 road (35.5480, 139.7860). #1905 SBSP upper landings mint 6-14 m walls. #2313 KMCI garage underpass. | Pads minted from the group's accepted levels on its own footprint (12-05a (1)). Every level's pad hard at zero plus its height. "Contact cells on their pad" is a bar. |
| **Ground under columns and raised decks; not floating** (O5, O6) | A part raised > 0.5 m has no feet and never founds a seat (`contact.py:838-846`); at most 4 foot samples per part (`structures.toml:957`). Upright faces rasterise nothing in the underside map. | PHLI terminal's 130 column parts unread; HECA building127 0 foot cells under its deck. #2187 roofs on posts. Emulated standing parts > 0.5 m off ground at eight airports: 18,527 before grouping, 11,273 after (emulation, not drawn). | The contact map reads every static solid part (S2c water layers). Post bottoms at one height are one level (12-05a (2)). Seat and level reader use this one population. |
| **Not buried** (O7) | Seat datum guessed from the wrong contact: pad median minus wall base (`airport/footprint_unit.py:438 plan_unit_datums`), a pit seat for a terminal piece, the flat-site level, or one zero shared across units on sloping ground. | #2380 CYYZ terminal piece seated as a walled pit at 161.91 m vs 170.02 m floor. #2266 MMUN terminals partly below ground (21.04, -86.87). #2379 KCHS 4,195 of 10,370 standing parts > 0.5 m under ground. #2302 LEMD central pit. | Seat order of 12-04b (2) on the one contact map. A pit is a class, never a building's root (12-05f (1)). Flat-authored pack over real relief: each group seats on its own median ground with its own pad. |
| **Blend to natural ground; no cliffs, spikes, trenches, unauthored terraces** (O4) | Ground is cut and filled before groups are seated (stage 2, then `auto_patch/terrain_cut_stage.py`, called from `O4_Vector_Map.py:2415`), so it cannot be graded to a seat chosen later. Perimeter grade covers only units whose zero is known before the mesh (`airport/unit_perimeter.py:301`; admission `underside_admission.py:52`). | Groups whose seat the patch half fixes: KMCI 17/364, KATL 40/335, HECA 141/970, PHLI 10/202, CYYZ 13/311, LDSP 0/123. #2381 HECA "buildings in fairly large pits" (30.117278, 31.408533). #2349 GEML terminal on a terraced hill. #2283 EKVG road/lot cut with a cliff. | Every group that needs a pad gets one before the mesh, in or out of the patch, from the same list. A step only on a wall line of the group or a declared retaining wall. O4 counts the rest. |
| **Roofs, canopies, eaves are just roofs** (O9) | Upper levels come from classify storeys and wall levels (old upper writers). The first water-line readers made levels of eaves, roofs and upper decks. S2d separates roofs from terraces with two new shares (5 % standing, 50 % inside) measured at one positive site. | S2c S0: eaves/upper decks as levels at 5 of 6 airports. S2d prototype: false raised levels HECA +4.01 m 424 m², KATL +3.65 m 420 m². LDSP census snapshot: roof pieces at +15 m with standing shares 4-6 %; ~4,400 m² at +6.3 m that would become levels under the per-cell 12-05d reading. | An upper level needs the model and one independent witness (section 2, item 2). A false storey-high plateau is far more visible than a slab edge left over low ground, so doubt leaves the ground alone and lists the site (11-13r). |
| **Bridges and walkways meet their building** (O1) | Connector class decided in three places (`airport/footprint_connector.py` cut verdict; `connector_track.py` on `la2` for 12-04g; the bridge family), then warped after the fact (`deck_profile`, `line_bend`). End gap not measured. | #2287 LDSP sky bridge; #2231 KBUF garage and skybridges; #2334 MMMX train; #2381 HECA rail "buried again"; 7 connector flips and 14 rigid pieces await sim review. | One class decision in the group record. Seat solve couples the two groups through the connector's cap. Writer warps it. O1 end gap is the bar. |

## 4. The pipeline as it runs today

Eleven stages; a building's height is touched in stages 3, 5, 6, 8, 9 and 11; the ground under it in 4, 6, 7, 9 and 10. Stage 11 runs after the mesh and still makes the final decision for most groups.

### 4.1 Stage order

1. Load and pack stage (`S/pipeline/build.py:146 pack_stage`): parse objects, contacts, groups (`footprint_view`, 12-02a), clusters (`placement_family.py:536`), underside maps (`unit_underside`).
2. Classify: pad regions from cluster outlines (`classify/evidence.py:590`).
3. Planar map and constraint rows (`pipeline/prefix.py`): pad rows, held frontage, lower and upper levels.
4. Airside solve (stage 1), held-pad datum pinned (`constraints/no_step.py:456`).
5. Between-stages hook (`pipeline/build.py:800 _stage2_rewrite`): door-line blend, road reach seed, generated bridge decks; on `lb2s2c` also `group_seat_rewrite`.
6. Groundside solve (stage 2): pads, roads, lots, ground.
7. Late stage: pad roads and gap pieces against fixed levels.
8. Emit the patch and rebake plan; pre-mesh seats for admitted units only (`airport/underside_seat.py`); perimeter intervals (`unit_perimeter.py`).
9. Tile vector step: raster cut, hold and fill (`auto_patch/terrain_cut_stage.py`).
10. Mesh.
11. Object stage (`auto_patch/object_stage.py:1513 rebake_after_mesh`): samples the mesh (`:64 mesh_placement_sampler`), runs `placement_plan.build_splits`, writes the pack (`placement_write.py`).

### 4.2 Every place that sets a height

Rows marked * are from the one-seat spec's census (§4) and not re-verified line by line.

| Stage | Site | Decides | Rulings | Verdict |
|---|---|---|---|---|
| 4 | `constraints/no_step.py:456`, `platform.py:871/1043` | One flat datum per airside-fronting block | 09-30f, 10-02ag | Keep (the airside weld) |
| 3, 6 | `constraints/pads.py`, `cluster_pad.py`, `platform.py` | Pad plane from apron edge or DEM | 09-10l, 09-09c | Merge: group pads become zero plus level |
| 3, 6 | `shell_datum.py`, `pad_sunk_level.py`, `foot_rows.py`, `pad_relief.py`, `door_pad.py` * | Special pad levels and per-foot terrain rows | 11-13w, #2188, 09-11q/j, 10-19ak | Merge into levels; keep `door_pad` as an airside blend |
| 3 | `planar/low_level.py`, `group_up.py`, `upper_level.py` | Lower and upper level heights | 10-19ai, 10-23b/f | Lower removed on `lb2s2c`; upper to remove on parity |
| 5 | `constraints/group_seat.py` (`lb2s2c`) | Group zero; pins pads at zero plus level | 12-04a/b | Keep; extend to every group |
| 5 | `constraints/deck_floor_follow.py` | Generated deck takes the no-bridge airside | 11-19s | Keep (bridge class) |
| 8 | `airport/underside_seat.py`, `underside_admission.py:52` | Pre-mesh zero for admitted units | 11-25m/n | Remove once every group is published |
| 8, 9 | `airport/unit_perimeter.py:211 _zero`, `terrain_cut_stage.py` | Raster grade around a unit, own zero | 25n | Merge: read the published zero |
| 9 | `terrain_cut_stage.py` cut, hold, fill | Ground under terrain shells and relief skins | 11-13k, 11-15f, 11-26b | Keep (shell class) |
| 11 | `airport/one_zero.py` (`la2`) `reduced`, `median_ground` | Group zero re-derived on the mesh, six fallbacks | 12-04a/b | Remove: read the published zero only |
| 11 | `airport/airside_group_seat.py`, `open_frame_seat.py:196 root_zeros` | Airside floor zero; root zeros | 10-22q, 10-23b | Merge into the one door-line read |
| 11 | `airport/footprint_unit.py:438` | Unit zero from pad median minus wall base | §16g | Remove (the wrong-way arrow) |
| 11 | `touch_seat.py`, `split_bar.py`, `placement_seat_tilt.py`, `tilt_float.py`, `own_ground_coarsen.py`, `weld_own_ground` * | Per-piece moves after the zero | 11-16u/v, 11-19j, 10-01k, 11-18h, #1146 | Remove for grouped bodies |
| 11 | `isolated_seat.py` | Small lone object on its lowest feet | 11-13y (5) | Keep (class) |
| 11 | `deck_profile.py`, `line_bend.py`, `soft_join.py` | Connector warp, fence bend, vegetation | 11-17t, 12-01g, 12-03d | Keep (classes) |
| 11 | Bridge family, pits, portals, shells * | Class seats | 10-22m/n/p, 11-27f, 11-25k/l | Keep, routed by class first |
| 11 | `placement_write.py` row seats (MSL, gantry, centreline, hung, facade, .agp) * | Row-level seats | 10-07b, 11-30b/c/f, #2042, #2090 | Keep airside-derived; re-census the rest |

### 4.3 Where two mechanisms decide the same thing

1. A group's zero: `constraints/group_seat` before the mesh, and `one_zero.reduced` after it (bar "parity within 0.05 m").
2. The airside door height: held datum, stand-side foundation floor, underside's airside floor.
3. What touches the ground: grounded feet (≤4 per part, base within 0.5 m), underside map foot/tread layers, and the new water-line layers.
4. What a group is: footprint view (12-02a), classify clusters (pads), `planar/group.py:358 derive` (bodies), isolated shares.
5. Levels: new reader for lower; classify storeys and wall levels for upper.
6. Ground beside a building: stage-2 pads in the patch; raster perimeter grade outside.
7. Connector or not: `footprint_connector`, `connector_track`, the bridge family.

Scale: `S/airport` holds 378 files, 123,964 lines; 26 modules have "seat" in their name; `law/structures.toml` holds 479 keys (70 `[placement]`, 30 `[rebake]`, 25 `[building_pad]`).

## 5. The rulings

About 1,400 entries; roughly 440 bear on seating. The 12-02 to 12-05 rulings are coherent and should be the law. About a dozen older rulings still read as live but contradict them, and about fifteen record one airport's symptom. Recommendation: one consolidated principle list that briefs cite, with the old entries marked superseded (the file stays append-only).

### 5.1 Still load-bearing

Airside is king (07-30); visibility bars (09-12y); approved is not frozen (12-01e); groups from the bottom-up view (12-02a, 12-03a/b); one seat (12-04a..l); water-line as refined (12-05a..f); underside map (11-25m/n); author's intent within reason (12-01f); split-level frontages (11-25g/h); certainty (11-13r, 11-17g); class laws for bridges, tunnels, shells, fences; no airport-specific code (10-05e/g).

### 5.2 Conflicts and overlaps to settle

| Older text | Newer text | Status |
|---|---|---|
| 11-16v: bottom edges < 1 m apart seat at the lower; > 2 m separate pads; 1-2 m judgement | 12-03e, 12-04b (1): rigid always; a pad per floored level > 0.5 m apart | 16v superseded; not marked |
| 11-19j: a placement is split where seats differ > 0.5 m | 12-04b (1): no member split off | Superseded inside groups |
| 11-18h (1), (4): each building on its own ground; seat tilt | 12-04a (0): no per-piece rule inside a group; 12-03b: tilt stripped | Superseded inside groups |
| 10-22o, 11-13y: "a couple of metres" apart (law 2.0 m) | 12-02a: 0.1 m, or 1 m for walls/roofs/decks; 12-04b: "less than 0.5 m" | Three gap values live; needs one |
| 12-04a (1): balance cut and fill | 12-04b (2): median ground | Replaced explicitly |
| 12-04b (4): no cut or fill depth limit | 11-25f: pack ground far from terrain left floating; 12-01f "within reason" | Open conflict (D2) |
| 12-05d: building larger than its columns has a second level where nothing beneath | S2d step E2 as written (whole piece must have nothing beneath) | Open (D3) |
| 12-04i: object y = 0 is the ground line | 10-23b: airside foundation plane seats the group; LDSP airside walls end at +2.97 m | Open (D4) |
| 09-09c: pads target flat | 11-19o: sloped base, sloped pad; stepped base, stepped ground | 19o not implemented; S2d founds flat floors only |
| 11-13y (2), 11-14a/c: unsupported building within 2 m of ground stands on it, above that as authored | 12-04b (2): else median ground | Overlap; 14c's 2 m rule now a special case |
| 10-23d: airside may move < 1 m | 11-20b, 12-05c: 0.5 m with no grade violation | 12-05c is the general bar |

### 5.3 One airport's symptom rather than a principle (fold into a principle or keep as "site finding")

10-23b's 60 m stand-proximity witness (KMCI vs LFPG); 10-12c KCLT garages; 11-10h/n KMCI garden level and lower road; 11-11b garage pad below lowest level; 11-18c deck-between-two-roads exception; 11-14b LPPI road at 20 %; 11-14h LPPI fence yard; 10-28b VNLK helo apron; 10-19d VHHH seawall; 10-19h KSEZ rock skins; 11-16r KDEN terminal; 12-02a (6) two named pieces; 12-04h's twelve named pieces.

### 5.4 Proposed first principles

1. **Airside first.** Airside never moves for an object by more than 0.5 m and never breaks a grade law; thresholds stay on their pins. (07-30; 10-19ac; 11-19s; 11-20b; 12-05c; 12-01e.)
2. **Judge by what a pilot sees.** 0.05 m on pavement, 0.5 m elsewhere; the observer list is the acceptance. (09-12y; 12-01e; 12-05g.)
3. **A group is what is connected seen from below,** by anything except a fence, hedge, free wall or flat ground sheet. (12-02a; 12-03a; 10-10n/o; 10-22b/o; 11-15c; 11-16k/u; 12-01g.)
4. **A group is rigid.** One zero; authored relative positions kept; everything inside moves with it; nothing acts on a piece. (12-03b; 12-04a (0); 12-04b (1)(2); 11-19f; subsumes 11-16v, 11-19j, 11-18h (1)(4).)
5. **Seat order.** Largest airside contact on the solved airside; else where groundside pavement reaches it within grade; else median ground. (10-22q; 10-23b/e; 12-04a (4); 12-04b (2)(5).)
6. **The seat comes first; levels are counted from it.** A pit is a lower level, never the base. (12-05f (1); 12-04i, pending D4.)
7. **Ground follows the underside.** One flat pad per large floored level; walls alone make no level; posts' bottoms make one; the step between a group's own levels hides in its wall and is not graded. (11-25m/n; 12-03e; 12-04a (2)(3); 12-04f/j/l/k; 12-05a/b/d.)
8. **Roofs are roofs.** Eaves, canopies, roofs and bare slabs never raise ground. (12-05e; 12-05f (4).)
9. **A base authored on a slope gets ground on that slope;** an open structure's ground follows its feet. (11-19o; 11-19q.)
10. **Within reason.** A large ground move to follow a pack needs an independent witness; a pack that flattens a whole airport is never followed; where pack and terrain disagree beyond reason the pack is left as authored and listed. (12-01f; 11-25f; 10-20w/x; pending D2.)
11. **Declared exceptions, by class and geometry, never by name:** long thin connectors, fences and free walls, vegetation, pits and portals, terrain shells and rocks, bridges, small isolated objects. (12-04a (5)(6); 12-04c/d/g/h; 12-03d; 11-13y (5); 11-25j/k/l; 10-22m/n.)
12. **The apron meets the building flush.** The pad stays flat and the apron twists within its limits; two contacts the pavement cannot join within grade are a warned error. (08-08; 10-02ag; 10-12l; 10-19ak/ar; 12-04a (4); 12-04e.)
13. **Groundside meets the building.** Roads weld to pads at their edge and ramp to them; frontages split-level by default and level along the building. (10-09j; 10-13a/d/e/f; 10-24a; 11-13v; 11-25g/h.)
14. **Away from the building, natural ground.** No graded skirt; steps only at a group's wall or an authored retaining wall. (10-09d (1); 12-04b (4); 11-13t/x; 12-01b.)
15. **Doubt keeps the simpler answer and lists the site;** certainty scales with the size of the move; general rules only. (11-13r; 11-17g; 10-05e/g.)

## 6. Gaps: situations handled implausibly or not at all

| Class | What happens today | Evidence |
|---|---|---|
| Airside-fronting terminals in the new seat | Not published by the patch half; seated after the mesh as before | S2b replays: held or airside sources 0-1 per airport |
| Airside face not at the object's zero | Seat read from the wrong contact | LDSP #2385, #2386 (43.5366, 16.2990); #2062 LPHR; #1934 KLAX; #1886 SBSP |
| Buildings with no pad region (small, landside, off-patch) | Rigid group on unprepared ground: half floats, half sinks on any slope | 85-100 % of groups by count seated only after the mesh (size split not measured) |
| Sloped and stepped bases | Flat pads only | #2184 KASE covered parking (39.226775, -106.868670); #2187; #2349 GEML |
| Flat-authored pack on real relief | One level against sloping ground | #2266 MMUN; #2379 KCHS; #2381 HECA |
| Upper levels and terraces | Old writers kept; new reader not yet trustworthy | PHLI landside terrace (21.9784, -159.3494); S2c and S2d misses |
| Groups across a tile edge | Seated on one ground, drawn on another | #2129 EDDH |
| Sibling packs and far placements | Fixed-height rows of other packs inside the boundary not re-seated | #1252; #1656; #2250 LGKR |
| Connector ends | Warp exists; end gap not gated | #2287; #2231; #2334 |
| Terrain shells, hills, rock outcrops | Several open sites | #2197 ELLX; #2056 SBGL; #2064; #2053 SBRJ; #2040 KHAF; #2285 TNCS |
| Water-edge objects | Docks, sea walls, graded facades | #2364; #1896 PAKT; #2042 KOAK; #2054 KSFO |
| File explosion | Vegetation cut into one file per body; X-Plane hangs | #2382 MMUN: 44,953 object definitions |
| Mis-read storeys | One member's bottom makes a huge low pad | #2371 RJTT, 29 ha at -9 m |
| Silent failure | A failed object stage recorded as ok | #2186 |

## 7. Migration path

### 7.1 Order, effort, risk

Effort uses the owner's levels (10-20a). Counts are lane rounds; a miss costs a review plus a fresh round. On this chain six of nine patch-half rounds missed or stopped at a design point, and all six object-half rounds delivered, so patch-half items are budgeted at double.

| Step | What lands | Rounds | Risk |
|---|---|---|---|
| **Beta 9** | | | |
| V0 | Observer scorecard v0 from existing tools: rigidity, foot residual on the mesh, contact-on-pad share, counts of unenforced groups and held-seat disagreement; per airport; no-worse vs the last accepted build. Extend `tools/seat_bars.py` and `tools/harness/drawn_gate.py`. | 1 medium | Low |
| S2d' | S2d with the 7.2 changes: lower levels as specified; upper levels only with a witness, else today's upper writers stay | In flight; +1 high if past S0 | Medium |
| I | Merge `la2`, the `lb` chain and S2d'; one build per touched airport; drawn gate at the 12-03 sites; scorecard on 6 evidence + 10 signed-off airports | Integration | Certified airports move (LGAV 43 shares, OMDB 7; judged by 12-01e) |
| **Beta 10** | | | |
| G1 | Group record saved in the plan; one contact map; the seat reads the airside-facing perimeter from it (LDSP class) | 1-2 high | Medium |
| G2 | Every non-excepted group's zero published before the mesh, held groups included; object stage reads it and derives nothing | 2 high | Airside movers at the door line (12-05c) |
| G3 | Pads minted from group levels on group footprints; one height unknown per groundside group in stage 2 | 2-4 high, spec first | Highest (09-14 pad-cluster rounds moved 13,637 airside vertices, stopped five times). Mitigation: airside-fronting pad outlines stay as today |
| G4 | Object stage becomes a writer; chain deleted for grouped bodies; no cuts inside a group; cap + report on object-definition growth | 1 high + 1 medium | Low once G2 holds (bar: plans identical) |
| G5 | Off-patch ground shaped from the same pad list | 1 spec + 2 high | Prior miss (25m follower step) |
| **1.0** | | | |
| W | Witness layer for upper levels and "within reason" | 1 spec + 2 high | Medium |
| P | Sloped and stepped planes (11-19o) | 2 high | Medium |
| T | Tile-edge groups and sibling packs take the published zero | 1-2 medium | Needs both tiles built |
| R | Scorecard on the drawn mesh airport-wide, and in the app's build report | 1-2 medium | Low |

Totals: Beta 9 about 2-3 rounds plus integration; Beta 10 about 10-13; 1.0 about 7-9.

### 7.2 What to change in S2d before it lands

1. **Upper levels need a witness, or wait.** A wrong upper level raises ground ≥3 m under ≥250 m² (an unauthored plateau, "broken"); a missed one leaves a slab edge over low ground (today's state). For Beta 9 keep the existing upper writers wherever the new reader has no independent witness; print `upper_unread`/`upper_disagree` at all airports before removing anything. Needs the owner (12-04k (3), 12-05a say the old writers go).
2. **The two new shares are a threshold tuned on one site** (roofs 0-1 %, PHLI terrace 8-16 %; LDSP roof pieces 4-6 % in a snapshot, on the 5 % line). Label both keys provisional and list every piece within a factor of two of either.
3. **Run the census-only S0 on all 13 plan airports and the 10 signed-off ones** (no solve; reader 0.2-0.4 s, maps 3.5-15 s per airport).
4. **Check the root before counting levels from it.** Print each pad's root evidence; stop when the modal bottom of the airside-facing perimeter differs from the root by > 0.5 m (LDSP).
5. **Fragments.** The PHLI terrace read as pieces of ~476, 143 and 122 m²; only one clears 250 m². Confirm the closed footprint covers the whole terrace.
6. **List sloped pieces** rejected by the flatness test as "sloped level, not handled (11-19o)".
7. **Make "contact cells within 0.05 m of their pad level" a bar** (not worse than control per airport).

### 7.3 What to delete, and when

- Beta 9, with the merge: the dead holds cut on `la2`; the old lower-level writers cut on `lb2s2c`.
- Beta 10, G4: `touch_seat` seat/stack moves, `split_bar`, seat and frame tilt, `tilt_float`, own-ground weld and coarsen, isolated vacate for grouped bodies; `footprint_unit` pad-median datums; `one_zero.reduced` and `median_ground`; `underside_admission`; the grounded-feet gate as a seat population.
- Beta 10, G3: pad ownership by plurality (`group_pads` provenance); classify-cluster pad minting for non-airside pads.
- On parity (W): `plan_up`, `_upper_split`, `group_up`, `upper_level.past_the_wall`.
- Documents: `zero-airside-plan-20260903.md` is still the plan of record in CLAUDE.md and predates the v2 object work; name the one-seat chain plus this target instead.

### 7.4 Gates that would prove plausibility

- Lane gate (replay): scorecard lines O1, O3, O7, O9 from the plan and graded surface; airside movers per 12-05c.
- Integration gate (one build per airport): all nine lines on the drawn mesh and written pack; drawn gate at named sites; no line worse than the last accepted build.
- Standing counters on every build: groups seated before vs after the mesh; held-seat disagreement > 0.05 m; object definitions written vs authored; upper levels accepted, with witness named.

## 8. Owner decisions

1. **Is the scorecard the gate?** "No observer line worse than the last accepted build" as the acceptance for seating changes, replacing mover lists. Recommendation: yes.
2. **How far may the ground move to follow a pack with nothing else agreeing?** ("no limit" 12-04b vs "within reason" 12-01f / "leave LDSP floating" 11-25f.) Recommendation: up to one storey freely; beyond that only when real terrain, pavement or the airside agrees, otherwise leave the pack as authored and list it.
3. **Upper floors with nothing beneath:** raise the ground only where a second witness agrees; until then keep today's behaviour. Recommendation: yes for Beta 9 (relaxes "old writers removed" for upper levels only; answers S2d Q1 as "the whole piece, not per cell").
4. **Which height is the ground line when a terminal's airside walls end above or below the object's zero** (LDSP +2.97 m)? Recommendation: the airside-facing wall bottoms seat the group; 12-04i applies where no airside contact says otherwise.
5. **What "complete" means for Beta 9.** Recommendation: rigid groups, one zero per group, lower levels from the underside, and the scorecard not worse. Upper-level rewrite, sloped bases, pads for groups outside the patch and deletion of the old chain move to Beta 10.
6. **Adopt the fifteen principles as the law briefs cite,** older seating rulings marked superseded; pick one gap value for "touching" (0.1, 0.5, 1, 2 m all live; recommend 12-02a's 0.1 m, or 1 m for walls, roofs and decks).

## 9. Not verified

- No build, replay or census was run. `Ortho4XP/STATUS.md` not read.
- Rulings read in full: 12-04a..l, 12-05a..f, 12-02a, 12-01e/f, 12-03b/e, 11-19o/j, 11-18h, 11-16v, 09-12y, 11-25f/g/m/n, 11-13y, 11-14c, 10-23b. All others by heading only (RULINGS uses three entry formats; `grep "^## "` misses 10-20..11-11). The law tables (`law/*.toml`), the grade check's exemptions, the CLAUDE.md files and the master's memory rules were NOT audited line by line — the full rules audit the owner asked for at 05:38Z is a follow-up.
- The one-seat spec's mechanism census (§4) was sampled, not re-verified row by row; the spec says the between-stages hook calls `group_level_rewrite`, but `build.py:796-820` shows only `blend_release`, `reach_seed_rewrite`, `floor_follow_rewrite`.
- la1/la2 claims ("0 groups spread > 0.01 m at 13 airports", "-502 net lines, plans identical") are from the master handoff; the scout's own diff of `la2` vs 530bf530f is +977/-542 under `Ortho4XP/src`; `lb2s2c` is +3,814/-2,698.
- Enforcement/contact-on-pad figures read from S2b `replay.log` report lines (code 755e6fd4b); "terminals are not published" inferred from `by_source` counts and the module docstring.
- S2d S0 figures here are snapshots taken while the lane was writing them.
- "Standing parts > 0.5 m off" (18,527 -> 11,273) is an emulation from the grouping spec.
- Issue bodies read: #2129, #2266, #2349, #2371, #2379..#2383, #2385, #2386; others by title.
- Round/effort estimates are judgement from this chain's history, not measured.

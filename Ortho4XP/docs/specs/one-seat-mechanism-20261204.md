# One seat mechanism: sequence review and completion plan (RULINGS 2026-12-04a)

Architecture review (Fable scout, 2026-12-04), committed by the master. Owner answers to Q1-Q5 (section 7) pending.

Scope as narrowed by the owner at 06:15Z: (A) rigidity, one zero per group; (B) groundside grading to the undersides of seated groups. The pavement solve and the airside touch-point seating stay as they are.

Code was read at `0b7e41c65` in `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607`. HEAD is now `877f3c345`, which adds only the 12-04a ruling (no change under `Ortho4XP/src` or `Sources`). Paths below are relative to that root; `S/` means `Ortho4XP/src/auto_patch_v2/`. Nothing was built or replayed; every number comes from existing plans or from code and law text.

## 0. Answer in brief

- **The owner's sequence is implementable without touching the pavement solve.** The staged solve already has a between-stages hook (`S/pipeline/build.py:800`, called at `S/solve/design.py:301`). The bridge code (19s) uses it, and `S/constraints/group_level.py:127` already uses it to pin a group's lower level to the group's zero read on stage-1 levels. The plan seats every group there, pins its pads there, and makes the object stage obey.
- **Two faults produce the 12-03 evidence.**
  - The arrow points from pad to zero: `S/airport/footprint_unit.py:438-592` sets a unit's zero to `median(pad.z) − wall base`, and `S/airport/open_frame_seat.py:196-284` falls back to the median of those.
  - About twenty passes can still move a body after its group zero is chosen (`S/airport/placement_plan.py:1362-1603`).
- **Measured on the current plans (section 8):** shares (group × placement unit) whose written bodies disagree on their zero by more than 0.5 m:

| Airport | Shares > 0.5 m | Bodies in them |
|---|---|---|
| KATL | 12 | 366 |
| KMCI | 37 | 864 |
| CYYZ | 6 | 416 |
| HECA | 52 | 730 |
| LGAV | 43 | 149 |

  Terminal F (g124446) holds 152 bodies with zeros from 286.12 to 301.34.
- **Smallest complete version:** rounds A0 + A1 + B1 (two parallel Opus high rounds after a short instrument round), then one integration. A and B must be handed over together: A alone makes groups rigid over pads that are still levelled independently, which trades broken groups for floats.
- **The joint pavement + group-zero unknown you proposed at 06:12Z already exists** as the held block datum; no rework is needed (section 3).
- **Correction to the 06:07Z answer to the owner:** the pavement solve does not stop creating all pads. It keeps one flat held height per airside-fronting building group; that is the airside seating he calls good. Every other pad level (lower and upper levels, landside, garages, non-airside groups) is set after the pavement, from the seat.

## 1. What the grouping specs left open

Sources: `/Users/noah/XPTerrainBuilderData/.harness/findings/grouping-20261202/` (`SPEC-grouping.md`, `SPEC-stage45.md`, `REPORT-lgroup1.md`, `REPORT-lgroup2.md`, `REPORT-lgroup3.md`).

**Unspecified:**
- **Sequence.** V4 says "one zero per group by rules in force (airside floor 22q, else pad datum, else ground_plane)". "Else pad datum" is the wrong-way arrow, written into the spec; nothing says when the zero is chosen relative to pad levelling.
- **Single mechanism.** Stage 2 says "seat rules kept". Nothing lists which rules may act inside a group, so all stayed.
- **Zero key.** The code keys the zero per (group root, frame), not per group.
- **Pads from the underside.** Stage 4 names it in one line with no derivation site; only one-cluster-per-group landed, and #2383 then re-cut decks, connectors and floors into separate clusters with independent datums.
- **Non-airside datum, walls without floor, level minimum, multi-contact.** Now ruled in 12-04a (1)-(4).

**Unimplemented:**
- Stage 4: pad levels from the underside; deletion of the contact passes.
- Stage 5: partial. Bodies on the group point vs kept rows: MMUN 182 vs 3,166, PHLI 143 vs 439, KATL 2,230 vs 1,824. 5b (multi-anchor, stock rows) not done. Stage 6 is Post 1.0.
- lgroup1: OTHH pack stage; water decks still in the view; no L0 captures registered.
- lgroup2: no closing build; dead code left (`st.unit_carried`, `placement_file._unit_carried_file`, `SplitSet.families`); `bind_plan_overlaps`, `coarsen`, `re_cut_by_terrain`, `attach_leaves` still run inside one group; the Q5 afloat guard kept "until stage 4"; newly-afloat lists open (LGAV 57, KCLT 29, KCHS 14, OTHH 13, LEMD 10, PHLI 7, MMUN 4, KEGE 2).
- lgroup3: touch_seat's seat move was deleted only for single-view-group shares; stacked decks, riders and connector tables stayed; no tile build or drawn gate.
- Underside spec (25m/25n): in-patch follower step G2 missed; only admitted units are seated from the underside.

## 2. Current sequence and wrong-way arrows

| # | Stage | Site | What happens |
|---|---|---|---|
| 1 | pack stage | `S/pipeline/build.py:640` (def `:146`) | Groups formed (`:312`, `:347`); undersides attached (`:355`); clusters = groups minus connectors and decks, split by floor (`:366`, `S/airport/placement_family.py:536-650`) |
| 2 | classify | `build.py:673` | Pad regions minted from cluster outlines and platforms (`S/classify/evidence.py` `cluster_pad_pieces`; `S/planar/group_low.py:117`, `group_up.py:74`) |
| 3 | prefix | `build.py:767` | Planar map and pad rows (`S/constraints/pads.py:829/984/1145`, `platform.py`, `cluster_pad.py:429/657`) |
| 4 | stage 0, pass 1a, interval, pass 1b | `build.py:855`; `S/solve/design.py:213`; `S/constraints/no_step.py:456` | Airside solved; each held block's datum D pinned from pass-1a contact levels |
| 5 | between stages | `build.py:800`; `design.py:301` | `door_pad.blend_release`, `group_level_rewrite`, `floor_follow_rewrite` (19s) |
| 6 | stage 2 | `design.py:307-317` | All other pad levels (frontage fit or own DEM datum), roads, ground. In-patch cut/fill is decided here, before any object is seated |
| 7 | emit | `build.py:1065-1083`; `S/pipeline/rebake_inputs.py:699` | Rebake plan; pre-mesh seats only for admitted units (`:622`); perimeters (`:668`) |
| 8 | raster cut/fill | `Ortho4XP/src/auto_patch/terrain_cut_stage.py` (from `Ortho4XP/src/O4_Vector_Map.py:2415`) | Perimeter grade with its own zero (`S/airport/unit_perimeter.py:211`) |
| 9 | mesh | | |
| 10 | object stage | `Ortho4XP/src/auto_patch/object_stage.py:1513`, `:592`; `S/airport/placement_plan.py:230` | Groups formed again (`:533-536`); zeros (`:546`, `:566-567`); per-piece chain (`:1362-1531`); post-passes (`:1559-1603`); row seats (`S/airport/placement_write.py:293-308`) |

**Wrong-way arrows against the owner's order:**
- **W1** pad level → group zero (step 10 reads step 6's pads).
- **W2** terrain is cut and filled (steps 6, 8) before groups are seated (step 10), so it can never be graded to a seat.
- **W3** three derivations of one number: D and t in the patch half, `unit_perimeter._zero`, and the object stage's `airside_zeros` / `plan_unit_datums`.
- **W4** groups are cut differently in the two halves, and the zero is keyed per (root, frame).
- **W5** per-piece passes run after the zero.
- **W6** since #2383 the pads of one group are separate clusters with independent datums. This is the direct cause at KMCI and LDSP.

**Right-way precedents already in the code:** 19s generated decks; `group_level_rewrite`; `landing_rows` (z = D + y); the 1a / interval / 1b hold; `underside_seat` (z0 = D − t, written before the mesh).

## 3. Pavement solve: verified, no rework needed

- **Feasible routes are not built from buildings.** The route graph is the 1202 centreline network only, with "no pad frontage hop" (`S/constraints/routes.py:1-40`). Taxi-route yield reads runway levels, "never a pad contact" (`S/constraints/taxi_route_yield.py:1-22`, `:105-116`).
- **Buildings enter stage 1 through one door, the hold.**
  - Contacts: `S/constraints/platform.py:871` (`hold_sets`).
  - One datum column per held block: `S/model/platform.py:300`, joined to the airside population at `S/solve/design_roles.py:72-84`.
  - Two-sided rows `z_contact − z_datum = 0`: `platform.py:1025-1040`.
  - Feasibility interval over the stage-1 cap rows: `no_step.py:337`, `:456-485`. The datum is pinned at the interval point nearest the median pass-1a contact level.
  - Runway flex 20 %: `S/law/emit.toml:400`. An empty interval gives a priced residual hold, reported.
- **Your per-group unknown is this, already.** `frontage_blocks_max = 1` (`S/law/structures.toml:777`) and `datum_groups` (`platform.py:1043`) make it one level per connected complex. Cost: one column per held block, two entries per hold row, eliminated as a constant in pass 1b.
- **A free group unknown was measured ill-posed** (`S/solve/design_stage.py:82-108`: a HECA datum moved 0.914 m on a null change), which is why the interval pins it.
- **Stage 1 already refuses every other pad row** (`design_roles.py:87-109`; registers at `emit.toml:683-757`): flat, frontage level, collar rim, groundside frontage, kerb, storey shell datum, foot rows, and the 1 % ceiling.
- **Only gap against 12-04a (4):** hold rows carry no authored offset, so two contacts at different authored heights cannot share one datum. I recommend census-and-report in B1, not a rework.
- **Floor vs wall contact.**
  - The hold contact is a plan weld (a pad-face vertex shared with an airside face), floor or wall alike.
  - The object stage's airside zero uses walled feet within 1 m of rolled-on pavement (`S/airport/airside_group_seat.py:145`).
  - The underside's `t` is the floor at airside-contact stations (`S/airport/underside_seat.py:60`).
  - A wall dropping past the apron to a lower floor is today's `pad_sunk` case (`S/constraints/pad_sunk_level.py`: own ground).
  - Target: a floor contact seats the group. A wall-only contact does not; that level gets a pad at z0 + y_k if another level floors onto airside, else the group is non-airside (balance) with the wall as the terrace face. Pavement is unmoved either way.

## 4. Seat-mechanism census

Fate: **A** absorbed into the one group seat; **S** lawful sub-case under 12-04a (5)/(6) or a non-group class; **D** deleted for grouped bodies. Counts are KATL plan counters. Sites are under `S/airport/` unless shown.

| Mechanism | Site | Reads → writes | Ruling | KATL | Fate |
|---|---|---|---|---|---|
| Airside floor zero | `airside_group_seat.py:145` | mesh at stand-side walled feet → zero per (root, frame) | 22q, 23b | 13 groups | A (rule kept; read once on stage-1 levels) |
| Root zeros | `open_frame_seat.py:196-284` | airside zero, own ground, median unit zero | 12-02a V4 | | A (reader of the published seat) |
| Unit datums | `footprint_unit.py:438-592` | pad median − base, else ground median | §16g | 388 units | D (pad branch is W1); ground branch → balance |
| Group-zero applier and guards | `open_frame_seat.py:383-548` | zero → body | 22o/q | 1,340 bodies; 95 kept afloat | A; guards D except connector |
| Group anchor (V5) | `group_anchor.py:118/163` | one DSF point per group | 12-02a | 2,230 bodies; 1,824 kept rows | Kept as write encoding |
| Underside seat | `underside_seat.py:296` | D − t → pre-mesh rows | 25m/n | admitted only | A (every group) |
| Perimeter zero | `unit_perimeter.py:211` | D − t or ground | 25n | | A (reads published z0) |
| Held datum and hold | `S/constraints/no_step.py:456`, `platform.py` | pass-1a contacts → D | 09-30f | | Kept unchanged |
| Lower/upper level pin | `S/constraints/group_level.py:127` | stage-1 levels → pad pin | 23b/e/f | | A (generalised to every level) |
| Pad level: frontage fit / DEM datum | `S/constraints/pads.py:984`, `:829` | apron edge or DEM → pad plane | 10l/10y | | D for group pads (level = z0 + y_k) |
| Cluster offsets, landing rows, shell datum, sunk terrace, foot rows, pad relief | `S/constraints/cluster_pad.py:657`, `platform.py`, `shell_datum.py`, `pad_sunk_level.py`, `foot_rows.py`, `pad_relief.py` | own level readers | 13bj, 13w/x, #2188, 11q, 11j | | A in B1 (pinned); readers deleted in B2 |
| Open-frame rigid, zero-level, level base, one building, pad-block sever | `open_frame_seat.py:61`, `zero_level_seat.py`, `level_base.py`, `one_building.py`, `pad_block_seat.py` | per-unit zeros | #2118, #2195, 19u | | A / D |
| Own-ground weld | `placement_plan.py` chain | body → own ground | #1146 | 64 | D in groups; S for soft |
| Own-ground coarsen | `own_ground_coarsen.py:34` | pieces → own ground | | | D |
| Touch seat: seat / flat / pads | `touch_seat.py:175/364` | touching groups → moves | 16u/v | 257 moved | D |
| Stack moves | `touch_seat.py:452-474` (reason `:82`) | deck → its support's zero | 18h (2) | 2 decks, 44 riders | D inside a group (12-03a); this is the Terminal F writer |
| Split bar | `split_bar.py:211` | senior body → whole or split | 19j | 243 whole, 272 moved, 143 split | D |
| Written group | `written_group.py:61-111` | kept → written whole | 12-03b | 581 placements | A (true by construction) |
| Soft join | `soft_join.py:61` | soft bodies | 12-03d | 562 | S |
| Isolated seat | `isolated_seat.py:276/488` | lowest contact feet | 13y | 387 | A where a pad is drawable; S otherwise (Q3) |
| Deck warp, line bend | `deck_profile.py`, `line_bend.py` | connector between two seats; fences | 17t, 12-01g | 6; 43 | S |
| Seat tilt, frame tilt, tilt float | `placement_seat_tilt.py`, `tilt_float.py` | tilt to ground | 10-01k, 18h (4) | 4 applied | D in groups |
| Bridge family: airside deck, free bridge, cut deck, portal datums, viaduct decks | `airside_deck_seat.py`, `free_bridge_seat.py`, `cut_deck_seat.py`, `bridge_family.py` | bridge code | 22m/n/p, 10-26d, 19s | 333 viaduct decks | S (12-04a (5)) |
| Pits, walled plate, trench floor, portals | `walled_pit.py`, `pit_frame.py`, `object_floor.py`, `S/constraints/walled_plate.py` | cut into terrain | 11-11f, 27t/u | | S (6) |
| Terrain-shaped, terrain base, shell seat | `terrain_shaped.py`, `terrain_base.py`, `shell_seat.py` | terrain grades to them | 25k/l | | S (6) |
| Carriers and riders | `placement_carrier.py`, `frame_riders.py`, `ground_frame_riders.py`, `adapted_riders.py`, `riders.py` | rider → carrier | 12-02a V6, #1214 | 1,193 carried | A (member at authored offset from the group zero) |
| Row seats: MSL, authored AGL, centreline, gantry, hung, buried, deck ends, lifted feet | `placement_write.py:366` | row → seat | 10-07b, 14g, 10i, 30b/c/f | 24 MSL seats | MSL S (Q2); gantry and centreline S (airside-derived); rest re-censused in A1 |
| Facade seat, agp ground | `placement_write.py:304`, `:308` | polygons and .agp | #2042, #2090 | | S (not OBJ groups) |
| Entrance seat, deck plates, drawn anchor, cut rise | `placement_plan.py` `_drawn` chain | connector and cut classes | #1747, #2112, #2075, #2356 | | S, to confirm in A1 (docstring-level read only) |

## 5. Target sequence

1. **Pack stage (unchanged):** groups (12-02a) and their underside maps.
2. **Pavement (unchanged):** stage 0, pass 1a, interval, pass 1b. Airside is final here and includes the existing frontage hold.
3. **Seat every group once**, at the between-stages hook (`build.py:800`). New single derivation site, one `GroupSeat {gid, z0, source}` per group:
   - **Class routing first** (12-04a (5)/(6)): connectors and bridge decks, soft groups, pits and tunnel walls, rocks and hill shells, and MSL rows take no group seat.
   - **Touches airside:** z0 by today's rule (22q/23b), read on stage-1 levels. The linear witness for this already exists (`group_level.py:54-93`); for a held block it equals D − t.
     - "Touches" = a walled ground-contact foot of the group on, or within 1 m of, rolled-on airside pavement. Stand-side feet (within 60 m of an apt.dat stand) take precedence.
     - Several contacts: the largest seats the group (12-04a (4)).
   - **Touches no airside:** z0 = the height that balances cut and fill, i.e. the area-weighted mean of (DEM − underside y) over the footed outline (12-04a (1)).
4. **Pads:** every pad level k of the group is pinned as a stage-2 constant at z0 + y_k (the `_pin_rigid` path, `group_level.py:174`).
   - B1 uses today's regions.
   - B2 mints regions from underside levels: floored levels only; walls without a floor make one pad at the walls' bottom; a floored level under about 50 m² joins its neighbour; a run of post feet shares one pad (12-04a (2)(3), 12-03e).
5. **Stage 2 (solver unchanged):** roads, lots and ground conform to pavement and pads. Airside movers are zero by construction (`design.py` docstring: stage-1 columns are substituted as constants).
6. **Publish** `group_seats` in the rebake plan; the raster perimeter grade reads it.
7. **Object stage:** every body of a group is written at the group's z0 plus its authored y; nothing runs after it. Riders sit at their authored offset from the group they ride. Excepted classes go to their own rule by class, before the chain.

## 6. Rounds

Lanes stop at replay evidence (17r). Recipes run from `Ortho4XP/`; flags are as indexed in `tools/INDEX.md` rows 72, 192, 204, 205, 260, 261, and the lane should confirm them there.

**A0 — instrument (low, under one round).**
- Promote the rigidity census into the nearest fit: `tools/seat_feet_census.py` already has "coherence bars: group offsets" (INDEX row 261); otherwise `tools/group_census.py`.
- Definition: per written body, zero = `surface_z − y_zero`; body → view group by majority of its components' pids in the rebake plan's `footprint_groups`; spread per group, and per (group, unit).
- Print declared-class counts separately (connector, soft, pit, shell, MSL, bridge) so exclusions are visible.
- Bar: reproduces section 8 on the existing plans.
- The scratch script is kept at `/private/tmp/claude-501/s/668589751923/scratchpad/rigid.py` (61 lines) for promotion.

**A1 — one zero per group, nothing after it (high; object stage only).**
- Zero keyed per group. Source: published `group_seats` when the plan has it, else today's `root_zeros` reduced to one value per group.
- The per-record chain collapses to one step for grouped bodies.
- Post-passes skip grouped bodies: touch seat and stack moves, split bar, own-ground weld and coarsen, isolated vacate, tilts.
- Excepted classes are routed by class before the chain.
- Bars:
  - Rigidity census: 0 groups with spread > 0.01 m outside declared classes, at the 13 airports of section 8.
  - Declared-class body counts do not rise without a named reason.
  - Terminal F g124446, KMCI g30217, CYYZ g6548 and PHLI g17402 each at spread 0.
  - Mover list per airport by first-writer reason.
- Replay: `venv/bin/python tools/v2_rebake_replay.py plan PLAN.json MESH --graded G.json --sampler graded --mesh-also airport --groups`.

**B1 — seat and pin (high; patch half; parallel with A1).**
- `GroupSeat` at the hook; every existing pad face of the group pinned at z0 + y_k; non-airside groups at balance; publish in the rebake plan.
- The object stage's pad-median fallback (W1) is deleted once A1 reads the plan.
- Census and report of multi-height airside contacts (12-04a (4)).
- Bars:
  - Airside movers 0: `venv/bin/python tools/airside_value_delta.py BASE.osm ARM.osm --tol 0.01 --by-ref`.
  - Each pad face within 0.01 m of z0 + y_k.
  - Airside-touching groups: |z0 on stage-1 levels − today's zero on the mesh| ≤ 0.05 m, outliers listed.
  - Group feet vs their graded pad ≤ 0.05 m.
  - 12-03e acceptance: PHLI 2 pads, LDSP ≥ 3, KMCI garage low level.
  - Thresholds on their pins; law-true grade rows not worse (12-01e).
- Replay: `venv/bin/python tools/v2_solve_replay.py --capture ICAO --out DIR/ICAO.pkl`, then `--replay DIR/ICAO.pkl --from classify --emit --rebake-plan`.

**Integration (after A1 + B1).**
- One tile build per touched airport on the merged code: `venv/bin/python tools/harness/build_airport.py ICAO --tile LAT LON` with `--pack-copy`.
- Then `venv/bin/python tools/harness/drawn_gate.py ICAO --tag T --site NAME=LAT,LON[,R] --against BASE.json` at the 12-03 sites: KATL Terminal F, KMCI garage, CYYZ T1, LDSP terraces, PHLI.
- Rigidity census on the built plans; crossing census.

**A2 — delete (medium).**
- Remove the mechanisms marked D and lgroup2's dead code.
- Bars: placement and rebake plans identical to the integration build's; ratchets fall; net lines negative.

**B2 — pads from undersides (high).**
- One level reader on the underside map, replacing the floor split (`placement_family.py:631`), `group_low`, `group_up`, `pad_sunk`, landing rows, shell datum and foot rows as level sources.
- Pads for groups that have none today.
- Bars: level count per group before and after (`tools/underside_census.py`, `tools/unit_levels_census.py`); a U-basement gives one pad; airside movers 0.

**B3 — ground between pads and beyond (high; needs its own spec).**
- The in-patch followers that missed in 25m (lots and roads meeting pad edges) and the raster perimeter grade from the published seat.
- Measure the miss first. Beta 10 candidate.

## 7. Cases that may fall through

| Case | What the target does | Owner ruling needed |
|---|---|---|
| Airside contact at two heights | Largest contact seats; B1 lists the others with their height gap. Holding them as fixed heights needs offset hold rows (pavement rework, out of scope) | No (12-04a (4)); flag: the full form of (4) is deferred |
| Wall-only airside contact | Not an airside seat (section 3) | No |
| Building fronting an apron across bare ground (HECA cargo, 27a (9), reach 50 m at `emit.toml:856`) | Today the pad follows the apron, but the object stage does not count it as touching | Q5 |
| No airside (garages, landside, off-apron hangars) | Balance on DEM; flat pads per floored level | No (12-04a (1)) |
| Long sloping groups (HECA) | Decks on piers and rails go to bridge code and connectors; a building stays rigid and upright with terraced pads. HECA's worst share (g52161, 66.55 to 101.63) is probably the rail connector: not verified | No ((5), 17t) |
| Very deep cut or fill; pack ground far from real ground (LDSP terrace 6 to 23 m, 25f) | See Q4 | Q4 |
| Sunk objects, pits, tunnels, trenches | Excepted (6). A basement of a building group: walls without floor make one pad; buried parts stay buried (10-22o) | No |
| Rocks, shells, hill models (ELLX, KSRQ) | Excepted (6): terrain grades to the shell edge (25k). A composite seats from airside if it floors onto it, else stays at the authored datum (25l) | No |
| Vegetation and soft groups | Own ground (12-03d) | No |
| Riders (gantry lights, roof signs, jetway strips) | Authored offset from the group they ride. Gantries keep 30b/c/f: top beams at the runway-end level, lights by one lift | No |
| MSL row inside a group | See Q2 | Q2 |
| Kept and tilted rows | Written at the group zero with their tilt; no seat tilt inside a group | No |
| Several separately placed objects in one group | See Q1. Groups spanning more than one unit: KATL 10, CYYZ 12, KDEN 11 | Q1 |
| Isolated or small objects with no drawable pad | See Q3 | Q3 |
| Group across a tile edge | One z0 per group from the airport build, the same in both tiles. Needs both tiles built to verify | No |
| Group across the patch edge | In-patch pads solved; the rest by raster grade. A pad at the edge may breach the 0.5 m open-edge bar: report with `tools/harness/census_open_edge.py` | No |
| Overhangs, multi-level undersides | Only floored levels get pads; ground under an overhang stays below the soffit (`unit_perimeter.py:460`) | No (12-04a (3)) |
| Neighbouring groups at different heights | Each pad hard; the gap grades between them; too narrow gives a declared wall terrace (25i (4)). The airside-touching group wins an overlap | No |
| Fill that would touch airside | Impossible by construction in stage 2; a level beside the apron at another height becomes a terrace wall at the pavement edge | No |
| Vertical steps in a heightfield | A step is one map edge wide, hidden under the wall line when the boundary is under the footprint. The U-basement's buried side is the test. Needs a tile build and drawn gate | No |
| Mesh and DSF resolution | Pads below the mesh's resolvable size are not drawn (Q3). Off-patch pads depend on the raster stage; the float is measured by the drawn gate | No |
| Road bridges and tunnels | Bridge code (19s), unchanged; they meet a building group as connectors | No |
| Raised apron enclosed by walls (12-03c) | Pavement, Beta 10 | No |
| Certified airports move | LGAV 43 shares (149 bodies), OMDB 7 (116), BIKF 3 (7), KEGE 1 (11) are over 0.5 m today and will move; judged by 12-01e bars | No |

**Owner questions (each one plain question with a recommended answer):**

- **Q1.** When a group is made of several separately placed objects and the author never stated their relative height, may we assume they stood on one level so the group moves as one? Recommended: yes; where their touching edges then disagree by more than 0.5 m, the link is treated as a connector (as sky bridges are, 17t (2)) and reported.
- **Q2.** A group holds one object the author fixed at a sea-level height and others placed on the ground: move the fixed one with its group, or leave it and let the group come apart? Recommended: move it with the group (12-03b); fixed-height objects in no group stay where authored.
- **Q3.** For small objects where the mesh cannot draw a pad (a hut or mast), keep today's rule that it sits on its lowest foot so nothing floats (11-13y)? Recommended: yes.
- **Q4.** Is there a limit to how far we cut or fill to reach a group's underside, given you ruled on 11-25 that LDSP's terrace may be left floating? Recommended: no limit under the group's own floor, ground back to natural within about 60 m outside it, and anything beyond one storey listed in the build report.
- **Q5.** A building up to 50 m from an apron with only bare ground between (HECA cargo): seat it from that apron's level as its pad does today, or on its own ground? Recommended: from the apron.

A "no" to Q1 changes A1: the zero stays per placement unit and rigidity is only within a unit. A "no" to Q4 adds a depth cap and a float report to B1.

## 8. Measurements

From the plans in the master tree (`Ortho4XP/Patches/<bucket>/<tile>/o4_v2_placement_<ICAO>.json` with `o4_v2_rebake_<ICAO>.json`; KATL's is stamped Dec 3 18:11). Shares are (group, placement unit).

| Airport | Grouped written bodies | Shares | Multi-body shares | Spread > 0.05 m | > 0.5 m (bodies) | > 2 m | Groups over > 1 unit |
|---|---|---|---|---|---|---|---|
| KATL | 3,044 | 1,103 | 264 | 48 | 12 (366) | 1 | 10 |
| KMCI | 3,043 | 766 | 289 | 66 | 37 (864) | 5 | 4 |
| CYYZ | 977 | 353 | 84 | 14 | 6 (416) | 3 | 12 |
| PHLI | 543 | 228 | 51 | 20 | 5 (33) | 1 | 7 |
| MMUN | 626 | 472 | 48 | 3 | 1 (2) | 0 | 1 |
| HECA | 2,855 | 1,256 | 383 | 65 | 52 (730) | 11 | 3 |
| KEGE | 68 | 49 | 6 | 2 | 1 (11) | 0 | 3 |
| LGAV | 1,384 | 1,117 | 153 | 92 | 43 (149) | 5 | 4 |
| KDEN | 1,478 | 1,328 | 44 | 14 | 8 (23) | 2 | 11 |
| OMDB | 612 | 387 | 65 | 13 | 7 (116) | 2 | 3 |
| BIKF | 114 | 100 | 4 | 3 | 3 (7) | 0 | 2 |
| EGLL | 762 | 441 | 66 | 13 | 8 (182) | 2 | 1 |
| KMCO | 886 | 745 | 107 | 11 | 5 (13) | 1 | 2 |

**Worst shares:**
- KATL g124446 (Terminal F): 152 bodies, 286.12 to 301.34.
- KMCI g30217: 364 bodies, 300.01 to 305.89.
- CYYZ g6548: 384 bodies, 168.17 to 183.26.
- PHLI g17402: 53.79 to 56.78.
- KDEN g1392: 1635.50 to 1687.46.

**Final writer per written body:**
- KATL (3,517 bodies): one connected group 981; rides its group's footed body 535; surface at the body's own zero 385; isolated 382; whole (19j) 243; one touching group 212; on a named pad 199; rests on it 166; low-side foot 120; soft joined 112.
- KMCI (3,445 bodies): group 1,566; body's own zero 461; rides 351; soft 212; touching 205; low-side 170; on pad 138.
- Bodies re-seated more than once: KATL 1,550; KMCI 2,017.

**Caveats:**
- Written bodies only; kept-whole placements and row seats are excluded.
- Some spread is lawful today (connectors cut out of groups, #2381).
- I did not verify that each plan was produced at `0b7e41c65`.

## 9. Beta 9 timing

- **Smallest complete version:** A0 (short), then A1 and B1 in parallel (one high round each), then one integration. The integration covers the four evidence airports plus the ten signed-off airports of the no-worse check, at most four builds at a time by memory.
- **A1 is the risk.** It rewrites the centre of `placement_plan.py` (1,839 lines, the seat chain repeated three times) and will move bodies at certified airports. A miss costs a review plus a fresh round under the one-miss cap.
- **Full version** adds A2 (one medium round), B2 (one high round) and B3 (a spec plus at least one high round). B3 repeats a prior miss; I would not promise it for Beta 9.
- **Wall-clock:** I did not read the phase-time ledger (`~/.ortho4xp/auto_patch_build_times/`), so I give no build minutes. In rounds: the smallest version is two rounds plus integration at best, four with one miss.

## 10. Not verified

- **Read at docstring level only:** most seat modules in section 4; `classify/pad_sunk`; `jetway_strip`; `door_pad`; `weld_floor`; `deck_floor_follow`. Their fates are to be confirmed in A1.
- **Not read:** `Ortho4XP/STATUS.md`; the late and emit stage bodies; the integration build logs and drawn-gate outputs behind the 12-03 evidence (taken from your brief).
- **Rulings:** `docq` has no entry "2026-11-29q" (cited in code for cut connectors). Rulings 19p, 19r, 22b, 14a, 14c and 25e are known only through module text.
- **Replay flags:** as recorded from the index rows, not run.
- **Where pad faces clip apron cells** in the planar partition: not traced.
- **Site coordinates** for the drawn-gate sites: not looked up.

Net lines and new public symbols: none (read-only). Process: three mid-task scope messages each changed the deliverable; the shared scratchpad has no per-agent folder at its root, which is how I came to delete another agent's files.

## Files

- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/pipeline/build.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/solve/design.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/constraints/group_level.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/constraints/no_step.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/airport/placement_plan.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/airport/open_frame_seat.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/airport/footprint_unit.py`
- `/Users/noah/XPTerrainBuilder/.claude/worktrees/m607/Ortho4XP/src/auto_patch_v2/airport/touch_seat.py`
- `/Users/noah/XPTerrainBuilderData/.harness/findings/grouping-20261202/SPEC-grouping.md`
- `/private/tmp/claude-501/s/668589751923/scratchpad/rigid.py`
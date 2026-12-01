# #2279 step 2 — the kerb-level frontage (a unit's landside meets the building at its kerb)

Owner, #2279 (PHLI, terminal 21.97786, -159.34878): "the terminal's landside
is one level higher; the front access road and parking must be graded to
meet the bottom of the building and its kerbs, grading down to the retaining
wall (the level change is at the wall)". With RULINGS 2026-11-25b (5)
(pavements touching: the step is a wall) and 2026-11-25e (a groundside lot
follows its ground within its 5 % cap).

Step 1 (lane lphli, `56bca13af`/`31926d69f`): §27 keeps a lot that meets the
apron mostly across a unit's upper storey groundside as the unit's LANDSIDE
(`storey_edge.STOREY_LANDSIDE_KEY`), the storey's PLAN = the convex hull of
its upper parts; the lot is cut back from the plan and what it drew under the
plan became apron (the building's airside floor).

## 1 What step 1 left (measured, PHLI replay of the lphli capture)

- The kerb drive along the terminal's landside face lies INSIDE the hull but
  under no part: 2.9 k m² in two strips 67-72 m from any airside (hull
  34,586 m², upper parts 22,758 m²). Step 1 made it apron at the floor
  (47.17), a storey under its kerb.
- The lot beside the plan stood at 47.4-47.5 (ground 49.4-49.6): the road
  stub `small_roads:-386#1` shares vertices with the under-plan apron and the
  lot; its within-shape pair, the apron-edge ramp and their hard 5 % ceiling /
  10 % fallback-cap twins welded the lot edge to the floor; the §37 ramp
  ceiling (DEM + 0.5) held the road-shared lot vertices.

## 2 The rule

C1 (classify, `storey_edge._floor`). The building's airside floor inside a
landside lot is the storeys' BODY — their upper parts' footprints closed
across `[design] pad_frontage_m` — plus each piece of the lot inside the hull
but off the body that touches the airside (a bay of the airside face). A
piece inside the hull that fronts no airside stays the landside's. The lot is
cut back from the floor (not the hull); the floor rings ride on the lot as its
KERB LINE (`STOREY_PLAN_KEY`, with `STOREY_UNIT_KEY`).

P1 (planar, `planar/kerb_frontage.publish_kerbs`). After the pads and levels
are minted, each landside lot's record `{lot, plan, y}` (y = the storey's
rise, `STOREY_Y_KEY`) goes on the held block of the storey's unit the plan
covers (an upper level's block first, else the most covered) under
`model.registries.LANDSIDE_KERB` — no new registry field.

K1 (constraints, `constraints/kerb_frontage.kerb_frontage_rows`, family
`kerb_frontage`). Every groundside-pavement vertex (`groundside_face_roles`:
lot and front access road alike) outside the plan and within
`pad_frontage_m` of it, no stage-1 vertex and no pad's, takes ONE one-way
equality `z_v − z_D = y`, D the block's datum column (the landing rows'
column). A stage-2 row with D stage 1's constant: never pulls the pad.
Head `structures.building_pad landside_kerb` in `pad_flat_rulings` (§28's
senior price) and `one_way_rulings`. The lot grades away under its own law.

A kerb vertex is taken only where its own DEM confirms the storey as §27 read
it for the lot (`storey_edge.ground_confirms`: at least half the rise over
the airside's ground, `STOREY_AIR_Z_KEY`); a groundside face reaching into
the plan (a floor piece no aircraft reaches, a road into the building) is the
floor's side and gives no kerb vertex.

K2 (assembly post-pass `kerb_wall_exempt`, after the 5 % ceiling and the
fallback cap). Withdrawn: every row spanning a kerb vertex and a WALL vertex
(inside the plan or within `groundside_cutback_m` of it, or any airside or pad
vertex) — the wall at the plan edge, 25b (5); and every §37 road-ramp row all
of whose vertices are kerb vertices (the run-out precedent
`ramp_runout.runout_exempt`).

K3 (publication, `pipeline/kerb_publication.kerb_wall_joints`). The wall is
declared on the sidecar's `terrace_joints` channel (`wall_terrace`, the
`upper_rim_joints` form): the boundary of the plan (grown by the cut-back) and
of the pad/airside faces the kerb meets, kept within the frontage radius of a
kerb vertex, each run declaring the largest step the solve put across it.
The census's `pavement_over_road_cap` family now reads declared joints as the
within-shape family does (RULINGS 2026-10-19l: the census exempts declared
wall terraces) — a census reading change, measured on the control too.

No new law key, no tuned threshold, no ICAO literal.

## 3 Consumer census of the storey plan / landside record

| Reader | Reads | Effect of step 2 |
|---|---|---|
| `classify/airside_edge._landside_of_storey` | `StoreyBand.plan` (hull), `storey_height(plan=True)` | unchanged (detection) |
| `classify/storey_edge.storey_height` | hull, parts | unchanged |
| `classify/storey_edge.knife_storeys` | `_storeys_met` + `_floor` | cut-back and airside-floor pieces now from the floor (body + airside bays), not the hull |
| `classify/roles` hold test (`STOREY_Y_KEY`) | lot evidence | unchanged |
| `planar/overlay._storey_lots` → `low_level._upper_split` | `STOREY_Y_KEY` | unchanged (upper level minted where the lot meets a held pad) |
| `planar/kerb_frontage.publish_kerbs` | `STOREY_PLAN_KEY`/`UNIT_KEY`/`Y_KEY` | NEW: block record |
| `constraints/kerb_frontage` rows + wall exempt | `held[*][LANDSIDE_KERB]` | NEW |
| §28 `groundside_frontage_level` | pad relation | its rows from a kerb vertex to a pad under the plan are withdrawn by K2 |
| `groundside.groundside_ramps` (apron-edge ramp) | apron ↔ groundside pairs | withdrawn across the wall by K2 |
| `ceiling.pavement_ceiling`, `pavement_cap.pavement_road_cap` | difference rows | twins across the wall withdrawn by K2 (it runs after both) |
| `road_ramp` §37 target / ceiling | road vertices | withdrawn on kerb vertices (K2) |
| census (`check_grade`) | patch | sees the wall as a step between the kerb and the floor (reported below) |

## 4 Measured (PHLI capture `frames/lphli/PHLI.pkl`, replay --from classify)

Transect from the terminal (21.97786, -159.34878) heading 315, emitted patch:

| at | control (no lphli) | step 1 (lphli) | step 2 (this) | ground |
|---|---|---|---|---|
| 0-75 m terminal pads | 46.81 | 47.17 | 47.14 | 46.3 (airside) |
| 80-90 m airside floor | 46.81 apron | 47.17 apron | 47.14 apron | — |
| kerb (21.97850, -159.34935) | apron 46.81 | 47.44 | 51.22 | 49.5 |
| 95-135 m forecourt / lot | 46.81 apron | 47.6 | 51.21 | 49.5-50.0 |
| kerb deck bottom (datum + 4.1) | — | 51.27 | 51.24 | — |

Kerb rows: 203 vertices, median miss 0.02 m; misses > 1 m at the plan's two
ends (the SW corner road `small_roads:-544`/`-568` and a NE pocket), where
the hard 5 % lot ceiling to vertices whose ground has come down binds.

One-way: `--drop-generator kerb_frontage_level` vs the arm moves 0 airside
vertices > 0.01 m. The airside movers of step 2 vs step 1 (57 > 0.1 m:
`dsf:pol27` −0.10..−0.21, `pav35` −0.16..−0.24, `building11` −0.03) are C1's
stage-1 population change (the kerb drive left the airside floor).

## 5 Census and re-measure (lphli2 resume, 2026-11-25, on `9211ace7c`)

Classify census (`v2_solve_replay --reclassify --roles-out/--roles-against`)
over the latest registered capture of every other airport (27: CYYZ EKVG
ELLX ESSA GCLA KASE KBIL KBNA KBUF KEGE KIAH KJFK KLAX KMCO KMSY KORD KPHX
KRDU KSDL LFPG LPHR LPMA MMUN NZWN RJTT TFFJ TNCS): **0 storey-landside
lots** at each, so C1/P1/K1/K2/K3 have no population outside PHLI (PHLI: 6
landside pieces of `pav63`). The role flips the census reads against main
at EKVG / ELLX / KBUF / RJTT (§43 neck, 04u startup, one §27 strip) carry no
landside key: they are this branch's base, not step 2.

PHLI replay `--from classify` on this tree, 315° transect from the terminal
(face-interpolated z of the solved graded surface; ground = capture DEM):
pads/floor 47.14 (0-90 m); lot 51.20 at 95 m → 51.09 at 120 m → 50.97 at
150 m (ground 49.5 → 49.9 → 50.3); upper deck bottom 51.24. The kerb point
itself lies on the road stub `small_roads:-386#1` into the building (the
floor's side, no kerb vertex), which reads 48.44 between floor and kerb.
Airside movers, `--drop-generator kerb_frontage_level` vs the arm
(`airside_value_delta`): 0 > 0.01 m in every frame (row-side 7,031,
solve-owned 4,306 nodes).

# Step 3 — the retaining wall divides the two levels (lane lphli4, owner 2026-11-29T15:48Z)

Owner: "The whole airside level runs straight up to the retaining wall … Everything
north-west of that wall is one level up, the objects there all sit flat on the ground
terrain at that upper level. No tunnels and no trenches." General rule, no airport code.

## Attribution (PHLI, 1.0.604 code, replay of `frames/lphli-pads/PHLI.pkl`)

| What stands wrong | Row / pass |
|---|---|
| 47.52 m under the whole terminal and its kerb | `classify/storey_edge._floor`: the airside floor was the UPPER parts' own footprint (step 1's body), so every pad and the apron `pav63#4` under it was floor, 45-75 m past the wall |
| the kerb corridor 3-4 m down, the "tunnel" | `planar/deck_bridge`: `dsf:obj7663` (hard deck, frame from +4.1) read as a bridge, `[tunnel] clearance_m` floor 5.0 m under it |
| the piers' collars | `planar/pad_fill.pier_fills` `building11/landing0`, `/landing1`, off the same floor |
| the road steps at the kerb (-217 3.10 m, -552 2.54 m) | `building15` held at its own airside seat between the two |

## The rule

W1 `airport/level_wall.level_wall`: the unit's wall-class components standing on its
airside floor and a storey tall; pieces on one straight line are one wall, spanning half
the unit or more, the upper storey on one side, less than a pad's worth of the airside
floor past it. W2 the airside floor is the unit's plan up to the wall's airside face; the
plan past it is the LEVEL, one flat level at the storey's rise. W3 a level's ground is
never cut unless an object reaches below the level. No wall drawn: the storey edge, as
steps 1-2.

## Consumer census (RULINGS 2026-08-30l)

| Consumer | Reads | Ruling |
|---|---|---|
| `storey_edge._floor`, `knife_storeys` | the floor | the plan up to the wall; the lot is cut off it and split at the level's edge (`_at_level`) |
| §27 `airside_edge_flip` | the band | unchanged (the lot's verdict, not its extent) |
| `roles._cut_back_groundside` | `STOREY_Y_KEY` | unchanged: the level's lots weld to the pads' upper level |
| `planar/overlay` | cells | `past_wall`, `off_floor` (a lot welded to a pad's rim inside the wall ends behind it) |
| `low_level.plan_up`, `_upper_split` | storey lots | the level is a storey lot; a pad keeping a block on the floor is split at the wall; `_pads_past`: a pad wholly past it is the main block's landing |
| `pad_fill`, `landing` | blocks | unchanged (no fill is minted past the wall at PHLI) |
| `deck_bridge.deck_bridges` | pack decks | `on_upper_level`: no bridge unless the frame reaches `floor_sunken_min_m` under the level's base |
| `deck_takeover`, `survey_deck_cut`, stage 1's map | `deck_bridges` | read the same list |
| `kerb_frontage` (planar, rows, wall exempt, publication, census) | the record | + `level`: every groundside vertex on it takes `z_D + rise`; a pairwise row across the level's riser is withdrawn |
| `frontage_ramp` | kerb vertices | roads ramp from the level (step 3 of the terminal-frontage spec) |
| basins, object floors, emit | -- | none edited (lanes lwall3/lwall4) |
| stage keys | `stage_code`, `O4_Step_Code`, `provenance_code` | `airport.level_wall`, `planar.upper_level` |

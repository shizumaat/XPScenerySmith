# Rules audit (extends section 5 of the seating architecture review)

Read-only scout supplement to `Ortho4XP/docs/specs/seating-architecture-review-20261205.md` (a07321a06), owner request 2026-12-05T05:38Z. Nothing was built or edited. Citations are the integration head `origin/claude/project-thread-uw60z9` (tree m607) unless a branch is named. Lane lb2s2d head 02ae91855 "S0 (WIP, owner pause)".

## R0. The short version

The owner's rulings of 12-02 to 12-05 are coherent. What stops rounds from succeeding is mostly the rules around the seating law. Six problems, by rounds cost:

1. **Lane bars are stricter than the owner's law, and measure the wrong thing.** Specs written on 12-04 demand "airside movers 0 at 0.01 m" and "law-true row count not above the control". The owner has ruled six times since October that airside may move (up to 0.5 m, no grade violation). At least five recent misses were rounds whose sites passed and whose bar was one of these two counts.
2. **The grade census and the law tables disagree about what is lawful.** Each new seating law needed a matching census exemption that arrived a round late or not at all.
3. **Level rules are written from examples, one building at a time.** Each example-rule was implemented literally and broke on the next building (posts, pits, eaves, cantilevers).
4. **One idea, many numbers.** "Touching", "a different level", "big enough to be a floor" and "too small to matter" each have four to seven live values, in law tables and hard-coded in modules.
5. **No rule measures the thing the owner judges.** None of the 61 registered law families measures a placed object against the drawn ground. The observer list (12-05g) has no gate, so lanes are graded on proxies.
6. **Process rules contradict each other across files.** Three round caps, three closing-evidence rules, stale model and usage rules, a stale plan of record. The round cap resets each time a new spec is written, so one objective can miss four times.

Recommendation: adopt one short rulebook (R7), one bar template for every seating brief (R7.3), retire the items in R8. CLAUDE.md and memory edits in R8 need the owner's own yes.

## R1. The rule sources agents act on

| Source | Size | Problem found |
|---|---|---|
| `Ortho4XP/docs/RULINGS.md` | 11,312 lines, ~1,390 entries, ~440 on seating, three heading formats | Append-only with no status field; `docq.py ruling` returns superseded entries without a flag |
| Law tables `Ortho4XP/src/auto_patch_v2/law/*.toml` | 10 files, 1,689 keys; 85 switches (27 off) | 24 seating keys have no reader outside the schema; same concept under several keys |
| Numbers hard-coded in modules | 852 module-level numeric constants in v2 (537 in `airport/`); ~560 metric tolerances in seat packages (by name) | `TOUCH_M` five values (0.01, 0.1, 0.3, 0.5, 1.0), `JOIN_M` four, `STEP_M` five, `GAP_M` three; `Ortho4XP/src/auto_patch/CLAUDE.md:61` says never hard-code a rule number |
| `Ortho4XP/tools/check_grade.py` | 14,161 lines; `LAW_FAMILIES` 41 (:11097-11279); `STEP_EXEMPTIONS` 2 (:11293); `LAW_TRUE_KNOBS` (:11950) | No family for object seating; same-unit exemption only on the unmerged one-seat branch |
| `law/families.toml` | 61 families | None measures a placed object against the ground |
| CLAUDE.md files, `.claude/agents/lane.md`, `.claude/lane_common_brief.txt` | 6 files | Contradict each other on round cap, closing evidence, model |
| Memory | 109 files | ~a dozen stale standing rules still indexed |
| Specs | 349 in `Ortho4XP/docs/specs`, ~37 on seats/pads/levels; spec monolith 295 sections | No live register; 41 files mention "superseded" |

## R2. The rules behind the repeated failed rounds

Round evidence from the master handoff (memory `handoff-20261201-master.md`, lines cited).

**A. Zero-mover and count bars (largest cost).**
- Owner law: 10-19ac (RULINGS:10065, 0.5 m, "based on what's visible from pilot's view"); 10-23d (:10271, < 1 m if no grade violation); 11-16g (:10936); 11-20b (:11060); 11-23h (:11131); 12-05c (:11304).
- Bars written afterwards: `one-seat-mechanism-20261204.md:175` "Airside movers 0 ... --tol 0.01"; `one-seat-b1b-20261204.md:34-35`; `one-seat-b2b-20261204.md:32,38`.
- Rounds lost: lb1 (handoff:271, HECA 64 airside movers, KMCI law-true +65); lb1b near-miss (:282); lb2 (:283, KATL 32 and KMCI 1,463 movers); lb2s2b (:303, KMCI 1,479 movers ≤ 0.04 m); lrjtt4 (:100); ltffj5 (:96).
- `one-seat-s2c-20261205.md:86` finally uses 12-05c; :88 still carries "Law-true total <= control".

**B. Census out of step with the law.** `structures.toml:763 step_exemption_pad_to_pad = true` is read by `verify/steps.py:271`, but `check_grade.STEP_EXEMPTIONS` covers only the `steps` bucket. Rows between one building's own levels were counted in `cross_shape` and `hairline_pair` until 12-04j/l; lb2 missed partly on this. The fix (`same_unit_levels`) exists only on `origin/claude/lb2s2c`. Same pattern earlier: 19c, 19l, 10-15b, 10-27y.

**C. Level rules by example.** 09-09s (2) feet = lowest solid vertices with `elevated_base_m = 0.5`, `foot_samples_max = 4` (`structures.toml:956-957`, `airport/contact.py:838-846`); 12-05a made post bottoms contact but the old rule still ran (lb2s2b). 12-05b read literally made pits the root and walls ladders (lb2s2c S0), giving 12-05d/e/f the same day. S2d adds two shares by example (standing ≥ 5 %, inside < 50 %) that are not owner law.

**D. Many numbers for one idea.** R3 rows 4, 5, 12; R4 row 9. lb1's "tiny-evidence levels" (a 10 m² patch made a level): no single minimum floor size.

**E. Gates count classes the law excepts.** lmmun2 "misses the 12-01e gate" with 105 newly sunk parts, 99 hedges; lfence "66 worse hedges were instrument artefact". Vegetation (12-03d), fences (12-04d), connectors (12-04c) excepted from rigid seating but not from the counts.

**F. The round cap resets.** The one-seat patch half missed at lb1, lb2, lb2s2b and lb2s2c, each followed by a new spec (b1b, b2b, s2c, s2d). The one-miss cap (11-11c) counts per spec, not per objective.

## R3. Conflicts

"Should win" judged against 12-05g and the latest owner words.

| # | Rule A | Rule B | Wins today | Should win |
|---|---|---|---|---|
| 1 | Spec bars: airside movers 0 at 0.01 m; memory `protect-read-airports` (> 0.1 m) | 10-19ac, 10-23d, 11-16g, 11-20b, 11-23h, 12-05c; 12-01e | A in b1b/b2b; B from s2c | B: movers ≤ 0.5 m, no new airside violation |
| 2 | Spec bars: law-true total ≤ control (groundside included) | 09-12y: landside grade laws are targets, never gates (`check_grade.py:12375-12376`) | A | B: airside families only, per site; groundside reported |
| 3 | `step_exemption_pad_to_pad = true` (verify) | `check_grade` counts cross_shape/hairline rows between a unit's own levels | Census counts them on the head | 12-04j/l, one register both instruments read |
| 4 | Group link gap 0.1 m, 1 m walls/roofs/decks (12-02a; `touch_gap_m` 0.1, `structures.toml:1598`) | `footprint_touch_m` 0.5 (17 readers); `rigid_reach_m` 2.0 (9); `piece_reach_m` 2.5; `post_bridge_gap_m` 1.25; `TOUCH_M = 1.0` in `group_seat.py` (lb2s2c); 12-04b "< 0.5 m" | Each stage its own; seated / pad-owning / rigid groups can differ | 12-02a bottom-up view as the only group definition, one value (owner) |
| 5 | A level is > 0.5 m from the next (12-03e; `floor_split_m` 0.5) | `low_level_min_step_m` 3.0 (21 readers); `split_level_rim_step_m` 5.0; `split_tol_m` 0.3 (43 readers); `split_bar_m` 0.5; `LEVEL_DZ` 0.25; 11-16v 1 m/2 m | Old sources and underside reader both run | 12-04k (2): underside reader only; 0.5 m |
| 6 | Feet = lowest vertices; parts based > 0.5 m have none (09-09s (2); `elevated_base_m`, 19 readers) | 12-05a/b: post bottoms and the water line define contact | A in `contact.py` | B |
| 7 | 12-04i: authored y = 0 is the ground line | 10-23b airside foundation floor; 12-05f seat first | 10-23b (lb2s2c `group_seat.py`) | 12-05f; y = 0 only as fallback (review D4) |
| 8 | Pad flat within 1 % (`emit.toml:91 pad_slope_max`) | 11-19o sloped base gets sloped ground (`sloped_pad_rms_m` 0.05, `sloped_max` 0.08; `geom/pad_base_slope.py`) | Old pad path honours 19o; one-seat `group_pads.py` has no sloped case; `underside_levels._flat` drops sloped pieces | Both; one-seat must carry 19o |
| 9 | 12-04b (4): no cut/fill depth limit | 11-25f, 12-01f "within reason"; 12-05g cliffs/plateaus broken | A on one-seat (RJTT 29 ha pad, #2371) | B with a number (review D2) |
| 10 | Each pad takes its own pavement edge level in the airside solve (09-10l, 09-30f) | 12-04b rigid group, pads at z0 + y_k; 12-05g apron flush at every door | Each pad alone; seat takes the held pad with most contact, rest `multi`, left off | 12-05g: a group's airside contacts enter the airside solve together, within 12-05c |
| 11 | 10-13d: a pad moves ≤ 0.5 m for its road (`pad_shift_max_m`) | 12-04b (2): groundside group placed where its pavement reaches it | Both in stage 2 | 12-04b (2) for the seat; 10-13d only for airside-seated pads |
| 12 | Materiality 0.05 m pavement / 0.5 m ground (09-12y; `emit.toml:154-155`) | `materiality.elevation_m` 0.01, `grade` 0.0001; `hard_tol_m` 0.02; `defect_min_excess_m` 0.10; `split_tol_m` 0.3; `FEET_M` 0.05, `GROUP_TOL_M` 0.3, `SEAM_STEP_TOL_M` 0.30 | Bars use 0.01 and 0.0001 | 09-12y for every acceptance bar; small values solver-internal |
| 13 | Round cap "≤ 2 fix iterations per target" (`Ortho4XP/CLAUDE.md:50-51`); "Two-round cap" (`lane_common_brief.txt`); 2 or 3 (memory 10-20, 11-03) | One-miss cap (root CLAUDE.md, 11-11c) | One-miss, per spec | One-miss, per objective |
| 14 | "Real airport builds ONCE as closing test"; five-airport sweep (`Ortho4XP/CLAUDE.md:27-28`, `lane.md`, `lane_common_brief.txt`) | "No closing tile build"; "never the five-airport sweep" (root, 17r) | 17r | 17r, plus a replay-level observer score |
| 15 | Preamble: absolute-zero acceptance, "no sim testing with known issues" (RULINGS:57-59) | 12-01e; Beta 9 "ship if not worse" | B | B; mark preamble superseded |
| 16 | Preamble: feasibility guaranteed, quarantine unauthorized (RULINGS:19-24) | 12-04e: conflicted group not seated, warned | Both | Both (12-04e (3): defect report, not a mode) |
| 17 | S2d E2: whole piece must have nothing beneath | 12-05d: second level where nothing is beneath | E2 | Owner question open (review D3) |
| 18 | "Fable only with owner's approval of that launch" (`lane.md`, memory `agents-run-on-opus`) | 17q | 17q | 17q |
| 19 | "Never extra usage" (memory) | Extra usage authorised through 1.0.610 handover | B | B, dated |
| 20 | Feature freeze until 1.0 | 12-04k (4); owner 12-05 "even if it means a large rewrite" | B | B; one-seat is defect work |
| 21 | `auto_patch/CLAUDE.md:81-82`: `oracle.py` refuses by name | Root CLAUDE.md harness list offers `oracle.py ICAO` | Not run | Remove from root list |

## R4. Incomplete rules

| # | Situation | What exists | Missing |
|---|---|---|---|
| 1 | Floating, buried, shearing (observer items) | `seat_feet_census.py`, `drawn_site.py`, `drawn_gate.py` at named sites | No law family (0/61, 0/41), no gate over every group |
| 2 | One group, two airside contacts < a storey apart that disagree | 12-04e covers > a storey (`group_seat._conflict`) | No rule for 0.05-3 m; second door left off |
| 3 | What witnesses an upper level / cantilever | 12-05d/e/f by example; S2d E1-E5 | No owner number for the shares; no rule for a floor carried by a neighbour group |
| 4 | How big a floor must be to get its own ground | `LEVEL_MIN_M2` 50, `MANY_MIN_M2` 250 hard-coded; `building_pad.min_area_m2` 250; `base_slab_min_m2` 300; `terrain_building_min_area_m2` 25; `terrace.strip_min_m2` 50; `cluster_pad_min_m2` 5,000 | One rule |
| 5 | "Within reason" (12-01f) | `rebake.pad_max_relief_m = 3.0` has no reader | A limit and what counts as a witness |
| 6 | How ground returns to natural terrain | `bank_slope` 0.33; `door_blend_reach_m` 60; `groundside_ramp_max` 0.05 | A number for "gentle"; a gate for cliffs and plateaus |
| 7 | "Where groundside pavement reaches it within grade" (12-04b (2)) | Road caps to 0.20; `ramp_grade` 0.05; `upper_pad_road_grade` 0.2 | Which grade decides the seat |
| 8 | "No new grade violation" (12-05c) | Census counts a row at 0.0001 grade or 0.01 m | Definition: families, excess, sites |
| 9 | Which object classes a bar counts | Exceptions 12-03d, 12-04c/d/g | No instrument applies them |
| 10 | A group crossing the patch or tile edge | #2129 | No rule for pads outside the patch |
| 11 | Sloped/stepped base under one-seat | 11-19o on old path | Not in `group_pads.py` |
| 12 | 12-04e (2) warning visible in build log and app | WARNING lines in `group_seat.py` | No engine event to the app found (not verified end to end) |
| 13 | Which rulings and specs are live | Nothing | Status register; ruling-to-key-to-test index |
| 14 | What "the same problem" is for the round cap | 11-11c | Per-objective count |
| 15 | Lane evidence for the object half | 17r stops lanes at replay; lb1b found object stage reads published zeros 0.15-0.73 m differently | A replay bar comparing patch seat vs object-stage seat for every group |

## R5. Stale rules

**Superseded but unmarked rulings:** 11-16v; 11-19j; 11-18h (1)(4); the "couple of metres" gap in 10-22o and 11-13y; 11-13y (2) with 11-14a/c; 12-04a (1) cut-fill balance; 11-19s's 0.05 m mover bar; 10-23d's 1 m; the preamble's absolute-zero line; the two PROVISIONAL preamble entries dated 08-01 (RULINGS:38, :51).

**One airport's symptom:** review section 5.3 list.

**Law keys with no reader** (word search outside `law/`):
- `[rebake]` 16/30: `cluster_seat_tolerance_m`, `min_delta_m`, `cluster_span_pad_m`, `cluster_residual_pad_m`, `nobake_pad_floor_m`, `pad_max_relief_m`, `a3_guard_max_diameter_m`, `a3_tolerance_m`, `agreement_window_m`, `water_founds_seat`, `one_anchor_one_seat`, `facility_requires_at_grade_coalition`, `structure_seat_threshold_exempt`, `anchor_water_founds_seat`, `flat_site_anchor_datum`, `flat_site_ground_datum` (comments cite 09-05p, 09-08d, 09-08u as if in force).
- `[placement]`: five `base_slab_*` keys. `[building_pad]`: `weld_to_touching_pavement`, `footprint_outside_pad_m`, `in_basin_sits_at_floor`.
- Switched off with code behind them: `placement.airside_floor`, `pad_between_aprons`, `terrain_base_over_ground`, `base_slab_leaves_pads`.

**Mechanisms 12-04k (3) orders removed, still live on the head:** low-level/split-level sources (`low_level_min_step_m`, 21 readers), touch seat, split bar, frame and seat tilt (`seat_tilt_max_deg`, 5 readers incl. `auto_patch/object_stage.py`).

**CLAUDE.md and agent files:** root "Plan of record: zero-airside-plan-20260903.md" (pre-v2); `Ortho4XP/CLAUDE.md:27-28`, `:50-51`; `:56-59` build-time law 60 s/airport, 300 s/tile vs measured 1,567 s (KMCI) and 2,175 s (KATL); `lane.md` model line and closing-build paragraph; `lane_common_brief.txt` two-round cap.

**Memory:** `goal-beta8-minimum-effort`, `two-lanes-quiet-fans` (lifted), `agents-run-on-opus`, `usage-budget-20261116`, `use-full-weekly-usage`, `verify-merged-before-test-app` (partly superseded), `protect-read-airports` (0.1 m vs 12-01e), round caps in `efficiency-rules-20261103` and `lane-operating-rules-20261020`, fourteen superseded handoffs still indexed.

**Specs:** ~37 seat/pad/level specs with no status. Describing mechanisms one-seat removes: `object-reseat-threshold-spec.md`, `per-cluster-object-seating-spec.md`, `split-level-seats-spec.md`, `low-level-pad-spec.md`, `two-level-regions-20261103.md`, `2068-upper-pad-spec.md`, `elevation-level-spec.md`.

## R6. Bars that are contradictory or cannot be met

| Bar | Why | Replace with |
|---|---|---|
| Airside movers 0 at 0.01 m | Contradicts six rulings; solve not order-stable at that size (KMCI ~1,470 movers ≤ 0.04 m) | Movers ≤ 0.5 m; none at a threshold pin |
| Law-true total ≤ control | New pads/levels add boundary rows; groundside rows are targets; rows flip at 0.0001 grade | No new airside violation (R7.2), per site |
| Contact within 0.05 m of pad level everywhere | 0.05 m is the pavement bar | 0.05 m at airside contacts, 0.5 m elsewhere |
| Newly afloat or sunk = 0 over all parts | Counts hedges, fences, connectors | Rigid groups only; excepted classes apart |
| Named witnesses only | Unnamed sites never measured | Every group scored, witnesses a subset |
| Replay only, then drawn gate at integration | Lane passes yet the object stage reads a different seat | Add R4 row 15 seat-agreement bar |
| Absolute zero; no sim read with known issues | Contradicts Beta 9 plan and 12-01e | Not worse than the last read, by the scorecard |
| Auto-patch ≤ 60 s per airport | Measured 26-36 min at large airports | Per-stage budget from the ledger, for 1.0 |
| At most 2 fix iterations per target | Three caps in force | One cap, per objective |

## R7. Proposed consolidated rulebook

### R7.1 First principles

The fifteen in review 5.4, with:
- **1, reworded.** Airside pavement may move up to 0.5 m for a change if no new airside violation results; thresholds stay on their pins. A group's airside contacts are part of the airside solve, so the apron meets every door of one building, not only the largest contact.
- **7, extended.** A level exists where the underside reader finds one of at least the minimum area and > 0.5 m from the next; no other code creates or removes a level.
- **9, kept in the one-seat path.**
- **16, new. A bar measures what the owner ruled.** Change vs the last build (bounded by 1), object-to-drawn-ground distance (observer test), and law rows (airside gated, groundside reported) are kept apart.
- **17, new. One number per idea, in the law table.** No module holds its own tolerance.
- **18, new. Every rule names its law key, its gate and its test;** every exception class applied by every instrument that counts.
- **19, new. A rule stated from one example is provisional** until measured across the registered captures.

### R7.2 Numeric law (one value per idea)

| Idea | Proposed value | Source | Replaces |
|---|---|---|---|
| Visible on pavement | 0.05 m | 09-12y | 0.01, 0.02, 0.10 as acceptance |
| Visible on ground/objects | 0.5 m | 09-12y | 0.3, 1.0 |
| Pavement move allowed from a change | 0.5 m | 12-05c | 0, 0.05, 0.1, 1 m |
| New airside violation | runway/taxi/apron family row with excess > 0.05 m at a site where the control has none | Proposal | Count ≤ control |
| Parts are one group | 0.1 m; 1.0 m walls/roofs/decks | 12-02a | 0.25, 0.5, 1.0, 1.25, 2.0, 2.5 |
| A different level | > 0.5 m | 12-03e | 0.25, 0.3, 1, 2, 3.0, 5.0 |
| A storey | 3.0 m | 12-04e | 2.5, 5.0 |
| Minimum floor area for its own ground | one value from the S0 census on 23 captures | Proposal | 25, 50, 250, 300, 5,000 m² |
| Flat floor | slope ≤ 1 % | 09-05f | — |
| Sloped base | ≤ 8 %, fit within 0.05 m | 11-19o | — |
| Contact | any part bottom, posts included, within 0.05 m of its level | 12-05a/b | `elevated_base_m` 0.5; `contact_epsilon_m` 0.25 |
| Seat conflict | contacts > 3.0 m apart the apron cap cannot join | 12-04e | — |
| Ground move without an independent witness | ≤ one storey | Proposal (review D2) | unlimited (12-04b (4)) |

### R7.3 One bar template for every seating brief

1. Observer score for every rigid group at the round's airports: no group worse than the control by more than the visibility bar; named witnesses improve.
2. Airside: movers ≤ 0.5 m; no new airside violation; thresholds on pins.
3. Seat agreement: patch seat vs object-stage seat per group within 0.05 m (airside contact) or 0.5 m (other).
4. Groundside rows and excepted classes: reported in their own table, never gated.
5. Evidence is replay; integration builds once per touched airport.

## R8. Retire and merge list

- **RULINGS** (append a superseding entry): the unmarked rulings in R5; fold the one-airport list into principle 11 or mark as site findings; add the R7 rulebook as one entry briefs cite.
- **Law tables:** delete the 24 unread keys; delete the four switched-off placement mechanisms with their code; collapse link-gap and level-split keys to R7.2 values; move the one-seat modules' constants (`TOUCH_M`, `READ_MAX`, `MULTI_MIN`, `SAME_M`, `FEET_M`, `LEVEL_DZ`, `LEVEL_MIN_M2`, `MANY_MIN_M2`, `_NARROW_M`, `SKIRT_M`, `STAND_M`, `COHERENT_M`, `MIS_ZEROED_M`) into the table first, the rest by package later.
- **Census:** land `same_unit_levels` with the one-seat merge; one exemption register read by `verify/steps.py` and `check_grade.py`; observer families in `families.toml` and `LAW_FAMILIES`; exception classes in `seat_feet_census.py` and `seat_bars.py`.
- **CLAUDE.md, `lane.md`, `lane_common_brief.txt` (owner's yes):** replace the plan of record; remove closing-build, five-airport and two-iteration lines from `Ortho4XP/CLAUDE.md` and `lane.md`; one round cap per objective; fix the model line; drop `oracle.py` from the root harness list; restate the build-time law.
- **Memory (owner's yes):** remove or merge the R5 entries.
- **Specs:** status register; mark the seven in R5 superseded; amend b1b, b2b, s2c bars to R7.3.

Fit: the bar template, 12-05c wording, census exemption and exception classes are small and should land with S2d for Beta 9. Key deletions and constant moves are Beta 10 cleanup. Observer families and seat-agreement bar = the review's V0 scorecard (1-2 lane-rounds).

## R9. Owner decisions this audit adds

1. Adopt the R7.3 bar template for all seating work, replacing "0 movers" and "count ≤ control". Rec: yes.
2. Define a new airside violation as in R7.2. Rec: yes.
3. One link-gap rule (12-02a's 0.1 m / 1 m) and one minimum floor area measured from the captures. Rec: yes.
4. Count the round cap per objective; after two misses on one objective, an architecture review rather than another spec. Rec: yes.
5. May the apron move up to 0.5 m to meet a building's second airside contact (R3 row 10)? Rec: yes (12-05c + 12-05g).
6. Permission to edit the CLAUDE.md files, lane agent files and memory per R8. Owner's own yes.

## R10. Corrections to the review, and not verified

**Corrections.** Review 5.2 said 11-19o is "not implemented": it is implemented on the old pad path (`geom/pad_base_slope.py`); missing on the one-seat path. 12-04e's conflict test is implemented on `origin/claude/lb2s2c` (`group_seat._conflict`).

**Not verified.** Unread-key list is a word search (whole-table readers would not show; `law/model.py` not traced). `law/design_schema.py` not read line by line. The 560 constants count is by name. 61 vs 41 family difference vs harness twins not checked. 12-04e app-warning path searched on lb2s2c only. Round outcomes as the handoff records them. R7.2 "Proposal" numbers are the scout's, not owner law. Rulings before 2026-10 sampled by keyword.

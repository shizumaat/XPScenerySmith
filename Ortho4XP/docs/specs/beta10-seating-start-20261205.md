# Beta 10 start: building seating and grading redesign (parked 2026-12-05)

Owner 2026-12-05T14:31Z: release Beta 9 today from the merged code; "make beta 10 all about implementing this new building seating and grading design starting on monday when usage resets". This note is the starting point for that work. Nothing below is in Beta 9.

## Read first

1. `Ortho4XP/docs/specs/seating-architecture-review-20261205.md` — target architecture (one group record; every group seated in the solve before the terrain mesh; object stage only writes; observer scorecard O1-O9), item-by-item failures, migration steps V0, G1-G5, W, P, T, R.
2. `Ortho4XP/docs/specs/seating-rules-audit-20261205.md` — conflicts, stale rules, unachievable bars, R7 rulebook, R7.3 bar template.
3. RULINGS 2026-12-04a..l and 2026-12-05a..g (`Ortho4XP/docs/RULINGS.md`), especially 12-05g (the observer test).
4. Owner clarification 2026-12-05T14:24Z: the airside solve stays as is (routes from thresholds give feasible bands for airside-touching buildings; the full pavement solve narrows them; only then is the building's height known). "Seat before the ground" means before the groundside solve and terrain mesh, never before the airside solve. The height the solve decides is final; the object stage decides nothing.
5. Owner 2026-12-05T14:16-14:31Z: the core rewrite (V0 + G1-G4) is one release (Beta 10), not split across releases; no stopgap interim that keeps a dying mechanism alive.

## Owner decisions still open (asked 2026-12-05 ~06:30Z and ~07:00Z; ask again Monday)

Review section 8: (1) observer scorecard is the gate; (2) ground move without an independent witness capped at one storey; (3) upper floors with nothing beneath need a second witness, else ground left and listed; (4) LDSP-type airside wall bottoms seat the group; (5) [superseded by the one-release decision above]; (6) adopt the 15 principles + one touching gap.
Audit R9: (1) R7.3 bar template; (2) new-airside-violation definition; (3) one link gap + one minimum floor area from the 23 captures; (4) miss cap per objective; (5) apron moves up to 0.5 m to meet a second airside contact; (6) permission to edit CLAUDE.md files, lane agent files and memory per audit R8.
S2d owner questions: (Q1) per-piece vs per-cell "nothing beneath" for upper levels; (Q2) bare raised slab = roof (rec yes).

## Parked branches (all pushed; none merged; base = integration branch at 0b7e41c65 code)

| Branch | Head | What it holds | Status |
|---|---|---|---|
| `claude/la0` -> merged | 530bf530f | `tools/seat_feet_census.py --rigidity` (A0 census) | merged to integration (in Beta 9 tree, tool only) |
| `claude/la1` | 98b730471 | A1: one zero per group in the object stage; connector rules 12-04g/h (`connector_track.py`), 14 rigid pieces | delivered all bars on replay |
| `claude/la2` | 801a04663 | A2: on la1; old object-side seat holds deleted (-502 net, plans identical at 13 airports) | delivered |
| `claude/lb1` | 230b7c00a | B1 + B1b: `constraints/group_seat.py`, `group_pads`, `group_floor`, `group_routing`; airside movers 0, R6 warning never fired | delivered (near-miss on law-true counts; see audit R2 A) |
| `claude/lb2` | c6bb58f11 | B2 round 1: `underside_slices.py` | missed; superseded by lb2b |
| `claude/lb2b` | 0cb39cd8a | stage 0 (d654d94e0) + S1: flat-floor reader, slices via `level_cut`, 12-04i ground line, 12-04j/l census same-unit exemption | delivered |
| `claude/lb2s2` | ad1d3fdfe | S2: 9 old lower-level writers removed (-3,771 lines); upper writers kept | stopped at design point |
| `claude/lb2s2b` | 6afc967c4 | S2b: slices follow group footprint (Q1); `seat_bars` console pin | 5/6 airports pass; LDSP fail |
| `claude/lb2s2c` | 0ede515e3 | S2c: water-line layers (`geom/water_line.py`), sweep (census only), roof rule 12-05e | missed at S0 |
| `claude/lb2s2d` | 02ae91855 | S2d WIP: seat-first reader (`pad_read`, `pad_levels`, `water_law`), E2 switch, census `--water`; 18 twins | paused at owner's request; S0 6/8 witnesses exact (PHLI +4.01 vs +4.09; LDSP root) |

Worktrees kept: `lb2s2d` (paused lane), `lgovrun2` (claude/lb1), `lwall0c` (claude/la2). Take them down before Monday if the lane cap needs room.

## Specs (chain, newest last)

`one-seat-mechanism-20261204.md`, `one-seat-b1b-20261204.md`, `one-seat-b2b-20261204.md`, `one-seat-s2c-20261205.md`, `one-seat-s2d-20261205.md` (all under `Ortho4XP/docs/specs/`). Bars in b1b/b2b/s2c use "airside movers 0" and "law-true total <= control": per the rules audit these are the main cause of failed rounds; replace with the R7.3 template before reuse.

## Frames (evidence, `/Users/noah/XPTerrainBuilderData/.harness/frames/`)

`lb1/cap` (captures, all six evidence airports), `lb1b/{ctl2,arm4}`, `lb2b/{ctl,final,s2,s2b,s2c,s2d}`, `lb2b/scripts/{rep.sh,six.sh}` (replay recipe). PHLI section picture + scripts: master scratchpad `phli/` (copy to frames if needed; scratchpad may be cleared).

## Evidence airports and witnesses

Six evidence airports: KATL KMCI CYYZ PHLI LDSP HECA (+ EGLL). Witness buildings: PHLI g28159 building11 (terrace +4.09); HECA g32917 building127; HECA g52161 building5 (-0.99); KATL g124446 building28 Terminal F (-11.0, -8); KMCI g16634 building16 (basement -7.59, seat 310.29); KMCI g30217 building28 (garage levels -8.21/-3.45/-1.99/-1.09); CYYZ g6548 building19; LDSP g2500 building1 (-2.89; airside walls at +2.97).

## Beta 9 known issues this work must fix

#2383 KATL Terminal F / garage decks; KMCI garage deck objects ~+5 m over lower levels; #2380 CYYZ T1 pieces and jetway connectors; #2381 HECA terminal pieces and rail; #2385 LDSP seated high; OMDB concourse piece; plus the review's gap table (section 6).

## Suggested Monday order (review 7.1, as one release)

1. Owner answers to the open decisions above; record RULINGS; adopt R7.3 bars; fix the contradicting CLAUDE.md/lane files if permitted.
2. V0 observer scorecard (one Opus medium round) so every later round is measured on what the owner judges.
3. G1 group record + contact map (fold S2d's reader and the la1/la2 + lb chain where they fit), G2 every group's zero published in the solve, G3 pads from group levels, G4 object stage becomes a writer (delete the per-piece chain) — spec first (Fable, architecture), then Opus high rounds, miss cap per objective.
4. Integration builds at the evidence airports + 10 signed-off airports, scorecard no worse, owner fly-over, Beta 10.

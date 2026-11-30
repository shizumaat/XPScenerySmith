# Narrower step code keys (2026-11-30, scout design; owner OK for the design pass)

Prototypes: `/Users/noah/XPTerrainBuilderData/.harness/findings/step-keys-20261130/` (sym.py ...).
Measured over the 19 app builds 1.0.565-601 ("pairs") and 5 days of app logs.

## Facts
- Import closures: vector 1071 modules (868 v2), mesh 1087, masks 1098; all 19 pairs move every key.
  All import cuts: 451 / 392 / 205 modules, still 18 of 19 pairs.
- Step time, 5 days: vector 34,482 s (88 %), mesh 2,349 s, masks 2,230 s; airports 29,473 airport-seconds.
  86 patch rebuilds for `o4_code` alone. 5 of 6 compared patches were rebuilt byte-identical (small sample).
- Symbol-level key (AST of reached symbols) + hand-offs: vector 17, mesh 15 (10 with a neutral list), masks 12 (8).
- The cascade stop (`_handed_on`) works; it is defeated only because the mesh and masks code keys move too.

## Defects found
- `tile_rebuild_pending._mesh_matches` compares `id:hash` rows with bare ids: the debt never clears with a terrain-cut record.
- `O4_Step_Reuse._scenery_packs_state` hashes every pack; key only enabled packs with an airport/DSF on the tile or its
  neighbours, or a `library.txt`, minus our own packs.
- `*.patch.osm.axes.json` (`O4_Vector_Map`) is read by vector but named by no key or output row.
- `O4_DDS_Cache` frozen fallback keys the whole tree; key `_ENCODER_MODULES`.
- `provenance_code` keys the key tables themselves and `O4_Version`: any list edit moves every patch.
- A stop before the DSF restores the packs; pack DSFs are mesh output rows, so the mesh reruns: move that check to the
  object stage (`object_stage_stale`).

## Plan
1. The defects above (+120 lines).
2. Leaves for the import edges + a mesh sidecar (grid size, inset boxes, coastline) (+350/-250); prerequisite of 3.
3. Symbol digest S for mesh and masks, twins: S inside the import closure; executed symbols of a synthetic build inside
   S; mutation (reached edit moves it, comment does not); mesh and masks open no undeclared file. ~950-1,420 s per 5 days.
   Switch back: `O4_STEP_CODE_IMPORTS=1`.
4. MEASURE E (executed-code key, `sys.monitoring` PY_START) before building it: trace hook in build_airport.py, TNCS + one
   large airport, replayed over the 19 pairs.
5. E for patches only if 4 shows <= 50 % of pairs move (ceiling ~20,800 airport-seconds per 5 days).
6. Patch-first vector decision (reuse the rest of vector when the patch content is identical).
1-3 land together (one invalidation). `iterate` mode is never reused. Library and portable keys never use E.
Neutral list: owner decision; every row needs a reason and a twin.

# GEML: the ground behind a tunnel mouth and inside a runway-end wall (#2348)

RULED 2026-11-30h (owner 20:28Z / 20:30Z / 21:31Z). Parts 1 (strip over the
bore, `claude/lgemlm`), 2 (floor from the mouth) and 3 (weld, perimeter road)
are built (`claude/lgemlm2`). Part 4 (the pack walls round runway 33) is NOT.
Heights are metres MSL, read on the replayed solved surface; pack zero of
`GEML_Misc2.obj` is 54.00, flat.

## 1. The strip over the bore

`planar/pinned_span` (2026-11-20o, ELLX) made every bore whose two mouths ONE
resource pins a bridge over an open cut, with no reading of the bridge. Now the
pack's solids, whichever placements carry them, must stand over half the span:
ELLX 0.90 (kept), GEML 0.02 / 0.08, NZWN 0.10, LOWS 0.02 (cover 3-7 m over both
roads).

ATTRIBUTED (the `strip_transverse` rows 20 -> 35 of part 1 alone): all 15 were
real slopes. 3 more stood at mouth -319@1 (19 there, its kerb 2.4 m low: part 3's
weld). 12 stood along the strip's east edge, 35.2813,-2.9566 to 35.2848,-2.9594,
0.3-1.4 m under the survey and up to 450 m from either bore: the open cut had
severed perimeter road -386; uncut it is ONE groundside body, and the solve's
datum of such a body is one plane through all of it (`design_assemble` 9, weight
1 against the road profile's 3), which on a road that also wraps the runway 33
end 7-13 m lower sagged the kerb the strip shares. A road that climbs over a
hung mouth takes no body plane (part 3). Rows now 6, each where the installed
build has one, 1.3-1.9 m over 42-50 m (3 road -386 at the runway 33 end).

## 2. The floor is the foot of the face (`airport/hung_face`)

Of an entrance face whose top hangs more than `cover_flush_m` under its
object's zero, on a bore the pack does not deck (part 1's reading):

* HEADWALL: the near-vertical faces crossing the bore within the face reach,
  the chain of full-height stations of one plane at the bore line;
* FOOT: its lowest point (never a wing's, never the survey at the mapped end);
  20e's survey arm reads the road IN FRONT of the face, over the face reach;
* OPENING: the widest gap between its foot's vertices (an arch drawn closed
  has no gap in the wall). Where the mapped road runs beside it (-319@0: 0.4 m
  off the jamb) the ramp spans both at the face and runs on about the road;
* the mouth stands at the headwall's front, read jamb to jamb.

## 3. The ground behind is the face's back

* BACK PLATES: the near-level solid plates the reach touches (and those sharing
  a corner with them), their top within `retaining_parapet_m` of the headwall's,
  no steeper than `ramp_max_grade` (a wing's bank is never one);
* LEVEL PIECE (`mouth_back:<tunnel>`, SKIRT role): their plan, clear of the
  ramp's wall stand-off and of airside pavement; every vertex not on pavement
  pinned on the plates (`constraints/mouth_back.back_pins`);
* STRIP ROWS: every strip / road vertex in the plates' reach along the bore
  stands at most `split_tol_m` under the straight line from the pavement's edge
  to the plates' edge (the ground follows; pavement and back never move);
* ROAD: where a road shares the piece, its ramp target is the plates' level less
  10 % per metre away from them, its body plane withdrawn;
* MOUTH STRIP (`planar/mouth_strip`): the zones' stand-off gap along that road
  is graded ground sharing both sides' vertices; roads and zones within 15 m
  carry a vertex every 5 m.

Sections down the middle of each opening (runway edge / half way / 10 m behind
the back / at the back / under the top | floor at the face, 5 m out):

| mouth | installed | strip only | now | pack: back, leg foot |
|---|---|---|---|---|
| -319@0 | 47.0 46.7 46.0 45.9 44.8, 41.1 37.7 | 47.0 46.1 45.6 45.7 45.9, 41.1 37.7 | 47.0 47.1 47.3 47.5 47.5, 39.5 39.5 | 47.5, 39.5 |
| -319@1 | 47.0 47.0 46.3 42.8 42.8, 42.7 42.6 | 47.0 45.5 44.6 42.8 42.8, 42.7 42.6 | 47.0 47.0 47.2 47.5 47.5, 41.0 41.0 | 47.5, 41.0 |
| -32@0 | 40.1 38.8 37.6 36.1 36.0, 33.0 32.8 | 40.1 38.4 38.4 36.4 36.0, 33.0 32.8 | 40.1 39.7 39.6 39.9 40.0, 27.8 27.8 | 39.9, 27.8 |
| -32@1 | 40.1 39.9 39.9 40.3 40.2, 37.0 37.0 | 40.1 40.1 40.4 39.8 40.3, 37.0 37.0 | 40.1 40.4 42.0 42.1 42.6, 35.0 35.2 | 42.1, 35.0 |

Lowest ground between runway edge and back, against the lower of the two:
-0.26 / -0.21 / -0.26 / -0.02 m (installed -1.09 / -4.19 / -3.77 / -0.24).
Perimeter road: 10.0 % at most on every side of every mouth (10.2 % on -1274
south of -32@0, where the pack's own wall coping falls 14 %).

## Consumer census (RULINGS 2026-08-30l)

| reader | reads | with a hung mouth |
|---|---|---|
| `planar/structures` mouth, half, ramp ring | `opening_xy`, `face_plan` | jambs, headwall front; `beside` where the road runs outside |
| `planar/structures` cap / crest | DEM at the cap | the plates' level there (`mouth_dem`), never the approach's crest cap |
| `planar/entrance_skirt` | `face_plan`, `face_top_z` | `mouth_back`: plates only, no band, no bank |
| `constraints/entrance_skirt` | `Tunnel.entrance_skirt` | `back_pins` per vertex |
| `constraints/structures` rim pins | void ring | the pins are senior on shared vertices; the rest keeps the DEM |
| `constraints/airside_top` | `top_plan` | unset: the author's seat stands |
| `pipeline/rebake_inputs` seat | `portal_seat` | zero = floor - foot = the author's zero (54.00), unmoved |
| `airport/entrance_shade`, `wall_reseat` | pins | unchanged (`wall_reseat` False) |
| `constraints/road_ramp` | `road_ramp_z` | target and ceiling raised to the climb; none where a strip row governs |
| `planar/overlay` zones | skirt cells | the zone stops at the piece and shares its edge |
| zone / strip census (`adjacent_ground:` refs) | `adjacent_ground:mouth:` | a zone piece with no class (as a wall slope's) |
| `solve/design_assemble` 9 | groundside bodies | no plane on a body over a level piece |

## 4. The walls round runway 33 (NOT built)

West part, 35.27421,-2.95276 to 35.27306,-2.95180: outer face, plate 5.6 m wide
at 40.3 -> 39.6 over 52 m, then 5.4 % and 37 % down, parapet 0.6 m over it; road -386
runs along the plate. East part: mouth -32@0's own (its level 60 m are part 3's
back; south of it 14 % down to 31.3). MEASURED (both parts admitted to
`wall_class` by hand, the walls' own machinery as it stands):

* the fill stands at the wall's TOP (the parapet, 40.9): 0.6 m through the
  plate the author drew; 16l's 1 m parapet names neither (the plate is 0.6 under);
* the wall slope stands off the road (a cell's level is its own law): the road
  is cut back to 2 m of its width at 36.5 beside a fill at 40.6;
* the zone beside it stays at 36.4-38.9 (nothing ties it to a wall 103 m out);
* rows +35 `adjacent_ground_step`, +149 `strip_seam_tear`.
* admission: `one` (a part of a 47-part scene) and width (5.93 m against 0.5 x
  11.7 m) both refuse it; relaxing either opens the class at every scene-hung
  part of every pack (#1139: 73 HECA, 32 EDDF, 22 KLAX building parts).

Proposed: a wall part whose TOP IS A BACK (part 3's reading: near-level plates
a wall's height over its foot, joined to a near-vertical face along their outer
edge) states its ground by those plates, not its parapet: the level piece, the
strip rows and the road's climb of part 3, with the wall slope's LOWER band
(`foot_profile`) outside the face. Witness of level: the plates within
`retaining_parapet_m` of the nearest airside pavement's level.

## Bars

Runway edge to the face's rear edge: no point lower than the lower of the two by
more than 0.3 m; ground at the back within 0.3 m of its top edge; floor within
0.3 m of the jambs' foot (all met, replay). The tile build reads the drawn gate.

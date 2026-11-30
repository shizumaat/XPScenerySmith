# GEML: the ground behind a tunnel mouth and inside a runway-end wall (#2348)

Owner 2026-11-30T20:28Z / 20:30Z. Part A is built on `claude/lgemlm`. Parts
B to D are NOT built: they read pack objects in a way no rule states yet and
they reach airports the owner has read (EGLL, ELLX, LFMN carry the same class of
mouth). Heights are metres MSL. Pack zero of `GEML_Misc2.obj` is 54.00, flat.

## A. The strip over the bore (built)

`planar/pinned_span` (2026-11-20o, ELLX) made every bore whose two mouths ONE
resource pins a bridge over an open cut, with no reading of the bridge. GEML
exports both mouths of both bores as one scene, so a 147 m x 36 m and a
230 m x 18 m strip of runway 15/33's zones 1-2 and road -386 were cut open.
Now the pack's solids, whichever placements carry them, must stand over half the
span: ELLX 0.90 (kept), GEML 0.02 / 0.08, NZWN 0.10 and LOWS 0.02 (cover 3-7 m
over both roads; the same cut was open there since 2026-11-20).
The mesh in those open strips had no terrain posts: it ran as one sheet from
the runway edge to the mouth cap, 5 m under the DEM.

## B. The floor at the mouth is the FOOT OF THE FACE

`trench_objects.mouth_portals`, the 20e (#2194) arm: it takes the survey AT THE
MAPPED END as the road. A mapped end stands 0-6 m behind the face, on the
interpolated slope between cover and road.

| mouth | leg foot of the face | survey in front | our floor | face buried |
|---|---|---|---|---|
| -319@0 | 39.50 | 39.5-40.3 | 37.56 (wing tip) | -1.94 (a gap under the face) |
| -319@1 | 41.00 | 40.2-41.0 | 42.83 (mapped end) | 1.83 |
| -32@0 | 27.80 | 25.9-26.9 | 33.05 (mapped end) | 5.25 |
| -32@1 | 35.00 | 33.9-35.2 | 37.01 (mapped end) | 2.01 |

Rule proposed: the floor is the foot of the opening's jambs (not the wings'
lowest vertex, not the survey at the mapped end); the 20e survey arm reads the
road in front of the face, within `2 x bore_end_tolerance_m` out along the bore.

## C. The ground behind the face is the face's top, at the author's level

2026-11-06c (3)/(5) grades the ground to a face's top only where the top is
flush with the OBJECT'S ZERO (`abs(top) <= cover_flush_m`). A face of a scene
hung from one datum (top 6.5-13.5 m under its zero) states no top, so no skirt,
no front and the rim crest is the DEM. Proposed, for a walled face whose top
hangs more than `cover_flush_m` under its zero and whose object does not deck
the bore (A's reading):

1. top = zero + the face's LEVEL plate (both ends of its triangles in one bin:
   never the wings' slopes); the seat is untouched;
2. the mouth stands at the face's front (`face_front_mouth`), read across the
   jambs only (-319@0's opening reads 23.6 m wing to wing against a 10.1 m arch);
3. the skirt is the ground BEHIND the face only, the wings' own slope beside it;
4. the runway's zone runs to the skirt's rear edge.

Ground along the bore, runway edge / half way / 10 m behind the mapped end / in
front of the face; "B+C" is a replay arm with the four floors and tops set by
hand (not code, skirt all round):

| mouth | installed mesh | A (built) | A + B + C arm | pack: back, leg foot |
|---|---|---|---|---|
| -319@0 | 47.0 / 43.2 / 41.6 / 37.6 | 47.0 / 46.0 / 45.5 / 37.6 | 47.0 / 46.7 / 47.5 / 39.5 | 47.5, 39.5 |
| -319@1 | 47.0 / 43.1 / 41.7 / 42.7 | 47.0 / 45.6 / 44.6 / 42.7 | 47.0 / 46.9 / 47.2 / 41.0 | 47.5, 41.0 |
| -32@0 | 40.1 / 40.1 / 36.5 / 32.6 | 40.1 / 40.1 / 36.4 / 32.6 | 40.1 / 40.1 / 39.9 / 27.6 | 40.0, 27.8 |
| -32@1 | 40.1 / 39.9 / 37.5 / 37.0 | 40.1 / 40.2 / 40.2 / 37.0 | 40.1 / 40.1 / 42.3 / 35.2 | 42.0-42.5, 35.0 |

A leaves -319@1's strip 2.4 m low at the road: its kerb is the rim of a cut that
stands 6 m BEHIND the face, pinned at the DEM of that slope (43.7-44.3); C moves it.
It also shows why 3 is needed (a level skirt in front of the wings buries them)
and that the road is cut (the question below).

Consumers of `face_plan` / `face_top_z` / `top_plan`: `planar/structures` 643 /
645 / 1721, `planar/entrance_skirt` 174-362, `constraints/entrance_skirt`,
`constraints/airside_top` (leave `top_plan` unset: the author's seat stands),
`structure_mouth` 801 (the S4 note), `pipeline/rebake_inputs`.

## D. The wall at runway 33 is the edge of the level ground

Pack object: `Objects/GEML_Misc2.obj`, two of its parts. West: 35.27421,
-2.95276 to 35.27306, -2.95180, 160 m, top 40.9 -> 26.1 stepping down with the
hill (40.3-40.9 for its first 90 m), 103 m from the centreline. East: 35.27523,
-2.95132 to 35.27409, -2.95047 (it carries mouth -32@0), top 40.7-39.6, then
down to 31.3. Runway end 40.0: the walls retain ground at runway level.
Drawn at 35.27400, -2.95258: 40.0 (40 m off), 39.3 (60 m), 35.1 (97 m),
33.7 at the wall: 7.2 m under its top. `wall_class` admits neither: its sunk
witnesses read an object that IS one wall (`len(m.parts) == 1`); these are parts
of a 47-part scene hung from one datum. Proposed: the sunk-wall witness read per
PART, seat + part top against the runway end's level, retained height = top less
the ground in front (2026-11-09a (14)); then 16d / 16l / 25b (5) apply as they
stand: zone and road run level to the wall line, drop on its outer side.

## Question for the owner

The airport perimeter road runs between the runway and the mouths, across the
top of each mouth. The pack's mouths stand 0.5-2 m higher than the runway edge
there (-32 west: top 42.3, runway 41.0). May the perimeter road climb over the
mouth's top with the ground (recommended), or must it stay where the survey has
it, leaving the mouth standing 2-3 m proud of the road behind it?

## Bars

Runway edge to the face's rear edge: no point lower than the lower of the two by
more than 0.3 m, at the four mouths; ground in front of the face within 0.3 m of
its jambs' foot; the west and east wall: ground 1.0 +/- 0.3 m under the top for
its level stretch. KEGE, BIKF, OMDB, LGAV, KATL carry no such mouth. Measured
movers first at EGLL, ELLX, LFMN, LEMG, EFHK, GCLA.

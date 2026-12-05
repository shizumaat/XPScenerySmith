# Lidar shoreline: where 1 m-class elevation exists, it defines the water edge (#2328)

Lane `llidarcoast`, 2026-11-29. Owner 2026-11-29T18:15Z: "Where we have
1m data, I think it should trump osm coastline in determining the actual
water edge as it would be more accurate right? OSM is not that fine."
Builds on `coastline-band-mesh-detail-spec.md` (lcoastmesh), whose
measurements motivate it: lidar sea edge vs OSM coast at Kilauea p5
-19.9 / p50 -4.0 / p95 +12.0 m, Saba p95 +27.1 m; the lidar height ON the
OSM line p95 28-33 m (the OSM line runs up cliffs).

## 1. Consumer census (RULINGS 2026-08-30l): every pass reading the OSM coastline / SEA-LAND partition

There are exactly TWO readers of the coastline ways that feed the
partition, and both apply the #1354 vetting
(`O4_Coastline_Vetting.vet_coastline`) right after
`OSM_to_MultiLineString`; every other consumer reads one of them.

| # | Consumer (module) | Reads | Role | After this change |
|---|---|---|---|---|
| R1 | `include_sea` (O4_Vector_Map) | coastline ways (downloads when absent) | **mesh constrained segments** (`encode_MultiLineString`, "SEA"), sea seeds, seawalls | reads the derived line |
| R2 | `cached_coastline_multilinestring` (O4_Vector_Map) | coastline cache, never downloads | the cache reader behind rows 4-10 | reads the derived line |
| 1 | `sea_area_from_coastline` (O4_Vector_Map) | a line from R1/R2 | the tree's ONE SEA polygonisation | unchanged (its input changed) |
| 2 | `sea_seed_areas`, `withhold_highland_seeds`, `sea_seed_points` | sea area from R1 | **sea seeds** (Triangle4XP SEA attribute) | follow R1 |
| 3 | `insert_seawalls`, `coastline_wall_admission` | sea area from R1, patch pavement | seawall at pavement/sea | follow R1 (airports included, 3.4) |
| 4 | `cached_tile_water`, `cached_masked_water`, `cached_tile_land_area` | R2 | v2 water witness, imagery plan, R21 land continuity | follow R2 (memo cleared) |
| 5 | `cached_constrained_shore` | R2 | **§39 shore witness** (hairline pre-flight, v2 frame) | follows R2 = the segments R1 constrains |
| 6 | `dem_production` water witness / shore lines (auto_patch_v2) | rows 4, 5 | airport frame | follow R2 (airports included, 3.4); the product keys the patch's `o4_dem` fingerprint |
| 7 | `flat_site_mode`, `terrain_cut_stage` (auto_patch) | row 4 | flat-site water cut, land continuity | follow R2 |
| 8 | `_tile_sea_wkt` -> `O4_Layer_Shore_Fill` (O4_Elevation_Level) | R2 | **coastline band bake**: OSM-sea cells at 0 m, land holes filled | follows R2 (memo cleared) |
| 9 | `O4_World_Drape_Water` | R2 | world drape water | follows R2 |
| 10 | `O4_Sea_Leak_Guard._coastline_sea` | R2 | post-mesh guard: SEA triangles inside the sea | follows R2 = the line R1 encoded |
| 11 | `O4_Mask_Utils.record_water_tris` -> water masks (depth-graded, RULINGS 2026-11-24c/g/j) | mesh SEA triangles | **water masks** | follow the mesh (R1) |
| 12 | DSF sea / "the mesh owns the water" (O4_DSF_Utils) | mesh triangles | DSF water | follows the mesh |
| 13 | cliff faces overlay (#2096) | steep mesh triangles | overlay | follows the mesh |
| 14 | `ensure_coastline_band` cell selection (O4_Elevation_Level) | coastline ways, own reader | which 0.1 deg cells to fetch | **stays OSM**: the product is derived FROM the band (no cycle) |
| 15 | `O4_Bathymetry_Band._band_geometry` / `_vetted` | coastline ways, own reader | bathymetry cell selection, "is coastal" | **stays OSM** (selection, not partition) |
| 16 | `tools/seawall_admission.py` | coastline | offline tool | untouched |

## 2. The derivation site

ONE product, `O4_Lidar_Shoreline`, computed once per build in DEM prep
right after the coastline band is ensured
(`load_airports_and_prepare_dem`, where `dico_airports` is in hand) and
written to `<build_dir>/lidar_shoreline.json`; R1 and R2 apply it to the
vetted OSM line (`apply_lidar_shoreline`), so rows 1-13 read it and
nothing is trimmed per consumer.  A user custom coastline is never
touched, and a tile not in coastline mode (or whose band VRT changed
since the product was written) reads OSM.

The product is two tile-relative polygons, `to_sea` and `to_land`: the
ground where the lidar contradicts OSM.  The derived sea is
`(sea_osm ∪ to_sea) − to_land`, re-expressed as a coastline
MultiLineString in OSM's convention (land on the left; island rings CCW,
interior seas CW; open lines ending on the tile frame) so
`sea_area_from_coastline` rebuilds exactly that sea.

## 3. The rule (per answered band cell at <= 2 m)

Each cell raster is read decimated (nearest) to a posting P = 2 m.

1. **Lidar land** = valid and z > 0 m (the band's own vertical datum;
   the lidar's sea is its nodata edge, read directly).  **Lidar sea
   candidates** = nodata or z <= 0 m.
2. **Reach.** Only ground within S = 60 m of the OSM coastline AND within
   S of valid lidar data may change (p5..p95 offset -20..+27 m; 3.8 %
   beyond 30 m).  Beyond the reach OSM stands.
3. **Connectivity.** A candidate turns to sea only in a component
   (inside the reach) that touches OSM sea: a land nodata hole (Saba:
   199,474) is never sea; a harbour/pier gap whose 0 m is noisy turns
   only where open to the sea.  A lidar-land component inside OSM sea
   smaller than 400 m² (rock, pier deck, boat return) is not land.
4. **Airports included** (owner 2026-11-29T18:46Z: "anywhere we are
   using 1m lidar at a shoreline"; the first cut kept OSM inside the
   aerodrome boxes + 300 m, removed by lane llidarcoast2).  The patch,
   its seawall and its §39 witness still see ONE coastline, because they
   read it after the product exists: `ensure_lidar_shoreline` runs in
   `load_airports_and_prepare_dem` before it returns, every patch runs
   after (`include_airports` -> `run_auto_patch_generation`), and the one
   step before it, `derive_auto_patch_selection`, reads no coast -- on a
   first build too.  `product_identity` (sha256 of the product geometry,
   no row without a product) is a row of `provenance.dem_fingerprint`, so
   a moved shore rebuilds the tile's patches and a re-derivation with the
   same geometry keeps them.
5. **Polygonise, simplify.** `to_sea` / `to_land` are polygonised (GDAL),
   simplified to 2.0 m (the posting) and parts below 4 P² dropped.
   **Surface models set no shore** (RULINGS 2026-11-30a, product v3): a
   cell whose provider's definition declares `surface_model_building_masking`
   or `stereo_surface_model` is skipped before it is read, in both
   directions; its heights still serve the band.  The provider is read
   from the cell's file name (`cell_CC_RR_<code>_...`, longest code); a
   cell no registered provider claims is skipped too.  A band of only such
   cells writes no product: OSM stands.  Cells are judged one by one, so a
   bare-earth neighbour sets the shore up to the cell edge.
6. **Seam.** Ground outside the answered <= 2 m cells and beyond the
   reach keeps OSM; the union jogs along the reach edge by the local
   offset (p50 4 m).

Datum: the band's providers serve orthometric heights (NAVD88 / local
MSL); 0 m is mean sea level, 0.3-1 m below mean high water (OSM's
intent): on a beach the line runs a few metres seaward of MHW, on a
cliff it coincides.  Recorded, not corrected.

## 4. Not done here (recorded)

- The bathymetry band's own 0 m contour (DSF sea-floor rasters) is not
  reconciled to the new line.
- Band cells at 5 / 10 m are not used (the owner's "1 m data").
- A lidar survey that stops ALONG the shore (land beyond it nodata) can
  read up to S x S of land as sea at its lateral end (no survey-extent
  layer exists to tell the two nodata apart).
- Approach rings' shore (lcoastmesh section 6) unchanged.

## 5. Measured (offline, real data: +22-160's 14 cached 1 m USGS3DEP band cells, the cached OSM coastline; no tile build)

Instrument (scratch, not promoted): `ensure_lidar_shoreline` on a tile
stub (no `dico_airports`, so no airport box was kept), then both lines
sampled every 2 m within 1.5 km of the Kilauea Point lighthouse
(22.23173, -159.40188), at points within 30 m of valid lidar, against the
distance to the 1 m lidar's land edge (+ = on lidar land).

| Quantity | OSM | Derived, simplify 1 m | Derived, simplify 2 m (shipped) |
|---|---|---|---|
| offset to the lidar edge, abs p50 / p95 / max | 5.8 / 15.7 / 29.7 m | 1.0 / 12.0 / 28.3 m | 1.4 / 13.5 / 29.7 m |
| signed p5 / p50 / p95 | -14.8 / -1.4 / +11.4 m | -10.8 / -1.0 / +9.2 m | -13.1 / 0.0 / +10.0 m |
| share beyond 10 m | 25.0 % | 10.2 % | 14.8 % |
| coastline nodes (whole tile) | 3,386 | 51,324 | 13,864 |
| to_sea / to_land (whole tile) | — | 322,021 / 543,203 m² | 321,963 / 542,219 m² |
| derive time, peak memory | — | 14.4 s, 2.7 GB | 14.4 s |

The residual p95 is the seam (the line runs along the reach edge where
lidar and OSM meet) and the five band cells east of lon -159.4 that the
11-29 USGS outage left without data (OSM stands there).

NOT measured (no tile build in this lane, usage): mesh rms near the
shore, triangle count, DSF size, the §39 pre-flight on the new nodes,
the sea-leak guard on the new sea.

### 5.1 Surface models excluded (v3, RULINGS 2026-11-30a), +64-052 cached band

Offline `_derive` on the installed tile's band (42 surface-model cells at
2 / 5 m, 48 cells at 30 m which never answered): to_sea 2,762,691 -> 0 m²,
to_land 17,710,015 -> 0 m² (no product; OSM stands).  Of the 285 mesh
vertices over 12 m above every neighbour (#2338's window), on land: 284
before, 27 after (257 stood in `to_land`).  No mesh was rebuilt: whether
the 27 stay spikes, and what the 258 become, is not measured.

## 6. Rocks (#2351 causes C, D, E; RULINGS 2026-12-01a)

`O4_Coast_Rocks` (the rule, pure arrays), called from this product's one
derivation site. A ROCK is a separate body in the sea: ground above 2.5 m
on at least 100 m2, top at 4 m or more, 90th-percentile slope 0.5 or more.
It is judged at the cell's decimated posting over every shore-setting
member of the band, with a margin, so a rock on a cell edge is one rock; a
body cut by the edge of that ground, or joined above 2.5 m to anything
that reaches it, is not known to be separate and keeps sections 1-5.

1. **Land at any distance (C).** A rock wholly in OSM's sea: its footprint
   above 2.5 m joins `to_land`, whatever the reach and the 400 m2 floor.
2. **A hole (D).** Nodata of every shore-setting member that is a rock BY
   ITSELF in the 10 m coast survey, on a body the SURVEY sees separate, no
   larger than 0.3 km2, with only sea or the reach of the coastline around
   it (so a cliff the survey draws some metres seaward of the lidar's is
   none: measured on +21-160, ten false strips gone, none of the true). It is
   land and takes the survey's height, stored in the product (`fills`)
   and written into the raster over the band and the approach rings,
   under the airport insets (`fill_rock_holes`); speckle (under 100 m2) keeps the shore fill.
   The survey is `O4_Bathymetry_Band.coast_survey_cells`: the masks
   pass's settled cells on disk from a provider at 10 m or finer, neither
   tidal flats nor a surface model. Nothing is downloaded for it. The
   prefetch of the same process is joined first (census row 15), and only
   a SETTLED pass answers, so early, late or finished it gives the same
   cells; unsettled or absent, holes stay holes.
3. **Height in the mesh (E).** Every small rock, and every mapped islet
   (OSM island of 0.3 km2 or less) as high and as wide, gets the working
   grid's nodes inside its footprint as free nodes of the vector map
   (`insert_rock_points`, after the weld), half a posting clear of every
   constrained edge and outside the patch coverage.  Section 7 gives them
   a finer lattice and heights of their own.

Why (E): measured with Triangle4XP on +45-124's own `.alt`, western 0.1
degree. 72 % of a sample of the tile's triangles still fail the curvature
test: the mesh is out of vertices, and a rock's small triangles lose to
inland's big ones. 45.2223 N, data 14.8 m: built 7.2, reproduced 7.4 with
the same vertex budget, 12.7 without one, 13.3 with the points and the
same budget (8,552 points, 0.4 % of the tile's vertices).

Readers (census of the report, rows 12-16): the shore rings reach the
mesh, the seawall, the water witness, the masks, the sea-leak guard and
DSF water through the one coastline (section 1); the filled heights reach
them through the one raster, under the airport insets; `product_identity` (the patch's DEM row) takes the fills, not the
rings. A product without a rock has no new row: same bytes, same key. The
bathymetry band is read, never written.

False rocks: `tests/test_coast_rocks.py` holds sand, pier, shoal,
speckle and survey edge.

## 7. A rock's own heights (#2358; `O4_Rock_Mesh`)

Why: the mesh of a rock was the `.alt` at its own nodes, a 5 m sample. On
+45-124 (2 m band, 1 m lidar on disk) rms 1.3-3.6 m, tops up to 5 m low.

1. **Points.** Inside every ring a 2 m lattice, 3 m when 2 m is too many,
   today's grid nodes (and heights) when 3 m is.  Too many: more than 1.6 %
   of the triangle cap's vertices over the grid nodes, or so many that the
   mesher's floor of 500,000 no longer fits under the cap.  Nothing else
   decides it (same inputs, same lattice, all rings alike).  A quarter
   spacing clear of every constrained edge (corners on the shore are 0: a
   small rock's top is in the points just inside), outside the patches.
2. **The cap.** What the rocks add is not taken from the mesher's own
   vertices (`build_mesh`): charged to them, the airports lost 1-2 % of
   theirs (measured).
3. **Heights.** The finest raster HELD in the coastline band's folder at
   5 m or finer that sets the shore (section 3.5's test: never a surface
   model), in this build's band or not, bilinear; its voids read the next
   coarser one, then, in a hole of section 6.2, the coast survey, bilinear.
   Where nothing answers, the `.alt`.  Nothing is downloaded.
4. **In the mesh.** The heights stand beside the `.poly`
   (`Data<tile>.rock_heights.json`) and every vertex strictly inside a ring
   takes them, the mesher's own included, with the slope they give.
5. **The fill** of a lidar hole in the `.alt` is bilinear (was: the nearest
   cell).

### Consumer census (RULINGS 2026-08-30l)

| # | Reader of a node's height or of the `.alt` | What it reads now |
|---|---|---|
| 1 | Triangle4XP: curvature test, column 2, normals | the `.alt`, unchanged; no curvature split under an `.alt` cell, so 2 m points are not split again |
| 2 | `.node` z / column 5 | the rock's height; read back only at INTERP_ALT corners and patch pins, never a rock's (outside the patch coverage) |
| 3 | `post_process_nodes_altitudes`: water and sea levelling, smoothing, `unfill_water`, `refill_land`, INTERP_ALT copy, patch pins, bank blend, road banks, `hold` | all after the rocks' heights, so each keeps its say; none resamples the `.alt` for a free vertex, so none undoes them |
| 4 | shore vertices | still 0: corners of sea triangles, and not strictly inside the ring |
| 5 | sea-leak guard, hairline pre-flight, min-angle retries | plan geometry: free nodes, no edge added; the pre-flight reads constrained nodes only |
| 6 | `.alt` readers: patches, flat site, terrain cuts, airport smoothing and insets, masks' depth, bathymetry band | unchanged but for the bilinear fill (5) |
| 7 | ground a later authority wrote (airport insets and smoothing, terrain cuts) | its height: `_rock_ground` is the raster before them, and a lattice point that reads a moved node has no height of its own |
| 8 | `.mesh` readers: DSF, masks' triangles, cliff faces, object seating, `mesh_sampler` | the new heights: an object on a rock seats on the rock as drawn |
| 9 | `O4_Patch_Fast_Path` (height-only edit) | rewrites patch nodes' z; the rocks' record is of the ring, unchanged |
| 10 | step reuse | the record is a vector output (stales the mesh step) and `limit_tris` a vector input, only on a tile with a ring; a bundle leaves the record out (its mesh is done) |
| 11 | `product_identity` (patch DEM row) | changes only on a tile with a fill (the fill's `.alt` heights moved) |
| 12 | `iterate` refinement | reads the same record |

A tile without a ring: no record, no row, no vertex, the same bytes.

### Measured (+45-124, the installed tile's own `.node`/`.poly`/`.alt`, the whole tile through Triangle4XP and the mesh step; the control gives the installed `.mesh` byte for byte)

| Rock | triangles | rms m | top drawn / truth m |
|---|---|---|---|
| Haystack | 1,176 -> 4,891 | 2.86 -> 0.65 | 78.6 -> 80.6 / 80.8 |
| Jockey Cap | 279 -> 1,271 | 3.25 -> 0.71 | 35.2 -> 36.7 / 36.9 |
| Arch Cape stack | 210 -> 846 | 2.16 -> 0.55 | 29.7 -> 33.2 / 33.5 |
| 45.9463 | 493 -> 2,145 | 2.45 -> 1.11 | 43.3 -> 47.2 / 47.3 |
| Chief Kiwanda | 2,489 -> 11,070 | 1.98 -> 0.55 | 102.4 -> 103.4 / 103.5 |
| Three Arch E | 2,624 -> 11,668 | 1.26 -> 0.36 | 85.9 -> 86.3 / 86.3 |
| Lookout 1 / 2 | 554 -> 2,522 / 273 -> 1,202 | 1.76 -> 0.89 / 1.64 -> 0.98 | 40.6 -> 40.9 / 40.9; 28.4 -> 29.6 / 30.1 |
| Lookout 3 | 27 -> 133 | 3.59 -> 1.41 | 12.4 -> 16.1 / 17.4 |
| Meares pillar | 262 -> 1,058 | 1.77 -> 0.74 | 32.4 -> 32.8 / 32.8 |
| Meares W (filled) | 462 -> 2,139 | 0.97 -> 0.51 | 38.0 -> 38.6 / 38.7 |
| Castle Rock (filled) | 444 -> 2,119 | 0.97 -> 0.54 | 23.8 -> 25.1 / 25.7 |
| Twin N / S (filled) | 209 -> 947 / 249 -> 1,133 | 1.23 -> 0.66 / 1.65 -> 0.73 | 12.6 -> 13.1 / 13.4; 18.4 -> 21.0 / 21.0 |

All 76: 41,447 points (8,504 before), mesh 4,115,987 -> 4,181,861 triangles
(+65,874, 1.6 %), no top lower; 65 tops were over 0.5 m low, now none.
Outside the rings the count of vertices is the same (2,053,090 ->
2,052,892), no dry vertex both meshes have moved; inland water levels move
with the order the mesher numbers triangles in, as on any change of its
input. Hairline readings and min angle unchanged. Points and heights 0.8 s.
Filled rocks are judged against the survey's own cells, not the band VRT
(which resamples them to the nearest). What is left is the shore: corners at
0 on a flank the coastline cuts (45.9463, Lookout 3).

Not done: the shore itself (the shelf, the cut flanks), 2 m `.alt`.

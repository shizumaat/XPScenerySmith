# Coastline band detail in the mesh (#2326, #2317)

Lane `lcoastmesh`, 2026-11-29. Sites: Kilauea Point lighthouse
(22.23173, -159.40188), tile +22-160, band near / mid / far 1 / 5 / 10 m;
Saba (TNCS, 17.645, -63.22), tile +17-064, band at 1 m.

## 1. What was measured (before)

Instruments (scratch, not promoted): the owner's own build products
(`Rebuild_cache/zOrtho4XP_+22-160/Data+22-160.{alt,mesh}` from 1.0.592,
11-29 14:30Z) sampled against the 1 m band rasters on a 1 m grid; an
offline replay of `bake_overlay_layer_into_alt_dem` over a 4 km window at
the same 1/9 arc-second posting (the replay's OLD arm reproduces the
owner's `.alt` to 0.01 m rms).

| Site | Quantity | Value |
|---|---|---|
| +22-160 | working grid (`.alt` 33049^2, 4.37 GB) | 1/9" = 3.43 m (band stamp factor 9) |
| +22-160 | mesh vs 1 m lidar within 400 m of the lighthouse | rms 6.78 m, p95 15.0 m, max 41.6 m; max edge p50 17 m, p90 49 m |
| +22-160 | `.alt` vs lidar, by distance to the lidar's SEA edge | 0-10 m rms 11.74 (p95 24.6); 10-20 m 9.81; 20-30 m 8.23; 30-45 m 6.65; 45-60 m 3.46; > 150 m 0.06 |
| +22-160 | band cells answered | 14 of 19 (5 got nothing, base 90 m: the cliffs east of lon -159.4 among them) |
| +22-160 | mesh triangles, 1/3" grid no band (11-25) vs 1/9" 1 m band (11-29) | 4,545,762 vs 4,548,712 (the 4.5 M cap); per 0.1 deg cell x0.37 .. x2.43 |
| +22-160 | 60 m-block curvature max over base-only mountains | 0.082 at 3.43 m, 0.024 at 10.29 m, 0.0056 at 30.87 m (stop edge at tol 2: 24 / 83 / 359 m) |
| +17-064 | Saba land (OSM) valid in the 1 m band | 57.4 %, in 199,474 nodata holes (p50 4 m^2; 31.6 % of hole area in holes < 100 m^2; one 2.6 km^2) |
| +17-064 | mesh, auto vs 1 m (issue) | 442,559 -> 2,489,886 nodes; 0.76 M -> 4.68 M triangles (the cap); DSF 19.7 -> 98.3 MB |

## 2. Consumer census (RULINGS 2026-08-30l): every pass that carries the band into the mesh

| # | Pass (module) | Reads | Before | After |
|---|---|---|---|---|
| 1 | `ensure_coastline_band` (O4_Elevation_Level) | tiers, ladder, cells | one rung per provider; a pinned tier whose rung has no coverage got NOTHING, silently | **pinned tiers fall through the provider's other surround rungs** (finer first at the level, then coarser); unanswered cells are logged |
| 2 | `_coastline_band_grid_factor` -> stamp `factor` | finest answered cell | 1 m -> factor 9 | unchanged |
| 3 | `resolve_working_grid_factor` (Insets) | historic ballot, band stamp | max(historic, band); the log prints only the historic ballot ("densified to 1/3") | unchanged; **records `tile.historic_working_grid_factor`** |
| 4 | `densify_tile_dem_for_insets` | base `alt_dem` | bilinear upsample (steps 1 and 2) | unchanged |
| 5 | `bake_tile_overlay_into_alt_dem` -> `bake_overlay_layer_into_alt_dem` (band, numeric overlay) | band VRT, feather 60 m | nodata (sea, speckle) = no coverage: hand-back to the base along the waterline and through every hole | **shore rule** (`O4_Layer_Shore_Fill`), section 4.1 |
| 6 | `bake_approach_rings_into_alt_dem` | ring VRTs, regions minus the finer band footprint | unchanged | unchanged (NOT given the shore rule: section 6) |
| 7 | `smooth_raster_over_airports`, `bake_airport_insets_into_alt_dem`, terrain cut | `alt_dem` | unchanged | unchanged |
| 8 | `.alt` write; `compose_tile_dem_from_disk` (also the auto_patch production DEM) | `alt_dem` | — | carries #5 (patch code keyed on the new module) |
| 9 | `build_curv_tol_weight_map` (Mesh_Utils) | airports, inset boxes (30/res), holds, coastline nodes (x2 within 0.5 km) | unchanged | unchanged, then **`apply_data_posting_weights`** (section 4.2) |
| 10 | Triangle4XP | `.alt` at the grid posting, weights, `-S` from `limit_tris` (4.5 M) | split while maxedge*k*w > curv_tol; floor one posting; k capped 8/posting | unchanged |
| 11 | mesh post-processing | sea vertices 0, patch / road values | unchanged | unchanged |
| 12 | DSF encode; DSF elevation / sea-level rasters | mesh; the BATHYMETRY band (not the `.alt`) | unchanged | unchanged |
| 13 | cliff faces overlay (#2096) | steep mesh triangles | count follows the mesh | unchanged (section 6) |

## 3. Why TNCS's 1 m reached the mesh and Kilauea's did not

Both tiles ran the same code at the same 1/9" grid. Kilauea: (a) the bake
handed the 60 m next to the lidar's sea edge back to the 90 m base (the
lidar answers nodata over the sea), which is exactly the sea-cliff strip;
(b) five band cells, the cliffs east of lon -159.4 among them, had no data
at all (the 5 m / 10 m tiers asked USGS3DEP's 1/9" rung, absent in Hawaii,
and nothing fell through); (c) the tile was already at its 4.5 M triangle
cap, and the 1/9" grid's bilinear upsampling inflated curvature over every
base-only mountain (x3.4 against the 1/3" grid), so the fixed budget was
redistributed, not added to the coast. TNCS: its auto mesh was 0.76 M, far
under the cap; Saba lies wholly in the band, and its 1 m layer alternated
lidar and base through ~200,000 holes, so the mesh refined to the cap.

## 4. What changes

### 4.1 One shoreline (owner 2026-11-29T16:09Z: "how does the data transition between land and sea ... Do we need a way to merge or reconcile them?")

The dividing line is the tree's single SEA/LAND partition
(`O4_Vector_Map.sea_area_from_coastline` over the cached coastline, the
mesh's own divider). Before the strip bake blends the band (and the
tile-wide numeric overlay), INSIDE the layer's own footprint (its member
rasters' boxes):

- a land hole within one feather of valid data is filled (box mean of the
  valid cells, widening to the feather, then 20 Jacobi sweeps: plane-exact
  harmonic fill, and a gap between the lidar's last land and the shore
  ramps to sea level);
- an OSM-sea cell within two feathers of covered data is sea level (0 m);
- the layer is sampled with a bilinear renormalised over its valid corners
  (a speckled source is not eroded first);
- only beyond those reaches, and outside the footprint, does the existing
  blurred hand-back to the base run.

Measured shoreline disagreement (sea-connected nodata only):

| | Kilauea (1.5 km) | Saba (3 km) |
|---|---|---|
| lidar sea edge vs OSM coast (+ = lidar seaward) | p5 -19.9, p50 -4.0, p95 +12.0 m; > 10 m 29.6 %, > 30 m 2.6 % | p5 -10.0, p50 +2.0, p95 +27.1 m; > 10 m 24.6 %, > 30 m 3.8 % |
| lidar height on the OSM coastline | p5 0.28, p50 1.41, p95 28.3 m | p5 0.44, p50 2.09, p95 32.5 m |
| bathymetry band 0 m contour vs OSM coast | CUDEMHAWAII p5 -20, p50 +10, p95 +28 m | GEBCO2024 p5 -339, p50 -50, p95 +410 m |

The seam DID roughen the mesh: land vertices between the lidar edge and
the OSM coast (p50 4 m, up to 20-30 m) and the whole 60 m waterline strip
stood on the base's land bleed (the `.alt` 0-10 m seaward of the lidar
edge read p50 14.4 m), against sea vertices at 0. The bathymetry band does
not enter the mesh (`.alt`); its disagreement reaches only the DSF's
sea-floor rasters and is left to that pass (section 6).

### 4.2 Data posting weights (`O4_Curv_Data_Posting`)

When a layer raises the grid past its HISTORIC factor (the airport-inset
ballot), each 0.001 deg weight cell is multiplied by
`grid posting / max(grid posting, min(historic posting, finest data))`:
the curvature its data honestly carries, never more than the historic grid
gave. Under the band, the numeric overlay and the insets the factor is 1;
on base-only ground under a 1/9" grid raised from 1/3" it is 1/3. A tile
whose grid is its historic grid is byte-identical.

### 4.3 Pinned tier fall-through

`_coastline_cell_fallbacks`: a pinned tier tries the provider's other
surround rungs (finer ones at the level, then coarser), never finer than
the source publishes. "auto" is unchanged.

## 5. Budget (#2317): measured, NOT bounded by sections 4.1-4.3

The per-tile triangle budget is `limit_tris` (default 4.5 M; the DSF costs
~21 bytes per triangle: 92.2 MB / 4.55 M, 98.3 MB / 4.68 M, 94.1 MB /
4.69 M). TNCS at 1 m after this change (harness `lcoastmesh_tncs2`):
4,685,028 triangles, DSF 94.1 MB, cliff overlay 788,081 triangles / 32,960
charts -- still at the cap. Where they go: Saba's 13.1 km^2 of land carry
4,451,517 triangles (median 2.8 m^2), the sea within the Saba box 178,875,
the rest of the tile 54,636. THE MECHANISM: TNCS's airport inset
(DUTCHCARIBBEAN50CM 0.5 m, its box grown over the pack's 11 terrain
objects = the whole island, 1,920 weight cells) carries the inset-box
weight 30 / resolution (Mesh_Utils, #233); under the 1/3" grid the mesh
floor was one 10.3 m posting (auto: 638,440 land triangles, median
19.7 m^2), and the 1 m band's 1/9" grid lowers the floor to 3.43 m: x9
by area. Triangle4XP's rule takes the curvature MAXIMUM over each
triangle's box, and 1 m data is rough at the 3.4 m scale (curvature p50
0.08 /m), so every weighted triangle refines to the floor; a model of the
rule on the replayed raster reaches the floor at any weight >= 4.

Bounding it needs a choice of how much detail a fine band may buy --
INTENT, so it goes to the owner (section 8). The fidelity bought at the
Saba cliff (17.6300, -63.2550, r 400 m): mesh vs the 1 m lidar rms 2.18 ->
1.28 m, p95 4.29 -> 1.69 m, max edge p50 8.3 -> 3.1 m.

## 6. Not done here

- Approach rings at the shore (census #6) keep the hand-back along their
  own sea edge over their 300 / 900 m feathers; giving them the shore rule
  moves every coastal airport's ring (certified reads), so it is a
  separate, owner-visible change.
- The data posting weights read ring cells at the historic posting (a 10 m
  ring on a historic 1" grid is weighted 1/9, not 1/3).
- The bathymetry band's own shoreline (DSF sea-floor rasters).
- The cliff-face overlay's size (#2096) follows the steep mesh triangles;
  the issue's attribution of the post-load stall to its 860k overlay
  triangles is untested here.

## 7. After (harness builds `lcoastmesh_kauai2`, `lcoastmesh_tncs2`, sha c1dacb783)

| Site | Quantity | Before (owner 1.0.592 / issue) | After |
|---|---|---|---|
| Kilauea, r 400 m | mesh vs 1 m lidar | rms 6.78, p50 2.19, p95 14.98 m | rms 3.20, p50 0.60, p95 4.99 m |
| Kilauea, r 400 m | slope > 1 | rms 9.87, p95 21.1 m | rms 6.00, p95 12.7 m |
| Kilauea, r 400 m | `.alt` vs lidar | rms 6.97, p95 15.5 m | rms 1.58, p95 2.26 m |
| Kilauea, r 400 m | triangles; max edge p50 / p90 | 2,588; 17.3 / 48.5 m | 3,233; 13.9 / 38.5 m |
| +22-160 | triangles; DSF | 4,548,712; 92.2 MB | 4,552,482; 96.2 MB (encoded; step 4 stopped on 7 orthophotos a lane may not download) |
| +22-160 | cliff overlay | 651,501 tris / 54,179 charts | 772,058 / 70,239 |
| +22-160 | per 0.1 deg cell triangles | — | x0.32 .. x1.33 (budget-bound, redistributed) |
| Saba cliff (17.6300, -63.2550), r 400 m | mesh vs 1 m lidar | auto: rms 2.18, p95 4.29 m | 1 m: rms 1.28, p95 1.69 m |
| +17-064 at 1 m | triangles; DSF | 4.68 M; 98.3 MB | 4,685,028; 94.1 MB |
| +17-064 at 1 m | cliff overlay | 859,720 / 50,774 | 788,081 / 32,960 |

The Kilauea build met a USGS outage (TNM discovery status 500 on both
attempts), so the five unanswered cells (the cliffs east of lon -159.4)
stood on the base again: the fall-through (section 4.3) is twin-tested,
not yet exercised on the real site.

## 8. Owner questions (#2317)

1. A detail budget for a fine band: (a) keep `limit_tris` as the only cap
   (TNCS 1 m: 4.69 M triangles, 94 MB); (b) when the band raises the grid,
   cap every weight at the hold's ground-bar weight `curv_tol * posting /
   0.5 m` (13.7 at 3.43 m; the model says little gain on rough 1 m data);
   (c) a band density budget of N triangles per km^2 of fine-band land
   added to the tile's own, served cliffs-first by Triangle4XP's queue
   (N = 100k -> TNCS about 1.4 M triangles, about 30 MB: an estimate,
   not built).
2. The cliff overlay's own cap (#2096): it copies the steep mesh
   triangles, so it grows with any of the above.

# Coastline band providers: every reader at 10 m or better (2026-11-29)

Owner 2026-11-29T19:36Z: "Review all our elevation providers, for any that
provide data at 10m or better, can we make them all serve coastline data
too?"  Owner 2026-11-29T19:37Z: "Good, would like ArcticDEM too if
possible."

## The gate

A coastline band cell, an approach-ring cell and a cellular tile-overlay
cell (0.1 degree, ~100 km2) ask a provider only when
`O4_Elevation_Ladder.reads_windows(definition)` is True: the access
strategy class declares `supports_wide_area = True` and the `.elv` does
not opt out (`supports_wide_area=false`, USGSOPR #153).  The whole-tile
numeric overlay uses the same gate.  So flipping a strategy makes its
providers serve all three cell consumers and the tile overlay -- one
ladder (RULINGS 2026-11-27e).

SAFE for a cell = the fetch is windowed or tiled AND bounded: a box past
the strategy's size cap raises `cap_exceeded_unavailable` (unavailable,
`declined_by_cap`, never a durable no-coverage) before any byte moves, and
the ladder moves to the next provider.  A whole-tile request the cap
declines is now asked PER CELL (`O4_Elevation_Overlay_Cells.DECLINED_BY_CAP`
in the overlay index makes the plan cellular), so a capped provider ranked
first never leaves a numeric-level tile on the base DEM.

## Table (enabled providers <= 10 m that did not serve cells)

| Strategy | Providers | Verdict | Bound for a cell / a whole tile |
|---|---|---|---|
| `wcs_kvp` | CURITIBA50CM CZECHIA2M FRANCE1M FRANCEDOM1M FRANCEDOMTIDAL HESSE1M LITHUANIA1M SANTACATARINA1M | FLIPPED | Server renders the asked window at the asked pixel (never finer than native).  NEW cap `MAXIMUM_PIXELS_PER_FETCH` = 600 M px (`max_pixels_per_fetch`): a 0.5 m cell on the equator is ~500 M; a whole tile at 1 m (~9 G) is declined -> per cell. |
| `tile_grid_http` | AUSTRIA1M, 11 German states, ESPIRITOSANTO2M, SCHLESWIGHOLSTEINTIDAL | FLIPPED | Grid tiles read through `/vsicurl` (or per-tile zips in download mode).  Tile cap raised 120 -> 160: a 0.1 degree cell is up to 130 one-km tiles (measured 47-55 N, EPSG:25832; 117 in 25833).  Whole tile -> declined -> per cell. |
| `static_stac` | CUDEM Hawaii/PuertoRico/USVI/BVI/CNMI/AmericanSamoa, NEWZEALAND1M, NEWZEALANDTIDAL | FLIPPED | COG windows (CUDEM 0.25 degree items) or per-item LERC downloads (NZ).  NEW item cap `MAXIMUM_ITEMS_PER_FETCH` = 400 (`max_items_per_airport`). |
| `arcgis_lerc_tiles` | ESTONIA1M HONGKONG5M RIODEJANEIRO5M ZAGREB1M | FLIPPED | Pyramid at a fixed level.  Tile cap raised 1024 -> 2048: a cell at level 17 near 46 N (Zagreb) is ~1,950 tiles; Estonia's cell ~1,060.  Mosaic memory at the cap ~540 MB. |
| `arcgis_export_image` | HILLSBOROUGHNATIVE OREGONDOGAMI | FLIPPED | Chunked exportImage at the asked pixel under `max_bytes_per_airport` (400/800 MB); a 1 m cell is ~350 MB raw.  Unchanged cap. |
| `arcgis_feature_tiles` | IRELAND1M TEXAS1M | FLIPPED | `max_archives_per_airport` (8; Texas 16 remote members).  Ireland downloads each listed archive WHOLE: the count is bounded, the bytes per archive are not -- follow-up below. |
| `wfs_tile_index` | FRANCE50CM FRANCETIDAL | FLIPPED | WFS `count=120` + `numberMatched` truncation -> unavailable.  Cap left at 120 on purpose: tiles are downloaded whole at 0.5 m (~16 MB each); cells past 120 tiles (north of ~48 N) fall to FRANCE1M (windowed wcs_kvp, same IGN lidar). |
| `xyz_text_tiles` | JAPAN5M | FLIPPED | Zoom-15 text tiles; a cell is ~100.  The 4,096-tile mosaic cap used to answer `None` (a durable no-coverage!); it now raises `cap_exceeded_unavailable` before any request. |
| `stac_dated_strips` | ARCTICDEM2M | FLIPPED (stage 2) | Windowed COG strip reads, at most `max_strips` (40) per composite.  NEW cap `MAXIMUM_PIXELS_PER_FETCH` = 100 M px on the composite grid (`max_pixels_per_fetch`), checked before the search: a 2 m cell at 64 N is ~15 M px; a whole tile at 2 m (~1.4 G px) is declined -> per cell. |
| `las_tile_index` | 5 | LEFT | Point clouds downloaded whole and gridded (GBs per cell). |
| `aoi_zip_download` | 3 | LEFT | One POSTed AOI zip, no ranges, no Content-Length. |
| `authenticated_token_search` | 3 (Portugal) | LEFT | A token redemption per item, signed-in session. |
| `xyz_archive_drop` | 2 | LEFT | Manual drop; no network fetch to bound (could be flipped later: it reads local sheets). |
| `cwcb_lidar_api` | 1 | LEFT | Per-tile zips through a POST API, airport-sized by design. |
| `usgs_seamless` | NED13 | LEFT | Whole staged degree GeoTIFFs; NED13 (10 m) already reaches cells through the CONUS windowed readers. |
| `tnm_cog` | USGSOPR | LEFT | The `.elv` opts out (#153): ~1 km GeoTIFFs by the thousand. |

## Known limits (not done here)

- `wcs_kvp` definitions without `max_request_pixels` (HESSE1M, CZECHIA2M,
  LITHUANIA1M, CURITIBA50CM) still clamp ONE request to 8,000 px: a box
  wider than 8,000 px at the asked pixel is silently coarser than asked
  (pre-existing).  A follow-up declares each server's `max_request_pixels`.
- `arcgis_feature_tiles` (IRELAND1M) holds each archive in memory whole;
  a byte cap needs a HEAD per archive.
- ARCTICDEM2M's search (`search_limit=100`) over a heavily imaged cell may
  return a page, not every strip; newest-first then orders that page.
- Cost: a cell of 1 km grid tiles at 1 m is ~100-160 downloads.  Fetched
  cells are cached (`coastline_band_cell_dem`), so a rebuild asks nothing.

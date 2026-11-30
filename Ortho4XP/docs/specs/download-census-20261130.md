# Download census (2026-11-30, #2258, RULINGS 2026-11-30e)

Read from the code at 05927db1b; "now" is this change. "Flight" = one download across
processes (`O4_Download_Manager`). W = a window is read, N = the whole native file.

| Fetch | Resource key | Cache path | Flight before | Flight now | Form | Shared by |
|---|---|---|---|---|---|---|
| Coastline band cell | raster path | `<tile>_coastline_band/cell_*` | none | yes (`cell_flight`) | W | one tile (+ its rings) |
| Approach-ring cell | raster path | `<tile>_approach_rings/cell_*` | none | yes (`cell_flight`) | W | one tile |
| Tile overlay cell | raster path | `<tile>_tile_overlay/cell_*` | none | yes (`cell_flight`) | W | one tile |
| Airport inset | tile pass lock | `<tile>_airport_insets/` | yes, per tile | unchanged | W | an airport on an edge: both tiles |
| Bathymetry cell | raster path | `<tile>_bathymetry_band/cell_*` | band lock of the BUILDING tile | + per cell (overhang cells) | W | the neighbour tiles |
| Base tile (hgt, COG) | provider + tile | `Elevation_data/<block>/` | yes | unchanged; FABDEM base hears an outage | N/W | 3x3 tiles |
| Base archive (Viewfinder zip) | archive | scratch | yes | unchanged | N | up to 24 tiles |
| tile_grid_http `fetch_mode=download` (Saxony, Schleswig-Holstein, Baden-Wuerttemberg ...) | URL | was per-cell temporary | none | native store | N | cells, insets, tiles |
| static_stac LERC (New Zealand) | URL | was `*.lercN.download` | none | native store | N (decoded per reader) | cells, insets, tiles |
| arcgis_lerc_tiles / xyz_text_tiles blocks | URL | was per-cell temporary | none | native store | N (256 px) | border blocks of cells |
| wfs_tile_index | URL | was per-cell temporary | none | native store | N | cells, insets |
| arcgis_feature_tiles archives (Texas, downloaded form) | URL | was per-inset temporary | none | native store | N | insets |
| inegi_sheets, CWCB zip, TNM zip and stripped tiles (`download_whole`) | URL | was per-fetch scratch | none | native store | N | cells, insets, tiles |
| las_tile_index raw tiles | tile file | `_las_tiles/<CODE>/` | none (cache) | yes (`hold_flight`) | N | insets of both tiles |
| degree_named_cog / degree_zipped_cog (GLO-30, FABDEM) | range | none | none | W | W | everything; windows stay |
| tnm_cog tiled, direct_cog, stac, coordinate list, geojson index, CUDEM | range | none | none | W | W | windows stay |
| wcs, wcs_kvp, wcs_subset, export_image | box | none | none | W | W | windows stay |
| aoi_zip_download | order for one box | scratch | none | unchanged | W (box) | nobody (box-keyed order) |
| Listings: tile_grid, static_stac, url list, geojson, INEGI, Texas, CWCB (once per install) | definition | `Elevation_data/*_index.json` | none | NOT DONE | N | every tile |
| Listings without a cache: TNM, STAC search, WFS, TNM LPC | box | none | none | NOT DONE | - | nobody (box-keyed) |
| Provider footprint probes | provider + tile | `Elevation_data/footprints/` | none | NOT DONE | W | one tile |
| Coral Atlas / drop folders | - | user's files | - | - | - | no download |
| Imagery orthophoto | JPEG path | `Orthophotos/` | yes (`download_orthophoto_once`; the lock's wait is bounded, then it downloads) | unchanged | N | edge tiles |
| Imagery on demand, previews, freshness, capabilities | tile / URL | own stores | per process | NOT DONE | N | flights, tiles |
| Masks | - | built locally | - | - | - | no download |
| OSM layers, parking, regional extracts | query / extract | `OSM_data/` | yes | unchanged | N | tiles |
| PROJ grids | file | proj folder | once per file | unchanged | N | all |
| Gateway packs, patch library, flight plans, sign-in | URL | own | per process | NOT DONE | N | one request each |

## The native store (`elevation_access/native_store.py`)

`<data>/tmp/native_elevation/<sha256 of the URL>`; every reader gets a hard link (a copy
across volumes). Bound 20 GB and 7 days since the download, oldest first. It is part of the
`tmp` store, which the disk budget sizes and clears first. A refresh takes nothing older
than itself. 404, 429, 5xx, a short body and a page in place of a file are never kept.

## What a held cell covers

A band cell limited to its shore strip records the strip in its raster (`O4_NEEDED_AREA`).
A later need is answered by it, or only the missing part is fetched and merged; a ring never
takes a strip for its whole cell. A raster without the record (every cell before this, and a
strategy that ignores the strip) is held whole, so no legacy cell is fetched again.

## Why FABDEM's outage was not heard

`is_outage` reads an HTTP 5xx status or `timed_out`. GDAL's "HTTP error code: 0" and
"cpl_unzOpenCurrentFile() failed" matched no transient fragment, so the warp returned False
and the fetch answered no coverage (durable); where it did raise, the warp's error carried
neither attribute. The base-tile cut never passed `asking_provider` at all. Now the zipped
reader's failures are `unreadable` (an outage), and the base cut asks and records too. The
base and the inset definitions keep separate records (they are separate codes).

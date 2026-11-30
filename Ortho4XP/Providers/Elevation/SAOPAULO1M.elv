# Prefeitura de Sao Paulo (PMSP) -- Mapeamento 3D 2017 lidar, classified
# LAZ point clouds gridded in-engine to a 1 m DTM (ground class 2).
# Serves the airports inside the city limits (SBSP Congonhas, SBMT Campo
# de Marte); SBGR Guarulhos is OUTSIDE the city and is not covered.
# Evidence: docs/elevation_sources_research.md "Brazil and Argentina
# (probe 2026-11-29)" item 3; owner approval 2026-11-29 15:37Z.
role=airport_inset

# THE COUNTRY RULE (owner RULINGS 2026-10-20bc).
country=BRA
access_strategy=las_tile_index

# The tile index is GeoSampa's anonymous WFS layer of lidar sheets
# (5,544 features, ~2 MB GeoJSON, one GET per discovery).  Its features
# carry only the sheet code (cd_quadricula, e.g. 3316-444): each tile's
# URL is tile_url_template with {name} = that code.
index_format=ogr
index_url=https://wfs.geosampa.prefeitura.sp.gov.br/geoserver/geoportal/wfs?service=WFS&version=2.0.0&request=GetFeature&typeNames=geoportal:quadricula_folha_mds&outputFormat=application/json&srsName=EPSG:4326
index_name_field=cd_quadricula
tile_url_template=https://laz-m3dc-pmsp.s3.sa-east-1.amazonaws.com/MDS_color_{name}.laz

# LAS 1.0, point format 3, LAZ-compressed (lascolor/laszip): needs the
# lazrs backend (CAPABILITY_LAZ).  An EPT copy (bucket ept-m3dc-pmsp)
# exists; the engine reads no EPT, and whole LAZ tiles reuse this
# strategy unchanged.
point_compression=laz
point_formats=3

# Point coordinates: SIRGAS 2000 / UTM zone 23S (EPSG 31983), orthometric
# heights in metres.  The tiles' headers carry NO CRS record, so the
# published CRS is taken for a header that declares none; a header that
# declares another CRS is still refused.
source_crs=31983
header_crs_required=False
vertical_unit=m
vertical_datum=Imbituba (Brazilian orthometric)

# ASPRS classes gridded (2 = ground).  Ground density under dense urban
# cover is ~0.8 pts/m^2 (tile 3316-444), so small gaps are filled over
# up to 3 cells; building footprints beyond that stay NoData for the
# inset's own hole fill.
ground_classes=2
grid_resolution_m=1
native_resolution_m=1
min_points_per_cell=1
fill_radius_cells=3

footprint_buffer_m=300
core_feather_m=60
# AWS Open Data bucket: no politeness limit published; four connections.
fetch_slots=4

# Per-airport caps on the SURGICAL set: tiles are ~530 x 580 m and ~33 MB;
# a 3 x 3 km box at SBSP lists 36 (~1.2 GB).  Over either cap the rung is
# SKIPPED (unavailable, never no-coverage).
max_tiles_per_airport=48
max_bytes_per_airport=1600000000
keep_raw_las=true

publication_date=2017

# The index's extent (2026-11-29) as two boxes that hold all 5,544 sheets
# and stay clear of SBGR (the city's north-east is Guarulhos).
coverage_bbox=-46.82,-24.02,-46.35,-23.46;-46.84,-23.48,-46.53,-23.35

license=GNU General Public License v3.0 (GPL-3.0)
license_note=Licence as the AWS Open Data registry entry states it (awslabs/open-data-registry datasets/pmsp-lidar.yaml, read 2026-11-29): "GNU General Public License v3.0", https://www.gnu.org/licenses/gpl-3.0.html; used to build the user's own scenery locally, not charged for, not redistributed as data (owner approval 2026-11-29 15:37Z)
attribution=Prefeitura de Sao Paulo (PMSP) -- Mapeamento 3D 2017 lidar, via GeoSampa and AWS Open Data

priority=90

enabled=True

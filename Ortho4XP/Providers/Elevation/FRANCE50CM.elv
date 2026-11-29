# Institut national de l'information geographique et forestiere (IGN,
# France) LiDAR HD terrain model, 0.5 metre.
#
# Bare-earth model of the national LiDAR HD programme (flying
# 2021-2026), open under the Etalab 2.0 licence and served anonymously
# by the Geoplateforme raster WMS (the FRANCE1M host) as float32 GeoTIFF
# in Lambert-93, NGF-IGN69 heights.  WINDOWED (#2335): each request asks
# exactly the box at the requested posting (the server resamples), where
# the old WFS tile index (IGNF_LIDAR-HD_METADONNEE:metadata) pulled whole
# 1 km tiles at native 0.5 m.  Coverage grows with the campaign; a window
# not yet flown (or open sea) answers nodata -9999 everywhere and reads
# as no coverage, falling to FRANCE1M (verified live 2026-11-29: 500 m
# window at 0.5 m = 4.0 MB in 3.3 s near Toulouse; open sea off Arcachon
# all -9999, tag set; MaxWidth 5010 px, 5011 refused).

role=airport_inset

# THE COUNTRY RULE (owner RULINGS 2026-10-20bc): ISO 3166-1 alpha-3 codes of
# the airports this provider may serve (apt.dat 1302 country), or GLOBAL.
country=FRA

access_strategy=wcs_kvp

wcs_getcoverage_template=https://data.geopf.fr/wms-r?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=IGNF_LIDAR-HD_MNT_ELEVATION.ELEVATIONGRIDCOVERAGE.LAMB93&STYLES=&CRS=EPSG:2154&BBOX={xmin},{ymin},{xmax},{ymax}&WIDTH={width}&HEIGHT={height}&FORMAT=image/geotiff
source_epsg=2154
max_request_pixels=5010
# The answer tags it; declared too so an untagged answer is masked.
source_nodata=-9999

# Native ground resolution of the source tiles, in metres.
native_resolution_m=0.5

# Cheap pre-filter: metropolitan France including Corsica (the LiDAR
# HD FXX blocks; overseas territories are separate campaigns).
coverage_bbox=-5.2,41.3,9.6,51.1

# NGF-IGN69 normal heights (IGN78 in Corsica).
vertical_datum=NGF-IGN69
license=Licence Ouverte / Etalab 2.0
attribution=IGN France, LiDAR HD

priority=90

enabled=True

# Instituto Nacional de Estadistica y Geografia (INEGI, Mexico) Continuo
# de Elevaciones Mexicano (CEM) 4.0, 15 metre -- national.
#
# INEGI's GeoServer WCS 1.0.0 answers a plain KVP GetCoverage
# anonymously (probe 2026-11-29, docs/elevation_sources_research.md
# "Mexico INEGI: anonymous endpoints"): int16 WHOLE metres in
# EPSG:4326, nodata tagged 32767 (open sea answers all-32767).  The
# answer is quantised to 1 m steps; the shared warp resamples it to the
# inset target.
#
# LADDER ONLY (measured 2026-11-29, lane lmexico, witness fetches): at
# MMUN the CEM runway ends read 13.4 / 14.0 / 3.2 / 8.2 m on runways the
# 1.5 m and 5 m sheets read 5.9-7.0 m (FABDEM 4.1-5.4 m); over the
# footprint CEM sits +3.8 m (median) from FABDEM, p95 |d| 8.5 m, and dips
# to -10 m -- worse than the 30 m floor it would outrank.  At MM15 (Cabo
# San Lucas) it agreed (median +2.2 m, p95 5.9 m).  So it is never ranked
# on its own in auto: it is the coarsest rung of the INEGIMDT1M5 /
# INEGIMDT5M ladders (box beyond the sheets, sheet holes), and an
# explicit airport_elevation_providers list may still pin it.
ladder_only=true

role=airport_inset

# THE COUNTRY RULE (owner RULINGS 2026-10-20bc).
country=MEX
access_strategy=wcs_kvp

# WCS 1.0.0 takes an explicit raster size (width/height) as well as
# resx/resy; the wcs_kvp strategy fills {width}/{height} from
# native_resolution_m (converted from metres to degrees at the box's
# centre latitude, source_epsg=4326).
wcs_getcoverage_template=https://gaia.inegi.org.mx/geoserver/wcs?request=GetCoverage&service=WCS&version=1.0.0&coverage=cem4_workespace:cem15m_3857&crs=epsg:4326&bbox={xmin},{ymin},{xmax},{ymax}&width={width}&height={height}&format=GeoTIFF
source_epsg=4326
# A 0.5 x 0.5 degree window answered 27.5 MB in 11 s: tile larger boxes.
max_request_pixels=4000
nodata=32767

native_resolution_m=15
# Mexico (the national mainland and islands).
coverage_bbox=-118.5,14.4,-86.6,32.8

# Orthometric heights above mean sea level (INEGI's national vertical
# network); passed through unshifted like every other national DTM.
vertical_datum=Mean sea level (INEGI national vertical network, orthometric)
license=INEGI Terminos de Libre Uso de la Informacion del INEGI
license_note=Free use incl. commercial use, copying, redistribution and derived products; credit INEGI as author ("Fuente: INEGI, <producto>"); state any transformation applied and do not imply INEGI endorsement (inegi.org.mx/inegi/terminos.html, read 2026-11-29).
attribution=Fuente: INEGI, Continuo de Elevaciones Mexicano 4.0 (15 m)

priority=80
enabled=True

# Santa Catarina (Brazil) state digital terrain model MDT-2012, 1 metre.
#
# Bare-earth model of the 2010-2012 state aerial survey (SDE/SC, whole
# state; covers Florianopolis SBFL), served anonymously by the SIGSC
# GeoServer WCS 2.0.1 (verified live 2026-11-29: 2x2 km = 16.8 MB in
# 9.2 s, SBFL ~7.3 m).  Uses the wcs_kvp strategy with the GetCoverage
# request spelled out; SCALESIZE renders each request at the inset
# target grid (it is native 1 m at the default level).

role=airport_inset

# THE COUNTRY RULE (owner RULINGS 2026-10-20bc): ISO 3166-1 alpha-3 codes of
# the airports this provider may serve (apt.dat 1302 country), or GLOBAL.
country=BRA
access_strategy=wcs_kvp

wcs_getcoverage_template=https://sigsc.sc.gov.br/sigserver/SIGSC/wcs?service=WCS&version=2.0.1&request=GetCoverage&coverageId=SIGSC__MDT-2012&subset=E({xmin},{xmax})&subset=N({ymin},{ymax})&scalesize=i({width}),j({height})&format=image/tiff
source_epsg=31982

# The answer carries NO nodata tag: sea, voids and everything outside
# the state read exactly 0.0, which the warp masks before resampling.
source_nodata=0

# A 6x6 km box at 1 m is 151 MB in ~64 s from one request; tiles of at
# most 4000 px keep each answer near 64 MB.
max_request_pixels=4000

native_resolution_m=1
# The coverage envelope (EPSG:31982 E 214794-766209, N 6751541-7128978).
coverage_bbox=-53.94,-29.37,-48.25,-25.92

vertical_datum=Imbituba (Brazilian orthometric)
license=Free access (SDE Santa Catarina; no licence stated)
attribution=SDE/SC, Levantamento Aerofotogrametrico de Santa Catarina 2010-2012 (SIGSC)

priority=85
enabled=True

# Instituto Nacional de Estadistica y Geografia (INEGI, Mexico) terrain
# model (MDT, "tipo terreno") on the 1:10 000 sheet grid, 5 metre.
#
# ~26,300 sheets of 1/18 x 1/16 degree (~6 x 7 km), ~1.04 M km2 --
# every major Mexican airport tried (probe 2026-11-29).  MIXED SOURCE:
# the sheets are titled "derivado de datos de sensores remotos
# satelitales y aerotransportados" (edition 2015 at MMSL) -- satellite
# AND airborne (lidar) sensors, not all lidar.  Discovery and download
# are the inegi_sheets strategy: one POST lists every sheet (cached as
# inegimdt5m_sheet_index.json), one POST per sheet names its static
# BIL archive (float32, UTM ITRF2008, nodata -3.4028231e38, ~4.6 MB).

role=airport_inset

country=MEX
access_strategy=inegi_sheets

sheet_list_url=https://www.inegi.org.mx/app/geo2/elevacionesmex/getFormato10k.do
sheet_detail_url=https://www.inegi.org.mx/app/geo2/elevacionesmex/getF10KDescarga.do
sheet_list_form=res=5&mod=T
archive_suffix=_b.zip
# The 1:10 000 grid: 3'20" of longitude by 3'45" of latitude, plus the
# sheets' overlap band ("faja de excedencia").
sheet_width_deg=0.0555556
sheet_height_deg=0.0625
sheet_edge_pad_deg=0.002
max_sheets_per_airport=24

native_resolution_m=5
coverage_bbox=-118.5,14.4,-86.6,32.8

# Holes and the box beyond the sheets fall to CEM 15 m (spec section 12).
resolution_ladder=15|INEGI CEM 15 m|provider:INEGICEM15M

vertical_datum=Mean sea level (INEGI national vertical network, orthometric)
license=INEGI Terminos de Libre Uso de la Informacion del INEGI
license_note=Free use incl. commercial use, copying, redistribution and derived products; credit INEGI as author ("Fuente: INEGI, <producto>"); state any transformation applied and do not imply INEGI endorsement (inegi.org.mx/inegi/terminos.html, read 2026-11-29).
attribution=Fuente: INEGI, Modelo digital de elevacion tipo terreno 1:10 000, 5 m

priority=88
enabled=True

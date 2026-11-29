# Instituto Nacional de Estadistica y Geografia (INEGI, Mexico) terrain
# model (MDT, "tipo terreno") on the 1:10 000 sheet grid, 1.5 metre.
#
# 1,843 sheets, ~22,000 km2 (MMMX, MMUN, MMHO yes; MMSL, MMGL, MMMY,
# MMTJ no; probe 2026-11-29).  The sheet metadata (edition 2020 at
# MMMX) says it is "generado a partir de datos de altimetria del
# relieve" from PHOTOGRAMMETRIC point clouds of stereo high-resolution
# SATELLITE imagery, classified to ground -- not lidar; INEGI warns of
# interpolation triangles in shadow, steep slopes, dense vegetation and
# cloud holes.  The inegi_sheets strategy lists and downloads the sheets
# (BIL float32, UTM ITRF2008, nodata -3.4028231e38, ~32 MB per sheet).

role=airport_inset

country=MEX
access_strategy=inegi_sheets

sheet_list_url=https://www.inegi.org.mx/app/geo2/elevacionesmex/getFormato10k.do
sheet_detail_url=https://www.inegi.org.mx/app/geo2/elevacionesmex/getF10KDescarga.do
sheet_list_form=res=1.5&mod=T
archive_suffix=_b.zip
sheet_width_deg=0.0555556
sheet_height_deg=0.0625
sheet_edge_pad_deg=0.002
# ~32 MB a sheet: 12 sheets is ~400 MB for one airport.
max_sheets_per_airport=12

native_resolution_m=1.5
coverage_bbox=-118.5,14.4,-86.6,32.8

# Preferred where present; holes and the box beyond the 1.5 m sheets
# fill down the ladder: 5 m sheets, then CEM 15 m (spec section 12).
resolution_ladder=5|INEGI MDT 5 m|provider:INEGIMDT5M
resolution_ladder=15|INEGI CEM 15 m|provider:INEGICEM15M

vertical_datum=Mean sea level (INEGI national vertical network, orthometric)
license=INEGI Terminos de Libre Uso de la Informacion del INEGI
license_note=Free use incl. commercial use, copying, redistribution and derived products; credit INEGI as author ("Fuente: INEGI, <producto>"); state any transformation applied and do not imply INEGI endorsement (inegi.org.mx/inegi/terminos.html, read 2026-11-29).
attribution=Fuente: INEGI, Modelo digital de elevacion tipo terreno 1:10 000, 1.5 m

priority=90
enabled=True

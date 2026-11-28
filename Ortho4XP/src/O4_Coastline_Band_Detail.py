"""The coastline band's detail per approach tier (owner 2026-11-28, #2318).

The band (``elevation_level`` "coastline") grades its cells by distance to
the nearest airport: near (< 20 km), mid (< 50 km) and far (beyond).  The
reaches are fixed; each tier's DETAIL is a per-tile setting
(``coastline_detail_near_m`` / ``_mid_m`` / ``_far_m``), with the values
and parser of ``airport_elevation_level``.  "auto" (the default) is the
tier's graded class, unchanged: about 10 m near, 20 m mid, 30 m far.

The older single setting ``coastline_elevation_level`` is still read: a
numeric value there pins every tier left at "auto" (one source of truth:
:func:`tier_levels`, read by ``O4_Elevation_Level.ensure_coastline_band``).

The fine-detail warning lives here, so both UIs and the build log say the
same words: the cfg registry carries it as each value's ``value_warnings``
(the schema snapshot hands it to the Mac app, ``O4_Settings_Model`` to Qt).
No O4 imports at module level: ``O4_Cfg_Vars`` builds its rows from here.
"""

#: (tier label, setting name), in ladder order (the labels are the rung
#: labels of ``O4_Elevation_Level.coastline_rung_ladder``).
TIER_SETTINGS = (
    ("near", "coastline_detail_near_m"),
    ("mid", "coastline_detail_mid_m"),
    ("far", "coastline_detail_far_m"),
)

#: The stored default: the tier's graded class (the ladder unchanged).
TIER_DEFAULT = "auto"

#: What "auto" means per tier, in the words the menus show (metres).
TIER_DEFAULT_M = {"near": "10", "mid": "20", "far": "30"}

#: The numeric levels a tier may pin (a tier's own default is "auto").
LEVEL_VALUES = ("0.5", "1", "2", "5", "10", "20", "30")

#: Where each tier reaches, for the registry hint.
TIER_REACH_WORDS = {
    "near": "within 20 km of an airport",
    "mid": "20 to 50 km from an airport",
    "far": "beyond 50 km from an airport",
}

#: A level at or under this warns near airports; mid and far warn on any
#: level finer than :data:`FINE_DETAIL_M` (owner 2026-11-28).
NEAR_WARNING_AT_OR_UNDER_M = 2.0
FINE_DETAIL_M = 5.0

FINE_DETAIL_WARNING = (
    "Detail this fine over a large area makes the tile much larger and slow"
    " for X-Plane to load. Example: TNCS (+17-064) at 1 m: mesh 5.6x, DSF"
    " 19.7 -> 98.3 MB, and X-Plane took minutes to load."
)


def warns(tier, level_m):
    """True when ``level_m`` (metres, ``None`` = auto) gets the warning."""
    if level_m is None:
        return False
    if tier == "near":
        return float(level_m) <= NEAR_WARNING_AT_OR_UNDER_M
    return float(level_m) < FINE_DETAIL_M


def value_warnings(tier, values):
    """``{value: warning}`` for the menu values of one tier.  The older
    single setting passes ``"mid"``: its pin reaches mid and far too."""
    out = {}
    for value in values:
        try:
            level_m = float(value)
        except ValueError:
            continue
        if warns(tier, level_m):
            out[value] = FINE_DETAIL_WARNING
    return out


def cfg_var_spec(tier):
    """The ``O4_Cfg_Vars`` row of one tier's setting."""
    default_m = TIER_DEFAULT_M[tier]
    values = (TIER_DEFAULT,) + tuple(
        value for value in LEVEL_VALUES if value != default_m)
    labels = {TIER_DEFAULT: default_m + " m (default)"}
    labels.update((value, value + " m") for value in values[1:])
    return {
        "type": str,
        "default": TIER_DEFAULT,
        "values": values,
        "value_labels": labels,
        "value_warnings": value_warnings(tier, values),
        "hint": (
            "Coastline band detail " + TIER_REACH_WORDS[tier] + ": the "
            "ground resolution in metres to which the coastline band "
            '(elevation_level "coastline") is fetched there. "auto" '
            "(default) is about " + default_m + " m. A numeric level follows "
            "airport_elevation_level's rule: the same provider list, never "
            "finer than the source publishes. A fine level over a large "
            "area is a large download and makes the tile much larger and "
            "slow for X-Plane to load. A numeric coastline_elevation_level "
            "(the older single setting) pins every tier left at auto. Only "
            'used when elevation_level is "coastline".'
        ),
    }


def tier_levels(tile, legacy_m):
    """``{tier: level in metres, or None for the tier's graded class}``.

    A tier's own setting wins; one left at "auto" takes ``legacy_m`` (the
    parsed ``coastline_elevation_level``, ``None`` for "auto").
    """
    import O4_Airport_Elevation_Insets as INSETS

    levels = {}
    for tier, name in TIER_SETTINGS:
        level_m = INSETS.parse_airport_elevation_level(
            getattr(tile, name, TIER_DEFAULT), setting=name)
        levels[tier] = legacy_m if level_m is None else level_m
    return levels


def fine_cell_warning(cells):
    """The build-log warning for band cells fetched finer than
    :data:`FINE_DETAIL_M`, or ``None`` when there are none."""
    fine = [cell["resolution_m"] for cell in cells
            if cell["resolution_m"] < FINE_DETAIL_M]
    if not fine:
        return None
    return (
        "   WARNING: %d coastline band cell(s) are fetched finer than %g m"
        " (finest %g m). %s" % (len(fine), FINE_DETAIL_M, min(fine),
                                FINE_DETAIL_WARNING)
    )

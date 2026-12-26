"""Labels shared by the QA sheet and the published README."""
from __future__ import annotations


def real_water_label(manifest: dict) -> str:
    """Names what the real water level is measured from, such as EGM2008 (issue #34).

    The level is read from the playable area's elevation data, or typed to match it, so it
    has that data's height reference. If the data doesn't say, the label names none.
    """
    datum = (manifest.get("dem_source") or {}).get("vertical_datum")
    if not datum:
        # Manifests from before there was a choice of source: "NAVD88 (3DEP)".
        datum = ((manifest.get("sources") or {}).get("elevation") or {}).get("vertical_datum", "").split(" (")[0]
    return "water surface, real" + (f" ({datum})" if datum and datum != "unknown" else "")

"""Who to credit for a map, from the sources its manifest says it was made from (issue #32).

A published map is shared under our own license, but its data isn't ours. Each owner
asks for its own wording, so a source with no known credit stops the publish instead
of going out with a wrong one. Keep the list in LICENSE in step with this one.
"""
from __future__ import annotations

ELEVATION = {
    "3dep": "USGS 3DEP, from the U.S. Geological Survey.",
    # Both sentences are required, word for word, by the license for Copernicus GLO-30.
    "cop30": "produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH "
             "2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved. "
             "The organisations in charge of the Copernicus programme by law or by delegation do not incur any "
             "liability for any use of the Copernicus WorldDEM-30.",
}
RIVERS = {
    "nhd": "USGS NHDPlus HR, from the U.S. Geological Survey.",
    "osm": "© OpenStreetMap contributors, under the Open Database License. https://www.openstreetmap.org/copyright",
}
HYDRORIVERS = "HydroRIVERS, from HydroSHEDS. https://www.hydrosheds.org/products/hydrorivers"


class CreditError(ValueError):
    pass


def _elevation(meta: dict) -> str:
    source = meta.get("source")
    if source in ELEVATION:
        return ELEVATION[source]
    if str(source).startswith("local:"):
        if meta.get("credit"):
            return meta["credit"]
        raise CreditError(f"there's no credit for {meta.get('product') or source}. Add the \"credit\" its provider asks "
                          f"for to data/local/sources.json, then build the map again")
    raise CreditError(f"the manifest's elevation source is {source or 'missing'}, which src/credits.py has no credit for")


def credits(manifest: dict) -> list[str]:
    """One line per source used, elevation first. Raises CreditError if any source is unknown."""
    dem = manifest.get("dem_source") or {}
    hydro = manifest.get("hydro_source") or {}
    services = manifest.get("sources") or {}
    metas = [dem[k] for k in ("playable", "world") if k in dem]
    # Manifests from before there was a choice of source name only the USGS services.
    if not metas and "3DEPElevation" in str(services.get("elevation", {}).get("service")):
        metas = [{"source": "3dep"}]
    if not hydro and "NHDPlus_HR" in str(services.get("hydrography", {}).get("service")):
        hydro = {"id": "nhd"}

    lines = [f"Elevation: {_elevation(m)}" for m in metas or [{}]]
    if hydro.get("id") not in RIVERS:
        raise CreditError(f"the manifest's source for rivers is {hydro.get('id') or 'missing'}, which src/credits.py has "
                          f"no credit for")
    lines.append(f"Rivers: {RIVERS[hydro['id']]}")
    if any(k.startswith("hydrorivers") for k in hydro.get("order_sources") or {}):
        lines.append(f"River sizes: {HYDRORIVERS}")
    return list(dict.fromkeys(lines))

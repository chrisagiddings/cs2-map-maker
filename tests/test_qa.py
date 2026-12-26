from types import SimpleNamespace

import numpy as np
import pytest

from src.qa import contact_sheet


def result(vertical_datum):
    z = np.add.outer(np.arange(64), np.arange(64)).astype(np.float32)
    return SimpleNamespace(
        site=SimpleNamespace(name="x", epsg=32635, lat=47.0, lon=28.8),
        playable_m=z, world_m=z, water_mask=z < 10, slope_pct=z,
        stats={
            "vertical": {"height_scale_m": 300.0, "sea_level_m": 20.0, "water_surface_real_m": 28.2,
                         "union_min_m": 0.0, "union_max_m": 126.0, "exaggeration": 1.0, "m_per_level": 0.005},
            "playable": {"min_real_m": 10.0, "max_real_m": 200.0, "relief_m": 190.0, "min_cs2_m": 0.0, "max_cs2_m": 126.0,
                         "buildable_fraction_land": 0.5, "buildable_fraction_all": 0.4, "px_min": 0, "px_max": 65535},
            "world": {"px_min": 0, "px_max": 65535},
            "water_fraction": {"playable": 0.05}, "params": {"burn": True},
            "terracing": {"deterraced": False, "playable_integer_fraction": 0.0},
            "dem_source": {"finest_ground_m": 30, "finest_name": "DEM", "playable_oversample": 1,
                           "vertical_datum": vertical_datum},
        })


@pytest.mark.parametrize("datum, label", [
    ("EGM2008", "water surface, real (EGM2008)"),
    ("NAVD88", "water surface, real (NAVD88)"),
    ("unknown", "water surface, real"),
])
def test_sheet_names_the_height_reference(tmp_path, monkeypatch, datum, label):
    from matplotlib.axes import Axes
    drawn, draw = [], Axes.text
    monkeypatch.setattr(Axes, "text", lambda self, x, y, s, *a, **k: (drawn.append(s), draw(self, x, y, s, *a, **k))[1])
    assert contact_sheet(result(datum), tmp_path / "qa.png", max_px=600).stat().st_size > 0
    assert [s for s in drawn if s.startswith("water surface, real")] == [label]

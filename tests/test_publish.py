import copy
import json
import subprocess

import numpy as np
import pytest

from src import publish as publishing
from src.export import write_heightmap
from src.publish import (map_hash, folder_name, display_name, hash_inputs, publish,
                         update_index, PublishError, INDEX_START, INDEX_END)

N = 4096


def base_manifest(name="chattanooga", **over):
    m = {
        "site": {"name": name, "lat": 35.0456, "lon": -85.3097, "epsg": 32616},
        "params": {"exaggeration": 1.0, "sea_level_m": None, "water_surface_real_m": None,
                   "oversample": "auto", "deterrace": "auto", "burn": True,
                   "hydro": {"min_order": 2, "depth_scale": 1.0}, "floor_margin_m": 5.0},
        "vertical": {"height_scale_m": 610.0, "sea_level_m": 63.0, "water_surface_real_m": 193.3, "exaggeration": 1.0},
        "playable": {"min_real_m": 172.0, "max_real_m": 656.0, "relief_m": 484.0, "buildable_fraction_land": 0.506},
        "water_fraction": {"playable": 0.062},
        "dem_source": {"finest_ground_m": 0.82, "finest_name": "GA",
                       "playable": {"source": "3dep"}, "world": {"source": "3dep"}},
        "hydro_source": {"id": "nhd", "order_sources": {"nhd": 10}},
        "water_polygons_playable": [{"name": "Tennessee River"}],
        "run": {"argv": ["--center", "35.0456,-85.3097", "--name", name], "generated": "2026-09-05T12:00:00", "git_commit": "abc1234"},
        "outputs": {"heightmap": {}, "worldmap": {}},
    }
    for k, v in over.items():
        d = m
        *path, last = k.split(".")
        for p in path:
            d = d[p]
        d[last] = v
    return m


def test_hash_is_stable_and_input_sensitive():
    m = base_manifest()
    h = map_hash(m)
    assert len(h) == 7 and h == map_hash(copy.deepcopy(m))
    # unrelated fields must not change it
    m2 = base_manifest(**{"run.git_commit": "zzz9999", "vertical.height_scale_m": 999.0})
    assert map_hash(m2) == h
    # every defining input must
    for change in ({"params.exaggeration": 1.3}, {"params.sea_level_m": 200.0}, {"params.burn": False},
                   {"params.hydro.min_order": 3}, {"params.hydro.depth_scale": 1.5}, {"params.deterrace": "on"},
                   {"params.oversample": "1"}, {"site.lat": 35.0457}, {"site.epsg": 26916},
                   {"params.water_surface_real_m": 190.0}):
        assert map_hash(base_manifest(**change)) != h, change
    # centre rounding: 1e-5 wobble is the same map
    assert map_hash(base_manifest(**{"site.lat": 35.04561})) == h
    assert set(hash_inputs(m)) == {"lat", "lon", "epsg", "exaggeration", "sea_level_m", "water_surface_real_m",
                                   "burn", "min_order", "depth_scale", "deterrace", "oversample"}


def test_naming():
    assert display_name(base_manifest("chattanooga")) == "Chattanooga"
    assert display_name(base_manifest("new_york_city")) == "New York City"
    assert display_name(base_manifest("x", display_name="São Paulo")) == "São Paulo"
    fn = folder_name(base_manifest())
    assert fn.startswith("Chattanooga - ") and len(fn) == len("Chattanooga - ") + 7
    # same config, different slug -> same hash, different folder
    assert map_hash(base_manifest("chatt_v2")) == map_hash(base_manifest("chattanooga"))
    assert folder_name(base_manifest("chatt_v2")) != folder_name(base_manifest("chattanooga"))


@pytest.fixture
def ramp():
    y, x = np.mgrid[0:N, 0:N]
    a = ((x + y) / (2 * (N - 1)) * 65535).astype(np.uint16)
    a[0, 0], a[-1, -1] = 0, 65535
    return a


def make_out(tmp_path, ramp, name="chattanooga", manifest=None):
    out = tmp_path / "out" / name
    out.mkdir(parents=True)
    write_heightmap(out / f"{name}_heightmap.png", ramp, verify=False)
    write_heightmap(out / f"{name}_worldmap.png", ramp, verify=False)
    (out / f"{name}_qa.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (out / f"{name}_manifest.json").write_text(json.dumps(manifest or base_manifest(name)))
    return out


def make_repo(tmp_path):
    repo = tmp_path / "maps"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    (repo / "README.md").write_text("# maps\n\nintro\n\n## Maps\n\n| old | table |\n|---|---|\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    return repo


@pytest.fixture(autouse=True)
def git_identity(monkeypatch):
    for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(k, "Test")
    for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(k, "test@example.com")


def test_publish_end_to_end(tmp_path, ramp):
    out = make_out(tmp_path, ramp)
    repo = make_repo(tmp_path)
    log = []
    r = publish(out, repo, push=False, progress=log.append)
    assert r.folder.name == folder_name(base_manifest()) and r.commit and not r.pushed
    assert (r.folder / "Chattanooga_heightmap.png").exists()
    assert (r.folder / "Chattanooga_manifest.json").exists()
    readme = (r.folder / "README.md").read_text(encoding="utf-8")
    assert "**610 m**" in readme and "abc1234" in readme
    index = (repo / "README.md").read_text()
    assert INDEX_START in index and INDEX_END in index and "intro" in index
    assert r.folder.name in index and "**610 m**" in index and "| old | table |" not in index
    assert any("LFS" in l for l in log)
    msg = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=repo, text=True, capture_output=True).stdout
    assert msg.startswith(f"chattanooga {map_hash(base_manifest())}: scale 610 m, sea 63 m, x1")
    # re-publish identical -> same folder, no new commit
    r2 = publish(out, repo, push=False, progress=log.append)
    assert r2.folder == r.folder and r2.commit == r.commit
    # a terrain-changing tweak -> second folder, index has two rows
    m = base_manifest(**{"params.exaggeration": 1.3, "vertical.exaggeration": 1.3, "vertical.height_scale_m": 790.0})
    out2 = make_out(tmp_path / "b", ramp, manifest=m)
    r3 = publish(out2, repo, push=False, progress=log.append)
    assert r3.folder != r.folder and r3.folder.parent == repo
    index = (repo / "README.md").read_text()
    assert index.count("| [Chattanooga - ") == 2


def test_publish_refuses_bad_inputs(tmp_path, ramp):
    repo = make_repo(tmp_path)
    out = make_out(tmp_path, ramp)
    (out / "chattanooga_heightmap.png").write_bytes((out / "chattanooga_qa.png").read_bytes())
    with pytest.raises(PublishError, match="refusing"):
        publish(out, repo, push=False, progress=lambda *_: None)
    out2 = make_out(tmp_path / "c", ramp, manifest={k: v for k, v in base_manifest().items() if k != "outputs"})
    with pytest.raises(PublishError, match="outputs"):
        publish(out2, repo, push=False, progress=lambda *_: None)
    with pytest.raises(PublishError, match="not a git checkout"):
        publish(make_out(tmp_path / "d", ramp), tmp_path / "nowhere", push=False, progress=lambda *_: None)
    (repo / "README.md").write_text("dirty")
    with pytest.raises(PublishError, match="uncommitted"):
        publish(make_out(tmp_path / "e", ramp), repo, push=False, progress=lambda *_: None)


def test_publish_with_lfs(tmp_path, ramp):
    if subprocess.run(["git", "lfs", "version"], capture_output=True).returncode != 0:
        pytest.skip("git-lfs not installed")
    repo = make_repo(tmp_path)
    subprocess.run(["git", "lfs", "install", "--local"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "lfs", "track", "*_heightmap.png", "*_worldmap.png"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", ".gitattributes"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "lfs"], cwd=repo, check=True)
    log = []
    r = publish(make_out(tmp_path, ramp), repo, push=False, progress=log.append)
    assert not any("WARNING" in l for l in log)
    assert any(l.startswith("[publish] LFS: 2 heightmap") for l in log)
    ls = subprocess.run(["git", "lfs", "ls-files", "--name-only"], cwd=repo, text=True, capture_output=True).stdout
    assert "Chattanooga_heightmap.png" in ls and "Chattanooga_worldmap.png" in ls
    # the committed object is a pointer, not the PNG
    blob = subprocess.run(["git", "show", f"HEAD:{r.folder.name}/Chattanooga_heightmap.png"], cwd=repo, capture_output=True).stdout
    assert blob.startswith(b"version https://git-lfs.github.com/spec/v1")


# ---- credits (#32) ----
COPERNICUS = ("produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH "
              "2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved")
NO_LIABILITY = ("The organisations in charge of the Copernicus programme by law or by delegation do not incur any "
                "liability for any use of the Copernicus WorldDEM-30")


def readme_for(playable, world, hydro, **over):
    m = base_manifest(**{"dem_source.playable": playable, "dem_source.world": world, "hydro_source": hydro, **over})
    return publishing.map_readme(m, "X")


def credited(readme):
    names = ("USGS 3DEP", "USGS NHDPlus HR", "Copernicus", "OpenStreetMap", "HydroRIVERS", "TINITALY")
    return {n for n in names if n in readme}


def test_credits_outside_the_us():
    cop = {"source": "cop30"}
    r = readme_for(cop, cop, {"id": "osm", "order_sources": {"osm-tag": 5, "hydrorivers-area": 2}})
    assert credited(r) == {"Copernicus", "OpenStreetMap", "HydroRIVERS"}
    assert COPERNICUS in r and NO_LIABILITY in r and "© OpenStreetMap contributors" in r
    assert "https://www.openstreetmap.org/copyright" in r
    # HydroRIVERS is only credited when a river's data came from it
    r = readme_for(cop, cop, {"id": "osm", "order_sources": {"osm-tag": 5}})
    assert credited(r) == {"Copernicus", "OpenStreetMap"}


def test_credits_in_the_us():
    usgs = {"USGS 3DEP", "USGS NHDPlus HR"}
    assert credited(publishing.map_readme(base_manifest(), "X")) == usgs
    # manifests from before there was a choice of source, such as the published Chattanooga
    old = base_manifest(**{"dem_source": {"finest_name": "GA"}, "hydro_source": None})
    old["sources"] = {
        "elevation": {"service": "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"},
        "hydrography": {"service": "https://hydro.nationalmap.gov/arcgis/rest/services/NHDPlus_HR/MapServer"}}
    assert credited(publishing.map_readme(old, "X")) == usgs


def test_credits_both_elevation_sources():
    local = {"source": "local:tinitaly", "product": "TINITALY 10 m", "credit": "TINITALY, INGV, CC BY 4.0"}
    r = readme_for(local, {"source": "cop30"}, {"id": "osm", "order_sources": {}})
    assert credited(r) == {"TINITALY", "Copernicus", "OpenStreetMap"} and "TINITALY, INGV, CC BY 4.0" in r


@pytest.mark.parametrize("dem, hydro, says", [
    ({"source": "local:gsi_10m", "product": "GSI 10 m"}, {"id": "osm"}, "sources.json"),
    ({"source": "moon"}, {"id": "osm"}, "moon"),
    ({"source": "cop30"}, {"id": "canals"}, "canals"),
    ({}, {"id": "osm"}, "elevation"),
    ({"source": "cop30"}, None, "rivers"),
])
def test_unknown_credit_stops_before_writing(tmp_path, ramp, dem, hydro, says):
    m = base_manifest(**{"dem_source.playable": dem, "dem_source.world": dem, "hydro_source": hydro})
    out, repo = make_out(tmp_path, ramp, manifest=m), make_repo(tmp_path)
    for dry_run in (True, False):
        with pytest.raises(PublishError, match=says):
            publish(out, repo, push=False, dry_run=dry_run, progress=lambda *_: None)
    assert sorted(p.name for p in repo.iterdir()) == [".git", "README.md"]


# ---- what the real water level is measured from (#34) ----
@pytest.mark.parametrize("over, label", [
    ({"dem_source.vertical_datum": "EGM2008"}, "Water surface, real (EGM2008)"),
    ({"dem_source.vertical_datum": "NAVD88"}, "Water surface, real (NAVD88)"),
    # manifests from before there was a choice of source, such as the published Chattanooga
    ({"sources": {"elevation": {"vertical_datum": "NAVD88 (3DEP)"}}}, "Water surface, real (NAVD88)"),
    # "unknown" is what a local file gets when sources.json doesn't say
    ({"dem_source.vertical_datum": "unknown"}, "Water surface, real"),
    ({}, "Water surface, real"),
])
def test_readme_names_the_height_reference(over, label):
    assert f"| {label} | 193.3 m " in publishing.map_readme(base_manifest(**over), "X")


def test_dry_run_writes_nothing(tmp_path, ramp):
    out = make_out(tmp_path, ramp)
    repo = make_repo(tmp_path)
    r = publish(out, repo, push=False, dry_run=True, progress=lambda *_: None)
    assert r.commit is None and not r.folder.exists()
    assert subprocess.run(["git", "status", "--porcelain"], cwd=repo, text=True, capture_output=True).stdout == ""

# cs2-maps — real-world terrain → Cities: Skylines II heightmaps

Reusable Python pipeline: USGS/GIS data → import-ready CS2 heightmaps.
Goal is maps that look convincing to CS2 players, not a one-off script.

## Repos
- Code: https://github.com/chrisagiddings/cs2-map-maker (this folder, `origin`)
- Published maps: https://github.com/chrisagiddings/cs2-map-maker-maps (local clone `C:\Users\Client\cs2-map-maker-maps`)
- Publishing: `python publish_map.py --name <name>` or `make_map.py ... --publish` copies
  out/<name>/ into the maps repo as `{Display name} - {hash}/` (hash = sha1 of centre, CRS,
  vertical + channel params; NOT the pipeline commit), writes a per-map README, regenerates the
  index table in the maps README, then opens a pull request there with `gh`. It works in a temporary
  worktree, so your checkout doesn't change: after merging, run `git pull` in it. Publishing the same
  map again updates its pull request. If merging one map puts another's pull request in conflict,
  publish that one again. `src/publish.py`, issue #1 (closed).
- Open issues: #2 LFS, #3 display name, #4 gallery, #5 water-source hints, #6 coastal, #7 dup
  detection, #8 Stage 6 resource masks, #9 **epic** placement-guide sheet (#11 canvas/symbols
  first, then #12 water sources, #13 resources, #14 connections/utilities), #10 capture finished
  CS2 maps (.cok + .cok.cid from `LocalLow\Colossal Order\Cities Skylines II\Maps\`).
  Issue drafts live in `.github/issues/`.
- **Benchmark epic** (`benchmark` label): 10 sites (Chattanooga, Park City, Cheyenne, Chisinau,
  Lviv, Uji, Pune, Bogota, Lagos, Turin). 7 are outside 3DEP/NHD coverage, so the epic's
  sub-issues add global elevation (Copernicus GLO-30 via OpenTopography/AWS, national DTMs),
  global hydrography (OSM + HydroRIVERS), DSM cleaning + mixed-source offset correction, and a
  `tools/bench.py` scorecard/drift harness. Lviv's world extent crosses the 24°E UTM boundary;
  Lviv's Poltva is culverted; Lagos is coastal (needs #6); Cheyenne hits the 200 m scale floor.
- GitHub CLI: `C:\Program Files\GitHub CLI\gh.exe`, logged in as chrisagiddings. Git identity is
  set globally. git-lfs 3.7 is available.

## Environment
- Windows 11, no admin. Python via **uv** (`C:\Users\Client\.local\bin\uv.exe`).
- Venv at `.venv` (Python 3.12.14). Run things with `.venv\Scripts\python.exe` or `uv run`.
- Packages are listed in `pyproject.toml` and pinned in `uv.lock`; `uv sync` installs them. Add one with `uv add`.
- Installed: rasterio 1.5 (GDAL 3.12 bundled, 193 drivers incl. GTiff/PNG/GeoJSON),
  numpy, scipy, pyproj, geopandas, shapely, requests, pillow, matplotlib, imageio.
- `tools\verify_env.py` prints versions and runs a 16-bit PNG round-trip check.
- Git for Windows 2.55 is installed.

## Working agreement
- Work in **stages**; stop after each and show output. Don't run end-to-end unasked.
- Don't invent data. If a source returns nothing for a bbox, raise a real error and stop.
- Location-agnostic: anything that varies by site is a CLI flag or config value.
- If something in this spec turns out to be wrong, say so and update this file.
- Cache every download to `data/raw/` keyed by bbox hash. Re-runs must not re-download.

## CS2 hard spec (contract — CS2 silently rejects/mangles anything else)
| Thing | Value |
|---|---|
| Heightmap resolution | **4096 × 4096** exactly |
| Bit depth / format | **16-bit grayscale** PNG or TIFF (single channel; CS2 reads only red if RGB) |
| Playable area | **14.336 km × 14.336 km** → **3.5 m / px** |
| World map | same 4096×4096, covers **57.344 km** → **14 m / px** |
| World map constraint | its **centre 1024×1024 must equal** the playable heightmap downsampled 4× |
| Height mapping | px 0 = 0 m, px 65535 = height scale set in-editor |
| Height scale range | **200 m – 10,000 m**, default 4000 m |
| Resource maps | separate **256 × 256** grayscale, white = deposit present |

Spec verification (2026-09-05): rows 1–5 and the resource-map row are confirmed verbatim by
Colossal Order's Modding Dev Diary #2 and the community maps wiki. **Not confirmed by any
primary source:** the 200–10,000 m height-scale range and the 4000 m default (one community
tool says the editor default is 4096 m). Treat those as advisory; the pipeline computes and
prints its own height scale anyway. The "only red channel" claim is also unconfirmed and moot:
we always write single-channel. Constants live in `src/spec.py`; export + read-back in `src/export.py`.

Trap: Pillow's `I;16` PNG writing is quirky. Every export must be read back with an
independent reader and asserted: shape (4096, 4096), dtype uint16, value range spans data.
(Verified: rasterio/GDAL write → Pillow read round-trips uint16 correctly.)

## Source layers (#16, #17; 2026-09-05)
- `src/elevation.py`: `resolve_elevation(site, bbox)` = finest DTM covering the extent, else finest
  DSM. Sources: `3dep` (US, catalog query cached in `data/raw/dem_catalog`), `local:<name>`
  (user GeoTIFFs declared in `data/local/sources.json`, for GSI/TINITALY/EU-DTM behind
  registration), `cop30` (Copernicus GLO-30 DSM, public AWS bucket, tiles cached in
  `data/raw/cop30`, missing tile = ocean = 0 m EGM2008). Resampling policy in `DemMeta.resample`:
  native <= target/2 fetch fine + block-average; <= target bilinear; > target cubic spline.
  `--dem-source` forces one. Playable and world may come from different sources
  (`dem_source.mixed_sources`; offset correction is #18).
- `src/hydro_sources.py`: `resolve_hydro()` = NHD when 3DEP covers the site, else OSM.
  `OsmSource`: Overpass (waterway=river|stream|canal|drain|ditch, natural=water ways+relations,
  coastline) cached in `data/raw/osm`; HydroRIVERS per region cached in `data/raw/hydrorivers`
  (region from lat/lon); order = **NHD-equivalent order from drainage area** (`order_from_area`,
  calibrated on Chattanooga), Strahler kept in `strahler`; discharge `DIS_AV_CMS` in
  `discharge_cms` drives channel width/depth by hydraulic geometry (w = 4.8 sqrt(Q), d = 0.35 Q^0.3)
  where present; direction from OSM vertex order, flipped when the DEM disagrees by > 1 m,
  `flowdir` 0 when < 0.5 m; `culvert` (tunnel/culvert/covered) rows are never burned and never
  get sources; `intermittent` burns at half depth; sea polygon from DEM <= 0.5 m touching the
  edge when a coastline way exists. Matching to HydroRIVERS uses the way's mid-body (25/50/75 %
  points within 300 m) so tributary mouths do not inherit the main river's order.
- Reference water surface = highest-order water in the playable (polygon crossed by the top
  order, else p10 surface along top-order flowlines), never simply the largest pond.
- Border-river crossings: parallel channels within 400 m (same direction) collapse to one;
  in/out pairs within 150 m (a meander nicking the edge) are dropped.
- `bench/sites.json` + `make_map.py --site <slug>`. Chisinau builds from cop30 + osm in ~50 s.
- Cache sidecars are now `<key>.meta.json` (a `.json` blob used to be overwritten by its own meta).

## Benchmark (#19; 2026-09-05)
- `python tools/bench.py run [--only a,b] [--publish]` builds every site in `bench/sites.json`
  as `out/bench_<slug>/`, appends a scorecard to `bench/results/<slug>.json` (last 50 runs, keyed
  by commit), writes 600 px thumbnails to `bench/thumbs/`, rewrites `bench/results.md`
  (non-US first). `compare <old results dir>` flags drift (buildable +-2 pts, height scale, source
  count, seam x2, source change); `check` tests the latest run against `expected` ranges in
  sites.json; `expect [--force]` seeds ranges from the latest run with generous margins
  (`reviewed: false` until a human has looked at the QA sheet).
- Manifest now carries `timings_s` per stage, `downloaded` bytes/files, `slope_histogram`.
- First full run (commit ba376b4): all 10 build. Findings fixed on the spot: Lviv 8 -> 1 source
  for the culverted Poltva (reaches of one river deduped), CJK/Cyrillic names needed a font
  fallback (`src/fonts.py`), Lagos sea zeros counted as terracing. Known open: DSM building
  speckle in Pune/Lagos/Bogota/Uji (#18); Uji/Turin run on cop30 until national DTMs are
  dropped into `data/local/`; benchmark maps are NOT published to the maps repo (LFS quota).
- USGS 3DEP can be slow (60-75 s per 2048 px tile at times); a LiDAR site costs ~300 MB and
  10-20 min on first run, then it is cached.

## Data sources (free)
- **Elevation (primary):** USGS 3DEP ImageServer, no key —
  `https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage`
  (bbox, size, `format=tiff`, in/out SR). Prefer 1 m LiDAR, fall back to 1/3 arc-sec (~10 m).
- **Elevation (alt):** OpenTopography API (free key).
- **Hydrography:** NHDPlus HR MapServer, no key —
  `https://hydro.nationalmap.gov/arcgis/rest/services/NHDPlus_HR/MapServer` (flowlines + waterbodies, need stream order).
- **Bathymetry (coastal):** NOAA CUDEM; GEBCO coarse fallback.
- **Land cover:** NLCD (MRLC). **Soils:** gSSURGO / Soil Data Access → fertile land.
- **Minerals:** USGS MRDS + State Geologic Map Compilation → ore / oil.

## Pipeline correctness rules (acceptance criteria)
1. **Reproject before resampling.** Local UTM (metric CRS), then resample to exactly 3.5 m/px.
   Resampling in WGS84 degrees = horizontally stretched map.
2. **One normalization for both heightmaps.** min/max over the union of playable + world
   extents; one height scale for both. Otherwise a cliff at the playable border.
3. **Burn river channels.** DEMs record the water surface. Carve channels from NHD flowlines,
   width/depth keyed to stream order. Highest-impact step.
4. **Decide sea level explicitly.** Choose water-surface elevation, offset DEM so it lands there, report it.
Also: de-terrace integer-metre DEMs with dithering or bilateral filter (never global Gaussian);
vertical exaggeration parameter (default 1.0, try 1.2–1.5); report % playable area under 10% slope
(below ~40% buildable is frustrating).

## QA loop
Every run emits one contact-sheet PNG (≤ ~2000 px): playable hillshade, world hillshade with
playable footprint outlined, slope/buildability heatmap, mid-map cross-section, text panel
(min/max elev, relief, **exact height scale for the editor**, water surface elev, % buildable,
source DEM resolution). Print the height scale prominently in the console.

## Tool shape
```
python make_map.py --center 35.0456,-85.3097 --name chattanooga --exaggeration 1.0
python make_map.py --bbox <minx,miny,maxx,maxy> --name foo --sea-level 200
```
Outputs `out/<name>/`: `<name>_heightmap.png`, `<name>_worldmap.png`, `<name>_qa.png`,
`<name>_manifest.json` (bbox, CRS, height scale, sea level, source URLs, stats), resource masks (256²).
Layout: `src/` modules (fetch, reproject, hydro, normalize, export, qa); thin `make_map.py` CLI;
`data/raw/` and `out/` gitignored.

## First target
Chattanooga, TN — centre 35.0456, -85.3097 (Lookout Mountain ~500 m relief vs Tennessee River,
good LiDAR, big meandering river to prove channel burning).

## Stage log
- Stage 0 (2026-09-05): env bootstrapped, versions verified, CLAUDE.md written. DONE.
- Stage 1 (2026-09-05): spec verified (see note above); `src/spec.py`, `src/export.py`,
  `tests/test_export.py` (run `.\.venv\Scripts\python.exe -m pytest -q` from the project root (PowerShell needs the `.\` prefix)). pytest installed. DONE.
- Stage 2 (2026-09-05): `src/geo.py` (Site, UTM, exact footprints), `src/cache.py`, `src/fetch.py`
  (3DEP tiled export + NHDPlus HR paged queries), `tools/fetch_site.py` driver. Chattanooga cached
  (~500 MB in data/raw). DONE. Learned:
  - 3DEP ImageServer: max 8000 px/tile, we use 2048; accepts bboxSR/imageSR=UTM and returns a
    georeferenced GeoTIFF, so reprojection happens server-side (bilinear) into metric pixels and we
    never resample in degrees. Catalog `LowPS` (Web Mercator m) × cos(lat) ≈ ground resolution.
  - Chattanooga finest source is ~0.8 m LiDAR (TN_HamiltonCounty_B25, TN_27County_blk4_2015,
    GA_Statewide_2018); playable fetched at 1.75 m (2× oversample), world at 14 m direct.
  - NHDPlus HR layers: 3 NetworkNHDFlowline (`streamorde`), 8 NHDArea, 9 NHDWaterbody. Through
    Chattanooga the Tennessee River is an **NHDArea StreamRiver polygon** (ftype 460, 10.7 km² in
    the playable); the reservoirs up/downstream (Nickajack, Chickamauga) are NHDWaterbody polygons.
    Channel burning uses both polygon layers for width and stream-order widths for creeks.
  - `--bbox` input only sets the centre; the CS2 footprint is always exactly 14.336/57.344 km.
  - NHD cache keys include `outFields`; keep the field list identical across callers or it re-downloads.
- Stage 3 (2026-09-05): `src/terrain.py` (block downsample, nodata fill, terracing detect +
  edge-preserving deterrace, slope), `src/hydro.py` (channel burning), `src/normalize.py`
  (sea level / exaggeration / one height scale), `src/pipeline.py`, thin `make_map.py`. DONE.
  Chattanooga result: height scale **610 m**, water surface 193.3 m real (= Nickajack normal pool
  193.2 m, so detection works) -> 63 m in-game, 50.6 % of land under 10 % slope, 6.2 % water.
  Design decisions:
  - Water surface = per-polygon smoothed DEM (masked mean, 120 m window, never above the DEM);
    depth keyed to the highest-order flowline through the polygon (order 9 -> 12 m); parabolic
    taper 60 m from the bank. Creeks: buffered flowlines, width/depth by order (`HydroParams`).
  - Sea level default = lowest value keeping every pixel of BOTH maps >= 5 m above pixel 0.
    `--sea-level` below that is an error naming the minimum. Exaggeration pivots on the water surface.
  - Height scale = ceil(union max * 1.02 / 10) * 10. World centre 1024² is overwritten by the
    downsampled playable after quantization (seam before overwrite was 0.39 m mean).
  - Terracing: fraction of integer-valued pixels > 0.5 triggers deterrace. LiDAR sites (0.02) skip it.
- Stage 4 (2026-09-05): `src/qa.py` contact sheet (2000 px): playable hillshade with water tint and
  section lines, world hillshade with footprint, slope classes (one-hue ramp + water), two centre
  cross-sections, text panel led by the height scale. Written by make_map.py as `<name>_qa.png`. DONE.
- Stage 5 (2026-09-05): CLI polish. `--water-surface` override, `--bbox`/`--center` accept
  leading-negative values (argparse fold), manifest gains `sources` (URLs, cache paths) and `run`
  (argv, timestamp, git commit). Slope/buildability now computed on **in-game** metres so
  exaggeration changes it (x1.0: 50.6 %, x1.3: 44.7 %). README.md added. DONE.
  Variants built: `chatt_sea200` (bbox form, river at 200 m, scale 750), `chatt_x13` (scale 790).
- Stage 6: resource masks (NLCD, gSSURGO, MRDS) = issue #8.
- Guide sheet (#11, 2026-09-05): `src/guide.py` = `Placement` record (kind, px, elev, label,
  why, params, geometry), `SYMBOLS` (Okabe-Ito colours + distinct marker per kind, groups: water
  sources / resources / outside connections / utilities / routes), `guide_sheet()` renders
  `<name>_guide.png` (hillshade, 1 km grid, N/E/S/W, numbered symbols, key, callout list) and
  `write_placements()` writes `<name>_placements.json/.md`. make_map.py emits all three every run;
  publish copies them. `Result.placements` is where producers (#12 water, #13 resources, #14
  connections) append records. `tools/demo_guide.py` renders every symbol for review.
  Coordinates: `xy_m` from the SW corner (x east, y north), `xy_center_m` relative to the centre.
- Water sources (#12, supersedes #5; 2026-09-05): `src/water_sources.py` `propose_water_sources()`.
  Border river = order >= 6 flowline crossing the playable edge, in/out from NHD vertex order
  (`flowdir` 1 = digitised downstream; confidence noted when 0), level = smoothed water surface
  at the crossing from the un-burned DEM in in-game metres. Stream = order 4-5 creek entering at
  the edge, headwater inside (`startflag`), or upstream end inside; ranked by `totdasqkm`, cap 8.
  Lake = polygon >= 0.5 km² wholly inside and not crossed by an order >= 6 river. Border sea from
  NHDArea 445/312/493 touching the edge. Flowline fetch uses `FLOWLINE_FIELDS` (one list for all
  callers; changing it invalidates the NHD cache). Chattanooga: 10 sources; the Tennessee crosses
  the boundary 4 times (E in, N out, W in, W out), all at 63.0-63.4 m. Stage 4: QA sheet. Stage 5: CLI. Stage 6: resources.

## Standards

Before you change anything here, or file an issue or pull request, read
[docs/standards/public-standards.md](docs/standards/public-standards.md). It covers secrets, protecting this repo,
agents, issues, code, and what to do after a break-in.

That file is a copy, so don't edit it here. Ask Giddy to change the original.

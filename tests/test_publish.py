import copy
import json
import shutil
import subprocess

import numpy as np
import pytest

from src.export import write_heightmap
import src.publish
from src.publish import (map_hash, folder_name, branch_name, display_name, hash_inputs, publish,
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
        "dem_source": {"finest_ground_m": 0.82, "finest_name": "GA"},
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


def test_dry_run_writes_nothing(tmp_path, ramp):
    out = make_out(tmp_path, ramp)
    repo = make_repo(tmp_path)
    r = publish(out, repo, push=False, dry_run=True, progress=lambda *_: None)
    assert r.commit is None and not r.folder.exists()
    assert subprocess.run(["git", "status", "--porcelain"], cwd=repo, text=True, capture_output=True).stdout == ""


# ----------------------------------------------------------------------------
# publishing by pull request: real git, with a stand-in for GitHub
# ----------------------------------------------------------------------------
def git(where, *args):
    return subprocess.run(["git", *args], cwd=where, text=True, capture_output=True, check=True).stdout.strip()


class Hub:
    """A bare repo that refuses pushes to main, as branch protection does, and a list of pull requests."""

    def __init__(self, tmp_path):
        self.bare, self.pulls, self.fail_create, self.merges = tmp_path / "hub.git", [], False, 0
        self.repo = make_repo(tmp_path)
        git(tmp_path, "clone", "-q", "--bare", str(self.repo), str(self.bare))
        git(self.repo, "remote", "add", "origin", str(self.bare))
        hook = self.bare / "hooks" / "update"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text('#!/bin/sh\n[ "$1" != refs/heads/main ]\n', newline="\n")
        hook.chmod(0o755)

    def gh(self, repo, *args):
        head = args[args.index("--head") + 1]
        if args[:2] == ("pr", "list"):
            return "\n".join(p["url"] for p in self.pulls if p["head"] == head and p["open"])
        assert args[:2] == ("pr", "create") and args[args.index("--base") + 1] == "main"
        if self.fail_create:
            raise PublishError("gh pr create failed")
        self.pulls.append({"head": head, "open": True, "url": f"https://example.test/pull/{len(self.pulls) + 1}"})
        return self.pulls[-1]["url"]

    def merge(self, pull):
        """Squash merge that leaves the branch behind. Fails on a conflict."""
        self.merges += 1
        work = self.bare.parent / f"merge{self.merges}"
        git(self.bare.parent, "clone", "-q", str(self.bare), str(work))
        git(work, "merge", "-q", "--squash", "origin/" + pull["head"])
        git(work, "commit", "-q", "-m", "merged")
        git(self.bare, "fetch", "-q", str(work), "main:main")
        pull["open"] = False


@pytest.fixture
def hub(tmp_path, monkeypatch):
    h = Hub(tmp_path)
    monkeypatch.setattr(src.publish, "_gh", h.gh)
    monkeypatch.setattr(src.publish, "verify_heightmap", lambda path: None)
    which = shutil.which
    monkeypatch.setattr(src.publish.shutil, "which", lambda name: "gh" if name == "gh" else which(name))
    return h


def small_out(where, name="chattanooga", scale=610.0):
    out = where / "out" / name
    out.mkdir(parents=True)
    for part in ("heightmap", "worldmap", "qa"):
        (out / f"{name}_{part}.png").write_bytes(b"png")
    m = base_manifest(name, **{"vertical.height_scale_m": scale})
    (out / f"{name}_manifest.json").write_text(json.dumps(m))
    return out


def quiet(*_):
    pass


def test_branch_name():
    m = base_manifest("x", display_name="São Paulo")
    assert branch_name(m) == f"map/sao-paulo-{map_hash(m)}"


def test_publish_opens_a_pull_request_and_leaves_the_checkout_alone(tmp_path, hub):
    git(hub.repo, "switch", "-q", "-c", "mine")
    before = (git(hub.repo, "rev-parse", "HEAD"), git(hub.repo, "branch"))
    main = git(hub.bare, "rev-parse", "main")
    r = publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)
    branch = branch_name(base_manifest())
    assert (r.pushed, r.pull_request) == (True, "https://example.test/pull/1") and r.pull_request in r.summary()
    assert git(hub.bare, "rev-parse", "main") == main
    assert git(hub.bare, "rev-list", "--count", f"main..{branch}") == "1"
    changed = git(hub.bare, "diff", "--name-only", f"main...{branch}").splitlines()
    assert "README.md" in changed and f"{r.folder.name}/Chattanooga_heightmap.png" in changed
    assert (git(hub.repo, "rev-parse", "HEAD"), git(hub.repo, "branch")) == before
    assert git(hub.repo, "status", "--porcelain") == "" and len(git(hub.repo, "worktree", "list").splitlines()) == 1


def test_publishing_again_updates_the_open_pull_request(tmp_path, hub):
    publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)
    r = publish(small_out(tmp_path / "b", scale=700.0), hub.repo, progress=quiet)
    branch = branch_name(base_manifest())
    assert r.pull_request == "https://example.test/pull/1" and len(hub.pulls) == 1
    assert git(hub.bare, "rev-list", "--count", f"main..{branch}") == "1"
    assert "**700 m**" in git(hub.bare, "show", f"{branch}:README.md")


def test_a_failed_pull_request_can_be_retried(tmp_path, hub):
    hub.fail_create = True
    with pytest.raises(PublishError, match="gh pr create"):
        publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)
    assert len(git(hub.repo, "worktree", "list").splitlines()) == 1
    hub.fail_create = False
    assert publish(small_out(tmp_path / "b"), hub.repo, progress=quiet).pull_request


def test_after_a_merge(tmp_path, hub):
    publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)
    publish(small_out(tmp_path / "b", "lviv"), hub.repo, progress=quiet)
    hub.merge(hub.pulls[0])
    # the merged map is unchanged, so nothing new is opened
    r = publish(small_out(tmp_path / "c"), hub.repo, progress=quiet)
    assert (r.pushed, r.pull_request, len(hub.pulls)) == (False, None, 2)
    # the other map's index row now conflicts, and publishing it again clears that
    with pytest.raises(subprocess.CalledProcessError, match="'merge', '-q', '--squash'"):
        hub.merge(hub.pulls[1])
    publish(small_out(tmp_path / "d", "lviv"), hub.repo, progress=quiet)
    hub.merge(hub.pulls[1])
    index = git(hub.bare, "show", "main:README.md")
    assert "[Chattanooga - " in index and "[Lviv - " in index and len(hub.pulls) == 2
    # the leftover branch of a merged map is used again
    r = publish(small_out(tmp_path / "e", scale=700.0), hub.repo, progress=quiet)
    assert r.pull_request == "https://example.test/pull/3"


def test_commits_added_by_hand_are_not_replaced(tmp_path, hub):
    publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)
    branch = branch_name(base_manifest())
    git(tmp_path, "clone", "-q", "-b", branch, str(hub.bare), "other")
    (tmp_path / "other" / "note.txt").write_text("by hand")
    git(tmp_path / "other", "add", "-A")
    git(tmp_path / "other", "commit", "-q", "-m", "note")
    git(tmp_path / "other", "push", "-q")
    tip = git(hub.bare, "rev-parse", branch)
    with pytest.raises(PublishError, match="didn't make"):
        publish(small_out(tmp_path / "b", scale=700.0), hub.repo, progress=quiet)
    assert git(hub.bare, "rev-parse", branch) == tip


def test_publish_needs_gh(tmp_path, hub, monkeypatch):
    monkeypatch.setattr(src.publish.shutil, "which", lambda name: None)
    with pytest.raises(PublishError, match="gh isn't installed"):
        publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)


def test_pull_request_with_lfs(tmp_path, hub):
    if subprocess.run(["git", "lfs", "version"], capture_output=True).returncode != 0:
        pytest.skip("git-lfs not installed")
    git(hub.repo, "lfs", "install", "--local")
    git(hub.repo, "lfs", "track", "*_heightmap.png", "*_worldmap.png")
    git(hub.repo, "add", ".gitattributes")
    git(hub.repo, "commit", "-q", "-m", "lfs")
    git(hub.bare, "fetch", "-q", str(hub.repo), "main:main")
    publish(small_out(tmp_path / "a"), hub.repo, progress=quiet)
    hub.merge(hub.pulls[0])
    # the first map is only a pointer in the temporary checkout, and must stay as it was
    publish(small_out(tmp_path / "b", "lviv"), hub.repo, progress=quiet)
    branch = branch_name(base_manifest("lviv"))
    changed = git(hub.bare, "diff", "--name-only", f"main...{branch}").splitlines()
    assert not [f for f in changed if f.startswith("Chattanooga")]
    blob = git(hub.bare, "show", f"{branch}:{folder_name(base_manifest('lviv'))}/Lviv_heightmap.png")
    assert blob.startswith("version https://git-lfs.github.com/spec/v1")

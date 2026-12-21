"""OrcaSlicer builds for this machine's OS, unpacked once into the cache and shared by its runners.

    <cache>/builds/<date>-<commit>/      a nightly (or <tag>/ for a stable release)
        app/                             the app: the AppImage extracted (Linux, no FUSE needed), the .app
                                         copied out of the dmg (macOS), the portable zip unpacked (Windows)
        harness/tools/mcp/orca_mcp.py    the MCP harness at the build's commit
        harness/resources/profiles       the app's own profiles, where the harness looks for them
        build.json                       what it is and where its binary is
    <cache>/builds/latest-<os>-<arch>.json   which nightly is the newest here

Names are short on purpose: Windows paths stop at 260 characters, and the profiles folder is deep.
A run takes one build at its start (ORCAMON_BUILD), so a newer nightly fetched by another runner in the
middle of the run changes nothing for it.
"""

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from . import cache, common, github

TAG = "nightly-builds"
NIGHTLY_ASSETS = {
    ("Linux", "X64"): "OrcaSlicer_Linux_AppImage_Ubuntu2404_nightly.AppImage",
    ("Linux", "ARM64"): "OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_nightly.AppImage",
    ("macOS", "X64"): "OrcaSlicer_Mac_universal_nightly.dmg",
    ("macOS", "ARM64"): "OrcaSlicer_Mac_universal_nightly.dmg",
    ("Windows", "X64"): "OrcaSlicer_Windows_x64_nightly_portable.zip",
    ("Windows", "ARM64"): "OrcaSlicer_Windows_arm64_nightly_portable.zip",
}
NAME_RE = re.compile(r"^(\d{8}-\d{4}-[0-9a-f]{7}|v?\d+(\.\d+)*([-.][A-Za-z0-9.]+)?)$")


class Skip(Exception):
    """No new nightly this time; the reason is logged and the newest one here is used."""


class Build:
    def __init__(self, folder):
        self.folder = folder
        self.name = os.path.basename(folder)
        info = common.read_json(os.path.join(folder, "build.json"), {}) or {}
        self.commit = info.get("commit")
        self.asset = info.get("asset")
        self.bin = os.path.join(folder, info.get("bin", ""))
        self.harness = os.path.join(folder, "harness", "tools", "mcp", "orca_mcp.py")

    def __repr__(self):
        return f"Build({self.name})"


def app_repo():
    return os.environ.get("ORCAMON_APP_REPO") or "OrcaSlicer/OrcaSlicer"


def builds_dir():
    return cache.path("builds")


def latest_pointer():
    return os.path.join(builds_dir(), f"latest-{common.this_os()}-{common.this_arch()}.json")


def available():
    """The builds unpacked here, oldest name first."""
    d = builds_dir()
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n, "build.json")))


def get(name=None):
    """A build that is here: the one named, else ORCAMON_BUILD (the run's), else the newest nightly."""
    name = name or os.environ.get("ORCAMON_BUILD") or (common.read_json(latest_pointer(), {}) or {}).get("name")
    if not name or not NAME_RE.match(name) or not os.path.isfile(os.path.join(builds_dir(), name, "build.json")):
        raise SystemExit(f"no build {name!r} here; `orcamon-app builds` lists them, "
                         "`orcamon-app fetch-release v2.5.4` fetches a stable release")
    return Build(os.path.join(builds_dir(), name))


# ---- which build -------------------------------------------------------------------------------

def tag_commit(repo, tag):
    """(commit, tag date). An annotated tag's date is when it was moved; a lightweight tag has none."""
    ref = github.get(f"repos/{repo}/git/ref/tags/{tag}")
    obj = ref["object"]
    if obj["type"] == "tag":
        t = github.get(f"repos/{repo}/git/tags/{obj['sha']}")
        return t["object"]["sha"], common.parse_iso(t["tagger"]["date"])
    return obj["sha"], None


def nightly_name(asset, commit, tag_date):
    """The folder name for this nightly, or Skip. The build workflow uploads the asset a moment before it
    moves the tag, so the commit is trusted only when the tag is at least as new as the asset."""
    if asset.get("state") != "uploaded":
        raise Skip("the nightly asset is still uploading")
    updated = common.parse_iso(asset["updated_at"])
    if tag_date is not None and tag_date < updated:
        raise Skip("the nightly tag hasn't moved to the new build yet")
    return f"{updated:%Y%m%d-%H%M}-{commit[:7]}"


def release_asset(release, os_name=None, arch=None):
    """A stable release's asset for this OS: the AppImage (Ubuntu 24.04 first), the dmg, the portable zip."""
    os_name, arch = os_name or common.this_os(), arch or common.this_arch()
    names = [a for a in release.get("assets", []) if a.get("name")]
    if os_name == "Linux":
        cands = [a for a in names if a["name"].endswith(".AppImage") and "Linux" in a["name"]
                 and (("aarch64" in a["name"]) == (arch == "ARM64"))]
        cands.sort(key=lambda a: ("Ubuntu2404" not in a["name"], "Ubuntu" not in a["name"], a["name"]))
    elif os_name == "macOS":
        cands = [a for a in names if a["name"].endswith(".dmg") and "Mac" in a["name"]
                 and "profile_validator" not in a["name"]]
        cands.sort(key=lambda a: ("universal" not in a["name"], ("arm64" in a["name"]) != (arch == "ARM64")))
    else:
        want = "arm64" if arch == "ARM64" else "x64"
        cands = [a for a in names if a["name"].endswith("portable.zip") and want in a["name"]]
    if not cands:
        raise Skip(f"release {release.get('tag_name')} has nothing for {os_name} {arch}")
    return cands[0]


# ---- unpacking -----------------------------------------------------------------------------------

def _unpack_linux(asset_file, app):
    os.chmod(asset_file, 0o755)
    work = os.path.dirname(asset_file)
    p = subprocess.run([asset_file, "--appimage-extract"], cwd=work, capture_output=True, timeout=900,
                       env=common.without(os.environ, common.CLAUDE_SECRETS + common.GITHUB_SECRETS))
    if p.returncode != 0:
        raise OSError(f"--appimage-extract failed: {p.stderr[-300:].decode('utf-8', 'replace')}")
    os.replace(os.path.join(work, "squashfs-root"), app)
    return "AppRun", os.path.join("resources", "profiles")


def _unpack_macos(asset_file, app):
    mnt = tempfile.mkdtemp(prefix="dmg-", dir=os.path.dirname(asset_file))
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-noautoopen", "-mountpoint", mnt, asset_file],
                   check=True, capture_output=True, timeout=600)
    try:
        bundles = [n for n in os.listdir(mnt) if n.endswith(".app")]
        if not bundles:
            raise OSError("the dmg holds no .app")
        os.makedirs(app)
        subprocess.run(["ditto", os.path.join(mnt, bundles[0]), os.path.join(app, bundles[0])],
                       check=True, capture_output=True, timeout=900)
    finally:
        subprocess.run(["hdiutil", "detach", mnt, "-force"], capture_output=True, timeout=120)
    contents = os.path.join(bundles[0], "Contents")
    with open(os.path.join(app, contents, "Info.plist"), "rb") as f:
        exe = plistlib.load(f).get("CFBundleExecutable") or "OrcaSlicer"
    return os.path.join(contents, "MacOS", exe), os.path.join(contents, "Resources", "profiles")


def _unpack_windows(asset_file, app):
    with zipfile.ZipFile(asset_file) as z:
        for name in z.namelist():
            if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                raise OSError(f"unsafe path in the zip: {name}")
        z.extractall(app)
    exes = [os.path.join(d, f) for d, _, fs in os.walk(app) for f in fs if f.lower() == "orca-slicer.exe"]
    if not exes:
        raise OSError("the zip holds no orca-slicer.exe")
    exe = os.path.relpath(min(exes, key=len), app)
    return exe, os.path.join(os.path.dirname(exe), "resources", "profiles")


def link_dir(target, link):
    """A link to a folder: a symlink, else (Windows without the right) a junction, else a copy."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except OSError:
        if sys.platform != "win32":
            raise
    try:
        import _winapi
        _winapi.CreateJunction(target, link)
    except (ImportError, OSError):
        shutil.copytree(target, link)


def install(name, url, commit, asset_name, size=None, digest=None):
    """Unpack a build into <cache>/builds/<name> unless it is there; returns the Build."""
    final = os.path.join(builds_dir(), name)
    if os.path.isfile(os.path.join(final, "build.json")):
        return Build(final)
    with cache.lock(f"builds-{name}"):
        if os.path.isfile(os.path.join(final, "build.json")):
            return Build(final)
        os.makedirs(builds_dir(), exist_ok=True)
        if os.path.isdir(final):  # a fetch that died half-way (no build.json): start over
            shutil.rmtree(final)
        tmp = tempfile.mkdtemp(prefix=f".{name}-", dir=builds_dir())
        try:
            common.log(f"downloading {asset_name} ({(size or 0) >> 20} MB) as build {name}")
            sha = digest.split(":", 1)[1] if digest and digest.startswith("sha256:") else None
            asset_file = cache.fetch(url, os.path.join(tmp, "dl", asset_name), size=size, sha256=sha, timeout=600)
            unpack = {"Linux": _unpack_linux, "macOS": _unpack_macos, "Windows": _unpack_windows}[common.this_os()]
            exe, profiles = unpack(asset_file, os.path.join(tmp, "app"))
            shutil.rmtree(os.path.join(tmp, "dl"), ignore_errors=True)
            cache.fetch(f"https://raw.githubusercontent.com/{app_repo()}/{commit}/tools/mcp/orca_mcp.py",
                        os.path.join(tmp, "harness", "tools", "mcp", "orca_mcp.py"))
            os.makedirs(os.path.join(tmp, "harness", "resources"))
            os.replace(tmp, final)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        # The profiles are linked once the build is in its final folder (a Windows junction needs the
        # final path). build.json comes last: its presence is what says the build is complete.
        link_dir(os.path.join(final, "app", profiles), os.path.join(final, "harness", "resources", "profiles"))
        common.write_json(os.path.join(final, "build.json"), {
            "name": name, "commit": commit, "asset": asset_name, "bin": os.path.join("app", exe),
            "os": common.this_os(), "arch": common.this_arch(), "fetched_at": common.iso(common.utcnow())})
    return Build(final)


# ---- the commands --------------------------------------------------------------------------------

def nightly():
    """The newest nightly for this OS, fetched if it isn't here; the newest one here when GitHub has
    nothing new or can't be reached."""
    asset_name = os.environ.get("ORCAMON_ASSET") or NIGHTLY_ASSETS.get((common.this_os(), common.this_arch()))
    try:
        release = github.get(f"repos/{app_repo()}/releases/tags/{TAG}")
        asset = next((a for a in release.get("assets", []) if a.get("name") == asset_name), None)
        if not asset:
            raise Skip(f"the nightly release has no {asset_name}")
        commit, tag_date = tag_commit(app_repo(), TAG)
        name = nightly_name(asset, commit, tag_date)
        build = install(name, asset["browser_download_url"], commit, asset_name, asset.get("size"), asset.get("digest"))
        common.write_json(latest_pointer(), {"name": build.name})
    except (Skip, github.GitHubError, OSError, subprocess.SubprocessError) as e:
        common.log(f"no new nightly: {e}")
        build = get()  # the newest one here, or SystemExit
    cache.touch(build.folder)
    return build


def release(tag):
    """A stable release (v2.5.4), fetched if it isn't here."""
    if not re.fullmatch(r"v?\d+(\.\d+)*([-.][A-Za-z0-9.]+)?", tag):
        raise SystemExit(f"not a release tag: {tag}")
    rel = github.get(f"repos/{app_repo()}/releases/tags/{tag}")
    asset = release_asset(rel)
    commit, _ = tag_commit(app_repo(), tag)
    build = install(tag, asset["browser_download_url"], commit, asset["name"], asset.get("size"), asset.get("digest"))
    cache.touch(build.folder)
    return build


def cleanup():
    """Remove builds unused for ORCAMON_KEEP_BUILD_DAYS (7) days, but never the newest nightly."""
    latest = {(common.read_json(os.path.join(builds_dir(), f), {}) or {}).get("name")
              for f in (os.listdir(builds_dir()) if os.path.isdir(builds_dir()) else []) if f.startswith("latest-")}
    gone = cache.cleanup("builds", common.env_int("ORCAMON_KEEP_BUILD_DAYS", 7), keep=latest)
    for name in gone:
        common.log(f"removed build {name}, unused for a while")
    return gone


def describe(build):
    return json.dumps({"name": build.name, "commit": build.commit, "asset": build.asset})

"""The tools a run needs, fetched once per machine: Claude Code, gh, Python libraries, OrcaSlicer's source
and the OrcaSlicer MCP skill.

- Claude Code: the one installed for the runner's account when there is one (ORCAMON_CLAUDE_VERSION
  pins a version), else installed with Anthropic's official installer. Under a machine-wide lock, so
  runners on one machine never install at once.
- gh, for Claude's lookups on GitHub: the one on PATH when it is new enough, else a pinned release from
  GitHub, checked against the release's checksums, in the cache.
- A Python with Pillow and NumPy for Claude's scripts, which measure screenshots and G-code: a virtual
  environment of the runner's Python, in the cache. Only Claude uses it; orcamon itself needs no library.
- OrcaSlicer's source at the nightly's commit, for Claude to read: the code, the system profiles and the
  tests, in the cache.
- The orcaslicer-mcp-skills skill: the repository at ORCAMON_MCP_SKILLS_REF (main), by commit, in the cache.
"""

import hashlib
import http.client
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib

from . import builds, cache, common, github

GH_VERSION = "2.108.0"
GH_MIN = (2, 99)
MCP_SKILLS_REPO = "OrcaSlicer/orcaslicer-mcp-skills"
PYTHON_LIBS = {"PIL": "pillow>=11,<14", "numpy": "numpy>=2,<3"}  # by the name a script imports
READY = "ready"
SOURCE_FOLDERS = ("src/", "resources/profiles/", "tests/", "tools/", "scripts/", "docs/")
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
EXE = ".exe" if sys.platform == "win32" else ""


def clean_env():
    """The environment for a program this module runs (an installer, a --version probe): no tokens, and no
    files the runner reads after the step."""
    return common.without(os.environ, common.CLAUDE_SECRETS + common.GITHUB_SECRETS + common.STEP_FILES)


def version_of(cmd):
    """(major, minor, patch) that `cmd --version` prints, or None."""
    try:
        p = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=60, env=clean_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = VERSION_RE.search(p.stdout or "")
    return tuple(int(x) for x in m.groups()) if p.returncode == 0 and m else None


def _version_str(v):
    return ".".join(map(str, v)) if v else "none"


# ---- Claude Code ---------------------------------------------------------------------------------

def _claude_candidates(want):
    home = os.path.expanduser("~")
    out = [shutil.which("claude"), os.path.join(home, ".local", "bin", "claude" + EXE)]
    if want:  # the native installer keeps each version it installed
        out.append(os.path.join(home, ".local", "share", "claude", "versions", want + EXE))
    return [c for c in out if c and os.path.isfile(c)]


def _find_claude(want):
    for c in _claude_candidates(want):
        v = version_of(c)
        if v and (not want or _version_str(v) == want):
            return c
    return None


def install_claude(target):
    """Run Anthropic's installer for target (stable, latest or a version)."""
    url = "https://claude.ai/install.ps1" if sys.platform == "win32" else "https://claude.ai/install.sh"
    with tempfile.TemporaryDirectory() as tmp:
        script = cache.fetch(url, os.path.join(tmp, os.path.basename(url)))
        if sys.platform == "win32":
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                   f"& ([scriptblock]::Create((Get-Content -Raw -LiteralPath '{script}'))) {target}"]
        else:
            cmd = ["bash", script, target]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=900, env=clean_env())
    if p.returncode != 0:
        common.die(f"installing Claude Code failed: {(p.stderr or p.stdout).strip()[-300:]}")


def claude():
    """The claude command for this run."""
    if os.environ.get("ORCAMON_CLAUDE"):
        return os.environ["ORCAMON_CLAUDE"]
    want = (os.environ.get("ORCAMON_CLAUDE_VERSION") or "").strip()
    found = _find_claude(want)
    if found:
        return found
    with cache.lock("claude-install"):
        found = _find_claude(want)
        if not found:
            common.log(f"installing Claude Code {want or 'stable'}")
            install_claude(want or "stable")
            found = _find_claude(want)
    if not found:
        common.die("Claude Code isn't installed, and its installer didn't leave it in ~/.local/bin")
    return found


# ---- gh ------------------------------------------------------------------------------------------

def gh_asset(version, os_name=None, arch=None):
    os_name, arch = os_name or common.this_os(), arch or common.this_arch()
    a = "arm64" if arch == "ARM64" else "amd64"
    if os_name == "Linux":
        return f"gh_{version}_linux_{a}.tar.gz"
    if os_name == "macOS":
        return f"gh_{version}_macOS_{a}.zip"
    return f"gh_{version}_windows_{a}.zip"


def _extract(archive, dest, only=None):
    """Unpack archive into dest, refusing a path that leaves it. only: the folders to take from a source
    archive of GitHub's, which holds everything in one folder of its own."""
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
                    raise OSError(f"unsafe path in {os.path.basename(archive)}: {name}")
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            members = [m for m in t.getmembers() if not only or m.name.partition("/")[2].startswith(only)]
            try:
                t.extractall(dest, members, filter="data")
            except TypeError:  # a Python without extraction filters
                for m in members:
                    if m.name.startswith("/") or ".." in m.name.split("/") or m.issym() or m.islnk():
                        raise OSError(f"unsafe path in {os.path.basename(archive)}: {m.name}")
                t.extractall(dest, members)


def gh():
    """The gh command for Claude's lookups."""
    if os.environ.get("ORCAMON_GH"):
        return os.environ["ORCAMON_GH"]
    on_path = shutil.which("gh")
    if on_path and (version_of(on_path) or (0,)) >= GH_MIN:
        return on_path
    version = os.environ.get("ORCAMON_GH_VERSION") or GH_VERSION
    folder = cache.path("tools", f"gh-{version}")
    exe = os.path.join(folder, "gh" + EXE)
    if os.path.isfile(exe):
        return exe
    with cache.lock(f"gh-{version}"):
        if os.path.isfile(exe):
            return exe
        asset = gh_asset(version)
        base = f"https://github.com/cli/cli/releases/download/v{version}/"
        with tempfile.TemporaryDirectory(dir=cache.root()) as tmp:
            sums = cache.fetch(base + f"gh_{version}_checksums.txt", os.path.join(tmp, "checksums.txt"))
            with open(sums, encoding="utf-8") as f:
                digest = next((ln.split()[0] for ln in f if ln.strip().endswith(asset)), None)
            if not digest:
                common.die(f"gh {version} has no {asset}")
            archive = cache.fetch(base + asset, os.path.join(tmp, asset), sha256=digest)
            _extract(archive, os.path.join(tmp, "x"))
            found = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(tmp, "x")) for f in fs if f == "gh" + EXE]
            if not found:
                common.die(f"no gh{EXE} in {asset}")
            os.makedirs(folder, exist_ok=True)
            shutil.move(found[0], exe)
            if not EXE:
                os.chmod(exe, 0o755)
    return exe


# ---- Python for Claude's scripts -----------------------------------------------------------------

def python():
    """The Python Claude's scripts run with: one with PYTHON_LIBS, or orcamon's own when that can't be had.
    Each runner's Python gets an environment of its own, as it leans on that Python's files. The file READY,
    written last, says it is complete. Nothing from an environment that was here already is run: an earlier run
    could have changed it, and here only Claude's commands may run what Claude could write."""
    if os.environ.get("ORCAMON_CLAUDE_PYTHON"):
        return os.environ["ORCAMON_CLAUDE_PYTHON"]
    spec = "\n".join([sys.version, sys.base_prefix, *PYTHON_LIBS.values()])
    name = "python-" + hashlib.sha256(spec.encode()).hexdigest()[:12]
    folder = cache.path("tools", name)
    exe = os.path.join(folder, *(("Scripts", "python.exe") if EXE else ("bin", "python")))
    ready = os.path.join(folder, READY)
    if os.path.isfile(ready):
        return exe
    env = dict(clean_env(), ORCAMON_MARK=common.current_run())  # triage ends what carries its run's mark
    try:
        with cache.lock(name):
            if os.path.isfile(ready):
                return exe
            common.rmtree(folder)
            if os.path.lexists(folder):
                raise OSError("what an earlier installation left can't be removed")
            # Wheels only: a source package would run its own build script here.
            for cmd in ([sys.executable, "-I", "-m", "venv", folder],
                        [exe, "-I", "-m", "pip", "--isolated", "--no-input", "--disable-pip-version-check", "install",
                         "--quiet", "--only-binary", ":all:", *PYTHON_LIBS.values()],
                        [exe, "-I", "-c", "import " + ", ".join(PYTHON_LIBS)]):
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=env)
                if p.returncode != 0:
                    raise OSError((p.stderr or p.stdout).strip()[-200:])
            common.write_text(ready, common.iso(common.utcnow()) + "\n")
            return exe
    except (OSError, subprocess.TimeoutExpired) as e:
        common.log(f"no Python libraries this run: {' '.join(str(e).split())}")
        return sys.executable


# ---- OrcaSlicer's source -------------------------------------------------------------------------

def source(build):
    """OrcaSlicer's source at the build's commit (SOURCE_FOLDERS of it), or None when it can't be had. It is
    marked as used while its lock is held, so another runner's cleanup sees it in use."""
    if not re.fullmatch(r"[0-9a-f]{40}", build.commit or ""):
        return None
    name = build.commit[:12]
    folder = cache.path("source", name)
    try:
        with cache.lock(f"source-{name}"):
            if not os.path.isdir(folder):
                with tempfile.TemporaryDirectory(dir=cache.root()) as tmp:
                    archive = cache.fetch(f"https://codeload.github.com/{builds.app_repo()}/tar.gz/{build.commit}",
                                          os.path.join(tmp, "source.tar.gz"), timeout=300)
                    _extract(archive, os.path.join(tmp, "x"), only=SOURCE_FOLDERS)
                    (top,) = os.listdir(os.path.join(tmp, "x"))
                    os.makedirs(os.path.dirname(folder), exist_ok=True)
                    shutil.move(os.path.join(tmp, "x", top), folder)
            cache.touch(folder)
    except (OSError, ValueError, EOFError, zlib.error, tarfile.TarError, http.client.HTTPException) as e:
        common.log(f"no source this run: {type(e).__name__}: {' '.join(str(e).split())[:200]}")
        return None
    return folder


# ---- the OrcaSlicer MCP skill --------------------------------------------------------------------

def mcp_skill():
    """The orcaslicer-mcp-skills skill folder, or None when it can't be had (the run goes on without it)."""
    ref = os.environ.get("ORCAMON_MCP_SKILLS_REF") or "main"
    try:
        sha = github.get(f"repos/{MCP_SKILLS_REPO}/commits/{github.quote(ref)}")["sha"]
    except (github.GitHubError, OSError, KeyError, TypeError) as e:
        common.log(f"no MCP skill this run: {e}")
        return None
    folder = cache.path("skills", f"orcaslicer-mcp-skills-{sha[:12]}")
    skill = os.path.join(folder, "skills", "orcaslicer-mcp-skills")
    if os.path.isdir(skill):
        cache.touch(folder)
        return skill
    with cache.lock(f"skills-{sha[:12]}"):
        if not os.path.isdir(skill):
            with tempfile.TemporaryDirectory(dir=cache.root()) as tmp:
                archive = cache.fetch(f"https://codeload.github.com/{MCP_SKILLS_REPO}/tar.gz/{sha}",
                                      os.path.join(tmp, "skills.tar.gz"))
                _extract(archive, os.path.join(tmp, "x"))
                (top,) = os.listdir(os.path.join(tmp, "x"))
                shutil.rmtree(folder, ignore_errors=True)
                shutil.move(os.path.join(tmp, "x", top), folder)
    cache.touch(folder)
    return skill if os.path.isdir(skill) else None

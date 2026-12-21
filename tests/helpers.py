"""Shared test setup: import orcamon, and give each test its own run folder, cache and clean environment."""

import json
import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ENV_PREFIXES = ("ORCAMON_", "GITHUB_", "RUNNER_", "FAKE_")
ENV_KEYS = ("GH_TOKEN", "GITHUB_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "ORCA_MCP_SESSION")


class TempHome(unittest.TestCase):
    """Each test gets a fresh ORCAMON_HOME and ORCAMON_CACHE, and none of the runner's variables."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = os.path.realpath(self._tmp.name)
        self._saved = {k: v for k, v in os.environ.items() if k.startswith(ENV_PREFIXES) or k in ENV_KEYS}
        for k in self._saved:
            del os.environ[k]
        self.home = os.path.join(self.tmp, "home")
        self.cache = os.path.join(self.tmp, "cache")
        os.environ.update(ORCAMON_HOME=self.home, ORCAMON_CACHE=self.cache, ORCAMON_REPO="OrcaSlicer/OrcaSlicer")

    def tearDown(self):
        for k in [k for k in os.environ if k.startswith(ENV_PREFIXES) or k in ENV_KEYS]:
            del os.environ[k]
        os.environ.update(self._saved)
        self._tmp.cleanup()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path

    def event(self, name, payload):
        """Run as if Actions started the job for this event."""
        path = self.write(os.path.join(self.tmp, "event.json"), json.dumps(payload))
        os.environ.update(GITHUB_EVENT_NAME=name, GITHUB_EVENT_PATH=path)
        return path

    def outputs(self):
        """A GITHUB_OUTPUT file; read it back with read_outputs()."""
        path = os.path.join(self.tmp, "github_output")
        open(path, "w").close()
        os.environ["GITHUB_OUTPUT"] = path
        return path

    def read_outputs(self):
        out = {}
        with open(os.environ["GITHUB_OUTPUT"], encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    k, v = line.rstrip("\n").split("=", 1)
                    out[k] = v
        return out


def make_3mf(path, settings=None, text_config=None):
    """A minimal 3MF-like zip with a project_settings.config (JSON) and/or a text config."""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        if settings is not None:
            z.writestr("Metadata/project_settings.config", json.dumps(settings))
        if text_config is not None:
            z.writestr("Metadata/Slic3r_PE.config", text_config)
    return path


def claude_record(issue, run, status="not_reproduced", comment="### 🤖 orcamon\n\nNot here.", **more):
    """Append Claude's record for a run, as hist-append would."""
    from orcamon import hist
    rec = {"type": "claude", "status": status, "classification": "bug", "summary": "s", **more}
    if comment is not None:
        rec["comment"] = comment
    return hist.append(hist.path_for(issue), rec, run)


def make_build(cache_root, name="20261221-1651-abcdef1", bin_body=None):
    """A build in the cache as builds.install leaves it, with a stand-in binary and harness."""
    folder = os.path.join(cache_root, "builds", name)
    os.makedirs(os.path.join(folder, "app"), exist_ok=True)
    os.makedirs(os.path.join(folder, "harness", "tools", "mcp"), exist_ok=True)
    exe = os.path.join(folder, "app", "AppRun")
    with open(exe, "w") as f:
        f.write(bin_body or "#!/bin/sh\nexit 0\n")
    os.chmod(exe, 0o755)
    with open(os.path.join(folder, "harness", "tools", "mcp", "orca_mcp.py"), "w") as f:
        f.write("import sys\nprint('harness', *sys.argv[1:])\n")
    with open(os.path.join(folder, "build.json"), "w") as f:
        json.dump({"name": name, "commit": "abcdef1" + "0" * 33, "asset": "x", "bin": os.path.join("app", "AppRun")}, f)
    return folder

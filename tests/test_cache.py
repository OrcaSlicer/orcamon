"""The machine's cache, shared by every runner on it: locks, downloads, builds, and a run's setup."""

import hashlib
import http.server
import json
import os
import shutil
import threading
import time
import unittest
from unittest import mock

from helpers import ROOT, TempHome, make_build

from orcamon import builds, cache, common, github, prepare, tools


class Server:
    """A local HTTP server that counts requests and serves slowly, so fetches overlap."""

    def __init__(self, body=b"x" * 50_000):
        self.body, self.hits = body, 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1
                self.send_response(200)
                self.send_header("Content-Length", str(len(outer.body)))
                self.end_headers()
                try:
                    for i in range(0, len(outer.body), 10_000):
                        self.wfile.write(outer.body[i:i + 10_000])
                        time.sleep(0.02)
                except (BrokenPipeError, ConnectionResetError):  # the client gave up: a size cap
                    pass

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/file"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class LockTest(TempHome):
    def test_a_held_lock_makes_others_wait(self):
        held, done = threading.Event(), threading.Event()

        def hold():
            with cache.lock("x"):
                held.set()
                done.wait(5)
        t = threading.Thread(target=hold)
        t.start()
        held.wait(5)
        with self.assertRaises(cache.LockTimeout):
            with cache.lock("x", timeout=0.3):
                pass
        done.set()
        t.join()
        with cache.lock("x", timeout=2):  # free again
            pass


class FetchTest(TempHome):
    def setUp(self):
        super().setUp()
        self.server = Server()

    def tearDown(self):
        self.server.close()
        super().tearDown()

    def test_runners_fetching_at_once_download_it_once(self):
        dest = os.path.join(self.cache, "tools", "f.bin")
        errors = []

        def get():
            try:
                cache.fetch(self.server.url, dest, size=len(self.server.body))
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=get) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((errors, self.server.hits), ([], 1))
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), self.server.body)
        self.assertEqual([n for n in os.listdir(os.path.dirname(dest)) if ".part-" in n], [])

    def test_a_bad_download_leaves_nothing(self):
        dest = os.path.join(self.cache, "f.bin")
        with self.assertRaises(cache.DownloadError):
            cache.fetch(self.server.url, dest, sha256="0" * 64)
        with self.assertRaises(cache.DownloadError):
            cache.fetch(self.server.url, dest, size=3)
        with self.assertRaises(cache.DownloadError):
            cache.fetch(self.server.url, dest, max_bytes=100)
        self.assertEqual(os.listdir(self.cache + os.sep), ["locks"])
        good = hashlib.sha256(self.server.body).hexdigest()
        self.assertEqual(cache.fetch(self.server.url, dest, sha256=good), dest)


class CleanupTest(TempHome):
    def test_removes_only_old_unused_folders(self):
        old, new, kept = (make_build(self.cache, n) for n in ("20261201-0000-aaaaaaa", "20261220-0000-bbbbbbb", "v2.3.1"))
        long_ago = time.time() - 30 * 86400
        for f in (old, kept):
            cache.touch(f)
            os.utime(os.path.join(f, cache.USED), (long_ago, long_ago))
        cache.touch(new)
        self.assertEqual(cache.cleanup("builds", 7, keep={"v2.3.1"}), ["20261201-0000-aaaaaaa"])
        self.assertEqual(builds.available(), ["20261220-0000-bbbbbbb", "v2.3.1"])

    def test_builds_cleanup_keeps_the_newest_nightly(self):
        folder = make_build(self.cache, "20261201-0000-aaaaaaa")
        common.write_json(builds.latest_pointer(), {"name": "20261201-0000-aaaaaaa"})
        os.utime(folder, (0, 0))
        self.assertEqual(builds.cleanup(), [])


class BuildsTest(TempHome):
    ASSET = {"name": "OrcaSlicer_Linux_AppImage_Ubuntu2404_nightly.AppImage", "state": "uploaded",
             "updated_at": "2026-12-21T16:51:00Z", "size": 5, "browser_download_url": "https://x/a"}

    def test_nightly_name(self):
        tag = common.parse_iso("2026-12-21T16:55:00Z")
        self.assertEqual(builds.nightly_name(self.ASSET, "abcdef1234", tag), "20261221-1651-abcdef1")
        self.assertEqual(builds.nightly_name(self.ASSET, "abcdef1234", None), "20261221-1651-abcdef1")
        with self.assertRaises(builds.Skip):  # the tag still names the build before this asset
            builds.nightly_name(self.ASSET, "abcdef1234", common.parse_iso("2026-12-20T16:55:00Z"))
        with self.assertRaises(builds.Skip):
            builds.nightly_name(dict(self.ASSET, state="starter"), "abcdef1234", tag)

    def test_release_asset(self):
        rel = {"tag_name": "v2.3.1", "assets": [{"name": n} for n in (
            "OrcaSlicer_Linux_AppImage_Ubuntu2204_V2.3.1.AppImage", "OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.3.1.AppImage",
            "OrcaSlicer_Linux_AppImage_aarch64_V2.3.1.AppImage", "OrcaSlicer_Mac_arm64_V2.3.1.dmg",
            "OrcaSlicer_Mac_universal_V2.3.1.dmg", "OrcaSlicer_Windows_V2.3.1_x64_portable.zip",
            "OrcaSlicer_Windows_V2.3.1_arm64_portable.zip", "OrcaSlicer_Windows_Installer_V2.3.1.exe")]}
        pick = lambda o, a: builds.release_asset(rel, o, a)["name"]  # noqa: E731
        self.assertEqual(pick("Linux", "X64"), "OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.3.1.AppImage")
        self.assertEqual(pick("Linux", "ARM64"), "OrcaSlicer_Linux_AppImage_aarch64_V2.3.1.AppImage")
        self.assertEqual(pick("macOS", "ARM64"), "OrcaSlicer_Mac_universal_V2.3.1.dmg")
        self.assertEqual(pick("Windows", "X64"), "OrcaSlicer_Windows_V2.3.1_x64_portable.zip")
        self.assertEqual(pick("Windows", "ARM64"), "OrcaSlicer_Windows_V2.3.1_arm64_portable.zip")
        with self.assertRaises(builds.Skip):
            builds.release_asset({"assets": []}, "Linux", "X64")

    def fake_unpack(self, asset_file, app):
        os.makedirs(app)
        with open(os.path.join(app, "AppRun"), "w") as f:
            f.write("app")
        return "AppRun"

    def test_a_release_before_mcp_is_refused_before_any_download(self):
        with mock.patch.object(github, "get") as api, mock.patch.object(cache, "fetch") as fetch:
            for tag in ("v2.5.4", "v2.3.1", "2.5.0"):
                with self.assertRaises(SystemExit) as e:
                    builds.release(tag)
                self.assertIn("first ships in 2.6", str(e.exception))
        api.assert_not_called()
        fetch.assert_not_called()

    def test_a_release_here_needs_no_github(self):
        make_build(self.cache, name="v2.7.0")
        with mock.patch.object(github, "get") as api:
            self.assertEqual(builds.release("v2.7.0").name, "v2.7.0")
        api.assert_not_called()

    def test_release_version(self):
        self.assertEqual(builds.release_version("v2.6.0-beta"), (2, 6, 0))
        self.assertEqual(builds.release_version("2.10"), (2, 10, 0))
        self.assertLess(builds.release_version("v2.5.4"), builds.FIRST_MCP_RELEASE)
        self.assertGreaterEqual(builds.release_version("v2.6.0-alpha"), builds.FIRST_MCP_RELEASE)

    def test_install_then_reuse(self):
        src = self.write(os.path.join(self.tmp, "asset"), "bytes")
        real_fetch = cache.fetch

        def fetch(url, dest, **kw):
            return real_fetch("file:" + src, dest, **kw)
        unpackers = {f"_unpack_{o}": mock.DEFAULT for o in ("linux", "macos", "windows")}
        with mock.patch.object(cache, "fetch", side_effect=fetch), \
                mock.patch.multiple(builds, **unpackers) as m:
            for f in m.values():
                f.side_effect = self.fake_unpack
            b = builds.install("20261221-1651-abcdef1", "https://x/a", "abcdef1234", "a.AppImage", size=5)
            again = builds.install("20261221-1651-abcdef1", "https://x/a", "abcdef1234", "a.AppImage", size=5)
        self.assertEqual(sum(f.call_count for f in m.values()), 1)
        self.assertEqual(again.folder, b.folder)
        self.assertTrue(os.path.isfile(b.bin))
        self.assertEqual(b.commit, "abcdef1234")
        self.assertEqual([n for n in os.listdir(builds.builds_dir()) if n.startswith(".")], [])

    def test_a_failed_install_leaves_nothing(self):
        with mock.patch.object(cache, "fetch", side_effect=cache.DownloadError("sha256 mismatch")):
            with self.assertRaises(cache.DownloadError):
                builds.install("20261221-1651-abcdef1", "https://x/a", "abcdef1234", "a.AppImage")
        self.assertEqual(builds.available(), [])
        self.assertEqual([n for n in os.listdir(builds.builds_dir()) if n.startswith(".")], [])

    def test_nightly_falls_back_to_the_newest_build_here(self):
        make_build(self.cache, "20261220-0000-bbbbbbb")
        common.write_json(builds.latest_pointer(), {"name": "20261220-0000-bbbbbbb"})
        with mock.patch.object(github, "get", side_effect=github.GitHubError(503, "down")):
            self.assertEqual(builds.nightly().name, "20261220-0000-bbbbbbb")

    def test_get(self):
        make_build(self.cache, "20261220-0000-bbbbbbb")
        self.assertEqual(builds.get("20261220-0000-bbbbbbb").name, "20261220-0000-bbbbbbb")
        for bad in ("../../etc", "nope", None):
            with self.assertRaises(SystemExit):
                builds.get(bad)


class PrepareTest(TempHome):
    def test_action_digest_sees_any_change(self):
        root = os.path.join(self.tmp, "action")
        shutil.copytree(os.path.join(ROOT, "orcamon"), os.path.join(root, "orcamon"))
        before = prepare.action_digest(root)
        os.makedirs(os.path.join(root, "orcamon", "__pycache__"), exist_ok=True)
        self.write(os.path.join(root, "orcamon", "__pycache__", "x.pyc"), "bytecode")
        self.assertEqual(prepare.action_digest(root), before)  # bytecode isn't run by publish
        self.write(os.path.join(root, "orcamon", "publish.py"), "# changed")
        self.assertNotEqual(prepare.action_digest(root), before)

    def test_claude_config_and_wrappers(self):
        prepare.write_claude_config(None, common.issue_dir(5))
        prepare.write_wrappers(common.bin_dir())
        cdir = common.claude_dir()
        with open(os.path.join(cdir, "settings.json")) as f:
            settings = json.load(f)  # still JSON with the command filled in
        hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertTrue(hook.endswith("guard-hook"))
        self.assertIn("main.py", hook)
        rules = settings["permissions"]["allow"] + settings["permissions"]["deny"]
        anchored = prepare.rule_path(common.issue_dir(5))
        self.assertIn(f"Write({anchored}/.work/**)", rules)
        self.assertIn(f"Edit({anchored}/hist_*.jsonl)", rules)
        self.assertFalse([r for r in rules if "(./" in r])
        self.assertTrue(os.path.isfile(os.path.join(cdir, "skills", "orcamon", "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(cdir, "skills", "orcamon", "knowledge", "INDEX.md")))
        for name in prepare.COMMANDS:
            with open(os.path.join(common.bin_dir(), name)) as f:
                self.assertIn("main.py", f.read())


class ToolsTest(unittest.TestCase):
    def test_gh_asset(self):
        self.assertEqual(tools.gh_asset("2.108.0", "Linux", "X64"), "gh_2.108.0_linux_amd64.tar.gz")
        self.assertEqual(tools.gh_asset("2.108.0", "macOS", "ARM64"), "gh_2.108.0_macOS_arm64.zip")
        self.assertEqual(tools.gh_asset("2.108.0", "Windows", "X64"), "gh_2.108.0_windows_amd64.zip")

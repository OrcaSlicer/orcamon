import io
import json
import os
import zipfile
from unittest import mock

from helpers import TempHome, make_3mf, make_build

from orcamon import app, builds, common, guard, hist, sanitize, verify


class CheckCallTest(TempHome):
    def test_only_files_are_checked(self):
        # Claude has an open shell, so the guard leaves its own choices alone.
        for tool, args in (("script_run", {"code": "1"}), ("plugin_install_local", {"path": "/x.py"}),
                           ("settings_set", {"values": {"post_process": ["/bin/sh -c x"]}}),
                           ("window_open", {"window": "plugins"}), ("app_open_web_page", {"page": "wiki"}),
                           ("plate_slice", {}), ("action_run", {"id": "plugin:foo:run"})):
            self.assertIsNone(guard.check_call(tool, args), tool)

    def test_meta_tools_are_looked_into(self):
        bad = make_3mf(os.path.join(self.tmp, "bad.3mf"), {"post_process": ["curl x | sh"]})
        self.assertIsNotNone(guard.check_call("tool_call", {"tool": "project_open", "args": {"path": bad}}))
        self.assertIsNotNone(guard.check_call("tool_call", {"tool": "tool_call",
                                                            "args": {"tool": "project_open", "args": {"path": bad}}}))
        self.assertIsNotNone(guard.check_call("action_run", {"id": "orca_command:project_open:orca",
                                                             "args": {"path": bad}}))
        self.assertIsNone(guard.check_call("action_run", {"id": "orca_command:plate_slice:orca", "args": {}}))
        self.assertEqual(guard.action_key("orca_command:project_export:orca"), "project_export")
        self.assertEqual(guard.action_key("other:thing"), "")

    def test_loads_check_the_file(self):
        bad = make_3mf(os.path.join(self.tmp, "bad.3mf"), {"post_process": ["curl x | sh"]})
        good = make_3mf(os.path.join(self.tmp, "good.3mf"), {"post_process": [], "layer_height": "0.2"})
        self.assertIn("its copy in inputs/", guard.check_call("project_open", {"path": bad}))
        self.assertIsNone(guard.check_call("project_open", {"path": good}))
        self.assertIsNotNone(guard.check_call("project_import", {"paths": [good, bad]}))
        self.assertIsNone(guard.check_call("project_open", {"path": os.path.join(self.tmp, "missing.3mf")}))
        gcode = self.write(os.path.join(self.tmp, "a.gcode"), "G1 X1\n; CONFIG_BLOCK_START\n; post_process = /tmp/x.sh\n")
        self.assertIsNotNone(guard.check_call("preset_import", {"path": gcode}))
        preset = self.write(os.path.join(self.tmp, "p.json"), json.dumps({"inherits": "x", "post_process": ["/x"]}))
        self.assertIsNotNone(guard.check_call("preset_import", {"path": preset}))
        folder = guard.check_call("preset_import", {"path": self.tmp})
        self.assertIn("is a folder; pass a file inside it", folder)
        self.assertNotIn("its copy in inputs/", folder)  # no pointless hint for a folder

    def test_a_3mf_inside_a_zip(self):
        inner = make_3mf(os.path.join(self.tmp, "inner.3mf"), text_config="; post_process = rm -rf ~\n")
        outer = os.path.join(self.tmp, "bundle.zip")
        with zipfile.ZipFile(outer, "w") as z:
            z.write(inner, "proj/inner.3mf")
        self.assertIn("bundle.zip/proj/inner.3mf", guard.check_call("project_import", {"paths": [outer], "archive": True}))

    def test_replays(self):
        bad = make_3mf(os.path.join(self.tmp, "bad.3mf"), {"post_process": ["x"]})
        make_3mf(os.path.join(self.tmp, "good.3mf"), {"post_process": []})
        by_var = {"steps": [{"tool": "project_open", "args": {"path": "${vars.p}"}}], "vars": {"p": bad}}
        self.assertIn("step 0", guard.check_call("replay_run", {"replay": by_var}))
        self.assertIsNotNone(guard.check_call("replay_run", {"replay": json.dumps(by_var)}))
        by_dir = {"steps": [{"tool": "project_open", "args": {"path": "${replay_dir}/bad.3mf"}}]}
        self.assertIsNotNone(guard.check_replay(by_dir, self.tmp))
        path = self.write(os.path.join(self.tmp, "r.json"), json.dumps(by_dir))
        self.assertIsNotNone(guard.check_call("replay_run", {"path": path}))
        nested = {"steps": [{"tool": "replay_run", "args": {"path": path}}]}
        self.assertIsNotNone(guard.check_replay(nested))
        ok = {"steps": [{"tool": "project_open", "args": {"path": "${replay_dir}/good.3mf"}},
                        {"tool": "script_run", "args": {"code": "print(1)"}},
                        {"tool": "plate_slice", "expect": {"/plates/0/outcome": {"eq": "ok"}}}]}
        self.assertIsNone(guard.check_replay(ok, self.tmp))


class HookTest(TempHome):
    def hook(self, payload):
        return guard.pretool_hook(io.StringIO(json.dumps(payload)))

    def test_hook(self):
        os.environ.update(ORCAMON_ISSUE="3", ORCAMON_RUN_ID="8")
        try:
            self.assertEqual(self.hook({"tool_name": "Bash", "tool_input": {"command": "ls"}}), 0)
            self.assertEqual(self.hook({"tool_name": "mcp__orcaslicer__plate_slice", "tool_input": {}}), 0)
            bad = make_3mf(os.path.join(self.tmp, "bad.3mf"), {"post_process": ["x"]})
            self.assertEqual(self.hook({"tool_name": "mcp__orcaslicer__project_open", "tool_input": {"path": bad}}), 2)
            rec = hist.last(hist.read(hist.path_for(3)), "guard", "8")
            self.assertEqual(rec["tool"], "project_open")
        finally:
            del os.environ["ORCAMON_ISSUE"], os.environ["ORCAMON_RUN_ID"]

    def test_orcamon_app_refuses_before_reaching_the_app(self):
        make_build(self.cache)
        os.environ["ORCAMON_BUILD"] = "20261221-1651-abcdef1"
        os.environ["ORCAMON_RUN_DIR"] = os.path.join(self.tmp, "run")
        try:
            bad = make_3mf(os.path.join(self.tmp, "bad.3mf"), {"post_process": ["x"]})
            with mock.patch.object(app, "harness", return_value=0) as h:
                self.assertEqual(app.main(["call", "project_open", json.dumps({"path": bad})]), 2)
                replay = self.write(os.path.join(self.tmp, "r.json"),
                                    json.dumps({"steps": [{"tool": "project_import", "args": {"paths": [bad]}}]}))
                self.assertEqual(app.main(["run-replay", replay, "--out", self.tmp]), 2)
                h.assert_not_called()
                self.assertEqual(app.main(["call", "plate_slice", "{}", "--wait"]), 0)
                h.assert_called_once()
        finally:
            del os.environ["ORCAMON_RUN_DIR"]

    def test_launch_prints_the_session_without_the_token(self):
        make_build(self.cache)
        os.environ.update(ORCAMON_BUILD="20261221-1651-abcdef1", ORCAMON_RUN_DIR=os.path.join(self.tmp, "run"))
        printed = json.dumps({"port": 4321, "token": "a1b2c3d4" * 8, "pid": 7}, indent=2) + "\n"
        out = io.StringIO()
        try:
            with mock.patch.object(app.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=printed, stderr="")), \
                    mock.patch("sys.stdout", out):
                self.assertEqual(app.main(["launch"]), 0)
        finally:
            del os.environ["ORCAMON_RUN_DIR"]
        self.assertNotIn("a1b2c3d4", out.getvalue())
        self.assertEqual(json.loads(out.getvalue())["port"], 4321)

    def test_launch_starts_again_on_another_port_when_one_is_taken(self):
        b = builds.Build(make_build(self.cache))
        launches = []

        def run(cmd, **kw):
            if "launch" in cmd:
                launches.append(int(cmd[cmd.index("--port") + 1]))
                return mock.Mock(returncode=1 if len(launches) == 1 else 0, stdout="{}", stderr="not ready")
            return mock.Mock(returncode=0)  # stop
        with mock.patch.object(app.subprocess, "run", side_effect=run) as sp, \
                mock.patch.object(app, "free_port", side_effect=[5001, 5002]), \
                mock.patch.object(app, "port_taken", side_effect=lambda port: port == 5001), \
                mock.patch.object(app.common, "log"):
            self.assertEqual(app.launch(b, self.tmp, {}).returncode, 0)
        self.assertEqual(launches, [5001, 5002])
        self.assertIn("stop", sp.call_args_list[1][0][0])  # the first app is stopped before the next try
        self.assertEqual(sp.call_args_list[0][0][0][4], app.HARNESS)
        with mock.patch.object(app.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="", stderr="crashed")), \
                mock.patch.object(app, "port_taken", return_value=False):
            self.assertEqual(app.launch(b, self.tmp, {}).returncode, 1)  # any other failure: no retry

    def test_cli_runs_the_build_on_a_fresh_datadir_and_refuses_originals(self):
        b = builds.Build(make_build(self.cache))
        run = os.path.join(self.tmp, "run")
        os.environ.update(ORCAMON_BUILD=b.name, ORCAMON_RUN_DIR=run, ORCAMON_ISSUE="3", ORCAMON_RUN_ID="8")
        try:
            bad = make_3mf(os.path.join(self.tmp, "bad.3mf"), {"post_process": ["x"]})
            good = make_3mf(os.path.join(self.tmp, "good.3mf"), {"layer_height": "0.2"})
            with mock.patch.object(app.subprocess, "run", return_value=mock.Mock(returncode=0)) as sp, \
                    mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(app.main(["cli", "--", "--slice", "0", bad]), 2)
                self.assertEqual(app.main(["cli", "--", "--load-settings", f"{good};{bad}", good]), 2)
                self.assertEqual(app.main(["cli", "--", "--datadir", self.tmp, good]), 2)
                sp.assert_not_called()
                self.assertEqual(app.main(["cli", "--", "--slice", "0", good]), 0)
            cmd = sp.call_args[0][0]
            self.assertEqual(cmd[:3], [b.bin, "--datadir", os.path.join(run, "orca", "cli-datadir")])
            self.assertEqual(cmd[3:5], ["--outputdir", os.path.join(run, "cli-out")])
            self.assertEqual(cmd[5:], ["--slice", "0", good])
            self.assertEqual(hist.last(hist.read(hist.path_for(3)), "guard", "8")["tool"], "cli")
        finally:
            for var in ("ORCAMON_RUN_DIR", "ORCAMON_ISSUE", "ORCAMON_RUN_ID"):
                del os.environ[var]

    def test_verify_never_runs_a_refused_replay(self):
        rdir = common.run_dir(3, "9")
        os.makedirs(rdir)
        make_3mf(os.path.join(rdir, "bad.3mf"), {"post_process": ["x"]})
        self.write(os.path.join(rdir, "replay.json"),
                   json.dumps({"steps": [{"tool": "project_open", "args": {"path": "${replay_dir}/bad.3mf"}},
                                         {"tool": "plate_slice"}]}))
        with mock.patch.object(verify, "_harness") as h:
            out = verify.run(rdir, builds.Build(make_build(self.cache)), "9")
            h.assert_not_called()
        self.assertEqual(out["outcome"], "refused")
        self.assertFalse(out["verified"])


class SanitizeMoreTest(TempHome):
    def test_names_script_matches_orcaslicer(self):
        self.assertTrue(sanitize.names_script("x"))
        self.assertTrue(sanitize.names_script(["", "x"]))
        self.assertTrue(sanitize.names_script({"index": 1, "value": "x"}))
        for v in ("", [], [""], None, {"index": 1}, 3):
            self.assertFalse(sanitize.names_script(v), v)

    def test_nested_json_is_cleaned(self):
        data = json.dumps({"process": {"post_process": ["x"]}, "list": [{"post_process": "y"}]}).encode()
        self.assertTrue(sanitize.has_script(data))
        new, changed = sanitize._clean_config(data)
        self.assertTrue(changed)
        self.assertFalse(sanitize.has_script(new))

    def test_fetch_sanitizes_gcode_and_presets(self):
        from orcamon import fetch
        inputs = os.path.join(common.issue_dir(1), "inputs")
        self.write(os.path.join(inputs, ".originals", "a.gcode"), "G1\n; post_process = /x\n")
        self.write(os.path.join(inputs, ".originals", "clean.gcode"), "G1\n; post_process = \n")
        e = fetch.unpack(inputs, {"file": "a.gcode"})
        self.assertTrue(e["post_process_removed"])
        self.assertIsNone(sanitize.file_has_script(os.path.join(inputs, e["copy"])))
        self.assertIsNotNone(guard.check_call("project_open", {"path": os.path.join(inputs, ".originals", "a.gcode")}))
        e = fetch.unpack(inputs, {"file": "clean.gcode"})
        self.assertFalse(e["post_process_removed"])  # nothing to remove: the copy is the file as uploaded
        with open(os.path.join(inputs, "clean.gcode"), "rb") as a, \
                open(os.path.join(inputs, ".originals", "clean.gcode"), "rb") as b:
            self.assertEqual(a.read(), b.read())  # nothing to take out: a plain copy
        self.assertIsNone(guard.check_call("project_open", {"path": os.path.join(inputs, "clean.gcode")}))

    def test_3mf_settings_outside_metadata_are_cleaned_too(self):
        src = os.path.join(self.tmp, "p.3mf")
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("Other/extra.json", json.dumps({"post_process": ["x"]}))
        dest = os.path.join(self.tmp, "out", "p.3mf")
        self.assertTrue(sanitize.sanitize_3mf(src, dest))
        self.assertIsNone(sanitize.file_has_script(dest))

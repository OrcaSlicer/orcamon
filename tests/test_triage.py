import json
import os
import sys
import unittest
from unittest import mock

from fakes import make_fake_claude
from helpers import TempHome, make_build

from orcamon import builds, common, conversation, hist, pending, tools, triage

BUILD = "20261221-1651-abcdef1"


class TriageTest(TempHome):
    def setUp(self):
        super().setUp()
        make_build(self.cache, BUILD)
        os.environ.update(ORCAMON_ISSUE="9", ORCAMON_BUILD=BUILD, ORCAMON_CLAUDE_BIN=make_fake_claude(self.tmp),
                          ORCAMON_CLAUDE_PYTHON=sys.executable)
        os.makedirs(common.issue_dir(9))

    def run_once(self, run_id, instructions=None):
        os.environ["ORCAMON_RUN_ID"] = run_id
        hpath = hist.path_for(9)
        if instructions is not None:
            hist.append(hpath, pending.trigger_record({"id": "5", "kind": "command", "instructions": instructions}), run_id)
        return triage.main([])

    def args_log(self):
        with open(os.path.join(common.issue_dir(9), "args.log")) as f:
            return f.read().splitlines()

    def test_refuses_with_a_github_token(self):
        os.environ["GH_TOKEN"] = "x"
        with self.assertRaises(SystemExit):
            self.run_once("4")

    def test_a_run(self):
        self.assertEqual(self.run_once("4"), 0)
        (args,) = self.args_log()
        self.assertIn("/orcamon 9 .work/4", args)
        self.assertIn(f"--model {triage.FALLBACK_MODEL} --effort {common.FALLBACK_EFFORT}", args)
        self.assertIn("--strict-mcp-config", args)
        recs = hist.read(hist.path_for(9))
        self.assertEqual([r["type"] for r in recs], ["run_start", "claude", "run_end"])
        start, end = recs[0], recs[-1]
        self.assertEqual((start["build"], start["os"]), (BUILD, common.this_os()))
        self.assertEqual(end["status"], "not_reproduced")
        self.assertEqual(end["evidence"], ["4-shot.png"])
        self.assertEqual(end["usage"]["input_tokens"], 1201000)
        self.assertEqual(end["usage"]["limit"]["rateLimitType"], "five_hour")
        self.assertIn("### hi", recs[1]["comment"])

    def test_claude_gets_no_tokens_nor_the_step_files(self):
        os.environ.update(GITHUB_ENV=os.path.join(self.tmp, "env"), CLAUDE_CODE_OAUTH_TOKEN="sk-ant-oat01-x")
        self.run_once("4")
        with open(os.path.join(common.issue_dir(9), "env.log")) as f:
            seen = json.load(f)
        for var in ("GH_TOKEN", "GITHUB_TOKEN", "GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "ACTIONS_RUNTIME_TOKEN"):
            self.assertNotIn(var, seen)
        self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", seen)  # Claude's own
        self.assertIn("ORCAMON_PYTHON", seen)
        self.assertIn("TMPDIR", seen)  # temporary files stay in the run's folder
        self.assertIn("GH_CONFIG_DIR", seen)  # gh never finds the runner account's own login

    def test_what_prepare_fetched_reaches_claude(self):
        os.environ["ORCAMON_SOURCE"] = "/cache/source/abc"
        with mock.patch.object(tools, "python", return_value="/cache/python"):
            env = triage.claude_env(9, "4", common.run_dir(9, "4"), builds.get())
        self.assertEqual((env["ORCAMON_PYTHON"], env["ORCAMON_SOURCE"]), ("/cache/python", "/cache/source/abc"))

    @unittest.skipIf(sys.platform == "win32", "Claude Code uses Git Bash there")
    def test_claudes_commands_run_in_bash(self):
        env = triage.claude_env(9, "4", common.run_dir(9, "4"), builds.get())
        self.assertEqual(os.path.basename(env["CLAUDE_CODE_SHELL"]), "bash")

    def test_run_start_says_which_oses_have_runners(self):
        os.environ["ORCAMON_OSES"] = "Linux, Windows"
        self.run_once("4")
        start = hist.last(hist.read(hist.path_for(9)), "run_start", "4")
        self.assertEqual(start["runner_oses"], ["Linux", "Windows"])

    def test_claude_gets_the_apps_read_only_token_as_gh_token(self):
        os.environ.update(ORCAMON_READ_TOKEN="read-only-value", FAKE_READ_TOKEN="read-only-value")
        self.run_once("4")
        with open(os.path.join(common.issue_dir(9), "env.log")) as f:
            seen = json.load(f)
        self.assertIn("GH_TOKEN", seen)  # the fake exits 9 when it is anything but the read-only token
        self.assertNotIn("ORCAMON_READ_TOKEN", seen)
        self.assertEqual(hist.last(hist.read(hist.path_for(9)), "run_end", "4")["status"], "not_reproduced")

    def test_claude_code_keeps_its_sandbox_off(self):
        os.environ["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = "1"  # would force the sandbox on
        self.run_once("4")
        with open(os.path.join(common.issue_dir(9), "env.log")) as f:
            self.assertNotIn("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", json.load(f))
        with open(os.path.join(common.action_dir(), "claude", "settings.json"), encoding="utf-8") as f:
            self.assertIs(json.load(f)["sandbox"]["enabled"], False)

    def test_what_claude_writes_to_the_step_files_is_wiped(self):
        env_file = self.write(os.path.join(self.tmp, "set_env"), "")
        os.environ.update(GITHUB_ENV=env_file, FAKE_STEP_FILE=env_file)
        self.run_once("4")
        with open(env_file) as f:
            self.assertEqual(f.read(), "")  # BASH_ENV never reaches publish

    def test_model_and_effort(self):
        os.environ.update(ORCAMON_MODEL="another-model", ORCAMON_EFFORT="high")
        self.run_once("4")
        self.assertIn("--model another-model --effort high", self.args_log()[0])
        os.environ.update(ORCAMON_MODEL="not a model", ORCAMON_EFFORT="very high")
        self.run_once("5")
        self.assertIn(f"--model {triage.FALLBACK_MODEL} --effort {common.FALLBACK_EFFORT}", self.args_log()[1])

    def test_a_model_claude_does_nothing_with_gives_way_to_the_fallback(self):
        os.environ.update(ORCAMON_MODEL="no-such-model", ORCAMON_EFFORT="high", FAKE_NO_SUCH_MODEL="no-such-model")
        self.assertEqual(self.run_once("4"), 0)
        first, second = self.args_log()
        self.assertIn("--model no-such-model --effort high", first)
        self.assertIn(f"--model {triage.FALLBACK_MODEL} --effort {common.FALLBACK_EFFORT}", second)
        session = lambda args: args.split("--session-id ")[1].split()[0]
        self.assertNotEqual(session(first), session(second))
        self.assertEqual(conversation.read_session_id(common.issue_dir(9)), session(second))
        end = hist.last(hist.read(hist.path_for(9)), "run_end", "4")
        self.assertEqual((end["status"], end["model"], end["effort"]),
                         ("not_reproduced", triage.FALLBACK_MODEL, common.FALLBACK_EFFORT))
        self.assertTrue(triage.usage_line({"model": "no-such-model", "effort": "high"}, end).startswith(
            f"{triage.FALLBACK_MODEL}, {common.FALLBACK_EFFORT} effort, "))

    def test_the_fallback_gets_a_new_session_when_the_last_cant_be_resumed(self):
        self.run_once("4")
        os.environ.update(ORCAMON_MODEL="no-such-model", FAKE_NO_SUCH_MODEL="no-such-model", FAKE_RESUME_FAILS="1")
        self.run_once("5")
        refused, not_resumed, new = self.args_log()[1:]
        old = conversation.read_session_id(common.issue_dir(9))
        self.assertIn("--model no-such-model", refused)
        self.assertIn(f"--model {triage.FALLBACK_MODEL}", not_resumed)
        self.assertIn("--resume ", not_resumed)
        self.assertIn(f"--session-id {old} ", new)
        self.assertIn(f"--model {triage.FALLBACK_MODEL}", new)
        end = hist.last(hist.read(hist.path_for(9)), "run_end", "5")
        self.assertEqual((end["status"], end["new_session"], end["model"]),
                         ("not_reproduced", "the last session could not be resumed", triage.FALLBACK_MODEL))

    def test_only_a_run_that_never_started_is_run_again(self):
        def runs(run_id, **env):
            os.environ.update(ORCAMON_MODEL="another-model", **env)
            before = len(self.args_log()) if os.path.exists(os.path.join(common.issue_dir(9), "args.log")) else 0
            self.run_once(run_id)
            for name in env:
                del os.environ[name]
            return len(self.args_log()) - before
        self.assertEqual(runs("4", FAKE_NO_RECORD="1"), 1)  # it worked, and left no record
        with mock.patch.object(triage, "NO_START_S", 0):  # it took its time before it gave up
            self.assertEqual(runs("5", FAKE_NO_SUCH_MODEL="another-model"), 1)
        self.assertEqual(runs("6", FAKE_NO_SUCH_MODEL="another-model"), 2)
        os.environ["FAKE_NO_SUCH_MODEL"] = triage.FALLBACK_MODEL  # the fallback itself is refused: nothing else to try
        os.environ["ORCAMON_MODEL"] = ""
        before = len(self.args_log())
        self.run_once("7")
        self.assertEqual(len(self.args_log()) - before, 1)

    def test_runs_share_one_session(self):
        self.run_once("4")
        self.run_once("5")
        first, second = self.args_log()
        sid = conversation.read_session_id(common.issue_dir(9))
        self.assertIn(f"--session-id {sid}", first)
        self.assertIn(f"--resume {sid}", second)
        with open(conversation.session_file(common.issue_dir(9), sid)) as f:
            self.assertEqual(len(f.readlines()), 2)

    def test_each_run_records_its_own_cost(self):
        def cost(run_id, total, **kw):
            os.environ["FAKE_COST"] = str(total)
            self.run_once(run_id, **kw)
            return hist.last(hist.read(hist.path_for(9)), "run_end", run_id)["usage"]["run_cost_usd"]
        self.assertAlmostEqual(cost("4", 0.9), 0.9)
        self.assertAlmostEqual(cost("5", 1.15), 0.25)  # Claude Code's total covers the whole session
        self.assertAlmostEqual(cost("6", 1.2, instructions="start over please"), 1.2)  # a new session's own

    def test_start_over_and_a_failed_resume_begin_new_sessions(self):
        self.run_once("4")
        first = conversation.read_session_id(common.issue_dir(9))
        self.run_once("5", instructions="start over please")
        second = conversation.read_session_id(common.issue_dir(9))
        self.assertNotEqual(first, second)
        self.assertEqual(hist.last(hist.read(hist.path_for(9)), "run_end", "5")["new_session"],
                         "a maintainer asked to start over")
        os.environ["FAKE_RESUME_FAILS"] = "1"
        self.run_once("6")
        end = hist.last(hist.read(hist.path_for(9)), "run_end", "6")
        self.assertEqual(end["new_session"], "the last session could not be resumed")
        self.assertEqual(end["status"], "not_reproduced")

    def test_a_new_session_id_from_claude_code_is_followed(self):
        self.run_once("4")
        os.environ["FAKE_NEW_ID"] = "cccccccc-0000-4000-8000-000000000000"
        self.run_once("5")
        self.assertEqual(conversation.read_session_id(common.issue_dir(9)), "cccccccc-0000-4000-8000-000000000000")

    def test_no_record(self):
        os.environ["FAKE_NO_RECORD"] = "1"
        self.assertEqual(self.run_once("4"), 0)
        self.assertEqual(hist.last(hist.read(hist.path_for(9)), "run_end")["status"], "no_record")


class UsageTest(unittest.TestCase):
    def test_usage_line(self):
        usage = triage.usage_of({"usage": {"input_tokens": 1000, "cache_creation_input_tokens": 0,
                                           "cache_read_input_tokens": 1_200_000, "output_tokens": 35_000}},
                                {"status": "allowed", "rateLimitType": "five_hour", "utilization": 0.42,
                                 "resetsAt": 1797616800})
        start = {"model": "some-model", "effort": "medium"}
        line = triage.usage_line(start, {"usage": {**usage, "run_cost_usd": 1.284}, "duration_s": 182})
        self.assertTrue(line.startswith("some-model, medium effort, 3 min; estimated cost $1.28; tokens "))
        self.assertIn("; tokens 1.2M in (1.2M cached), 35k out; limit five_hour: allowed, 42% used, resets ", line)
        self.assertTrue(line.endswith(" UTC"))
        self.assertEqual(triage.usage_line(start, {"usage": triage.usage_of(None, None), "duration_s": 45}),
                         "some-model, medium effort, 45 s; estimated cost unknown; "
                         "tokens 0 in (0 cached), 0 out; no limit reported")

    def test_a_resumed_session_takes_off_its_earlier_runs(self):
        records = [{"type": "run_end", "session_id": session, "usage": {"cost_usd": cost}}
                   for session, cost in (("a", 0.5), ("b", 9.0), ("a", 1.25), ("a", None), ("a", 0))]
        self.assertAlmostEqual(triage.own_cost(1.5, "a", records), 0.25)
        self.assertEqual(triage.own_cost(1.5, None, records), 1.5)  # a new session
        self.assertEqual(triage.own_cost(1.0, "a", records), 1.0)  # a total that began again
        self.assertIsNone(triage.own_cost(None, "a", records))

    def test_choose_session(self):
        with mock.patch.object(conversation, "read_session_id", return_value=None):
            sid, resume, why = triage.choose_session("/x", [])
        self.assertEqual((resume, why), (False, "no session yet"))

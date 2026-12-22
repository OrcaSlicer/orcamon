import json
import os
import unittest
from unittest import mock

from fakes import make_fake_claude
from helpers import TempHome, make_build

from orcamon import common, conversation, hist, pending, triage

BUILD = "20261221-1651-abcdef1"


class TriageTest(TempHome):
    def setUp(self):
        super().setUp()
        make_build(self.cache, BUILD)
        os.environ.update(ORCAMON_ISSUE="9", ORCAMON_BUILD=BUILD, ORCAMON_CLAUDE_BIN=make_fake_claude(self.tmp))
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
        self.assertIn("--model claude-opus-5-5 --effort medium", args)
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
        os.environ.update(ORCAMON_MODEL="claude-sonnet-5-5", ORCAMON_EFFORT="high")
        self.run_once("4")
        self.assertIn("--model claude-sonnet-5-5 --effort high", self.args_log()[0])

    def test_runs_share_one_session(self):
        self.run_once("4")
        self.run_once("5")
        first, second = self.args_log()
        sid = conversation.read_session_id(common.issue_dir(9))
        self.assertIn(f"--session-id {sid}", first)
        self.assertIn(f"--resume {sid}", second)
        with open(conversation.session_file(common.issue_dir(9), sid)) as f:
            self.assertEqual(len(f.readlines()), 2)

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

    def test_the_plans_usage(self):
        self.run_once("4")
        usage = hist.last(hist.read(hist.path_for(9)), "run_end")["usage"]
        self.assertEqual(usage["plan"]["seven_day"], {"utilization": 23.4, "resets_at": "2026-12-26T01:00:00Z"})
        self.assertIn("this week 23% used, resets 2026-12-26 01:00 UTC", triage.usage_line(usage))
        os.environ["FAKE_NO_PLAN"] = "1"
        self.run_once("5")
        usage = hist.last(hist.read(hist.path_for(9)), "run_end")["usage"]
        self.assertEqual(usage["plan"], {})
        self.assertIn("; limit five_hour: allowed, 42% used", triage.usage_line(usage))


class UsageTest(unittest.TestCase):
    def test_usage_line(self):
        usage = triage.usage_of({"usage": {"input_tokens": 1000, "cache_creation_input_tokens": 0,
                                           "cache_read_input_tokens": 1_200_000, "output_tokens": 35_000}},
                                {"status": "allowed", "rateLimitType": "five_hour", "utilization": 0.42,
                                 "resetsAt": 1797616800})
        line = triage.usage_line(usage)
        self.assertTrue(line.startswith("tokens 1.2M in (1.2M cached), 35k out; limit five_hour: allowed, 42% used, resets "))
        self.assertTrue(line.endswith(" UTC"))
        self.assertEqual(triage.usage_line(triage.usage_of(None, None)), "tokens 0 in (0 cached), 0 out; no limit reported")
        week = {"rate_limits": {"seven_day": {"utilization": 23.4, "resets_at": "2026-12-26T01:00:00Z"}}}
        allowed = {"status": "allowed", "rateLimitType": "seven_day", "resetsAt": 1798246800}
        self.assertEqual(triage.usage_line(triage.usage_of(None, allowed, week)),
                         "tokens 0 in (0 cached), 0 out; this week 23% used, resets 2026-12-26 01:00 UTC")
        self.assertIn("; limit seven_day: rejected", triage.usage_line(triage.usage_of(None, dict(allowed, status="rejected"), week)))

    def test_choose_session(self):
        with mock.patch.object(conversation, "read_session_id", return_value=None):
            sid, resume, why = triage.choose_session("/x", [])
        self.assertEqual((resume, why), (False, "no session yet"))

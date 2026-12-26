import io
import json
import os
import unittest
from unittest import mock

from helpers import TempHome

from orcamon import common, github, hist


class HistTest(TempHome):
    def path(self, n=123):
        return hist.path_for(n)

    def test_append_adds_ts_and_run_and_reads_back(self):
        rec = hist.append(self.path(), {"type": "claude", "summary": "x"}, run="77")
        self.assertEqual(rec["run"], "77")
        self.assertIn("ts", rec)
        self.assertEqual(hist.read(self.path()), [rec])
        self.assertEqual(hist.last(hist.read(self.path()), "claude", "77")["summary"], "x")
        self.assertIsNone(hist.last(hist.read(self.path()), "claude", "78"))

    def test_broken_lines_are_skipped(self):
        hist.append(self.path(), {"type": "run_start"}, run="1")
        with open(self.path(), "a") as f:
            f.write("{not json\n[1,2]\n")
        hist.append(self.path(), {"type": "run_end"}, run="1")
        self.assertEqual([r["type"] for r in hist.read(self.path())], ["run_start", "run_end"])

    def test_rejects_non_objects_and_huge_records(self):
        with self.assertRaises(ValueError):
            hist.append(self.path(), ["claude"])
        with self.assertRaises(ValueError):
            hist.append(self.path(), {"summary": "no type"})
        with self.assertRaises(ValueError):
            hist.append(self.path(), {"type": "claude", "summary": "x" * (hist.MAX_LINE + 1)})

    def test_cli_only_writes_issue_hist_files(self):
        os.makedirs(os.path.dirname(self.path()))
        ok = '{"type":"claude","status":"error","classification":"bug","summary":"ok"}'
        self.assertEqual(hist.cli_append([self.path(), ok]), 0)
        self.assertEqual(hist.cli_append([os.path.join(self.tmp, "elsewhere.jsonl"), '{"type":"claude"}']), 1)
        wrong = os.path.join(common.issue_dir(123), "hist_124.jsonl")
        self.assertEqual(hist.cli_append([wrong, '{"type":"claude"}']), 1)
        self.assertEqual(hist.cli_append([self.path(), '{"type":"run_end"}']), 1)  # reserved
        self.assertEqual(hist.cli_append([self.path(), "not json"]), 1)
        for t in ("trigger", "fetch", "guard", "verify", "published"):
            self.assertEqual(hist.cli_append([self.path(), json.dumps({"type": t})]), 1, t)
        self.assertEqual([r["type"] for r in hist.read(self.path())], ["claude"])

    def test_cli_reads_stdin_and_inlines_the_comment_file(self):
        work = os.path.join(common.issue_dir(123), ".work", "7")
        os.makedirs(work)
        with open(os.path.join(work, "comment.md"), "w", encoding="utf-8") as f:
            f.write("### 🤖 orcamon\n\nA \"quoted\" comment.\n")
        record = json.dumps({"type": "claude", "status": "needs_info", "classification": "bug", "summary": "s",
                             "missing_info": ["the project file"], "comment_file": ".work/7/comment.md"})
        self.assertEqual(hist.cli_append([self.path()], io.StringIO(record)), 0)
        rec = hist.read(self.path())[-1]
        self.assertEqual(rec["comment"], "### 🤖 orcamon\n\nA \"quoted\" comment.\n")
        self.assertNotIn("comment_file", rec)
        outside = self.write(os.path.join(self.tmp, "secret.txt"), "not the issue's")
        self.assertEqual(hist.cli_append([self.path(), json.dumps({"type": "claude", "comment_file": outside})]), 1)
        self.assertEqual(len(hist.read(self.path())), 1)

    def test_cli_refuses_a_record_the_schema_doesnt_allow(self):
        base = {"type": "claude", "status": "out_of_scope", "classification": "feature", "scope_reason": "a request"}
        self.assertEqual(hist.cli_append([self.path(), json.dumps(base)]), 0)
        for wrong in ({"classification": "feature_request"}, {"status": "maybe"}, {"confidence": 2},
                      {"lessons": "one string"}, {"scope_reason": ""}, {"status": "not_reproduced"}):
            err = io.StringIO()
            with mock.patch("sys.stderr", err):
                self.assertEqual(hist.cli_append([self.path(), json.dumps({**base, **wrong})]), 1, wrong)
            self.assertIn("references/record.schema.json", err.getvalue())
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.assertEqual(hist.cli_append([self.path(), '{"type": "claude", "classification": "bug"}']), 1)
        self.assertIn("status is missing", err.getvalue())
        self.assertEqual(len(hist.read(self.path())), 1)
        self.assertIn("classification must be one of bug, crash", "; ".join(
            hist.claude_record_problems({**base, "classification": "gui"})))
        self.assertEqual(hist.claude_record_problems(dict(base, status="error", extra="kept")), [])

    def test_an_answer_takes_an_earlier_verdict(self):
        answer = json.dumps({"type": "claude", "status": "answered", "classification": "question", "summary": "how to",
                             "comment": "### 🤖 orcamon\n\nUnder Help."})
        hist.append(self.path(), {"type": "trigger", "kind": "opened"}, "an earlier run")
        for kind, code in (("reply", 0), ("command", 0), ("opened", 1)):
            hist.append(self.path(), {"type": "trigger", "kind": kind}, common.current_run())
            with mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(hist.cli_append([self.path(), answer]), code, kind)
        self.assertEqual(hist.claude_record_problems({"type": "claude", "status": "answered", "classification": "other",
                                                      "summary": "only thanks"}), [])  # nothing to say

    def test_needs_info_says_what_is_missing(self):
        rec = {"type": "claude", "status": "needs_info", "classification": "bug", "summary": "s", "comment": "c"}
        self.assertIn("missing_info", hist.claude_record_problems(rec)[0])
        self.assertEqual(hist.claude_record_problems(dict(rec, missing_info=["the project file"])), [])

    def test_needs_info_asks_for_two_things_at_most(self):
        record = {"type": "claude", "status": "needs_info", "classification": "bug", "summary": "s", "comment": "c"}
        self.assertEqual(hist.claude_record_problems(dict(record, missing_info=["a", "b"])), [])
        (problem,) = hist.claude_record_problems(dict(record, missing_info=["a", "b", "c"]))
        self.assertIn("missing_info may hold at most 2, not 3", problem)
        # The bot itself asks the reporter to try the nightly that has the fix.
        self.assertIn("leave one thing", hist.claude_record_problems(dict(record, missing_info=["a", "b"], fixed_by=5))[0])
        self.assertEqual(hist.claude_record_problems(dict(record, missing_info=["a"], fixed_by=5)), [])
        self.assertIn("too long", hist.claude_record_problems(dict(record, missing_info=["a"], comment="x" * 20_001))[0])
        self.assertIn("by_design is for", hist.claude_record_problems(dict(record, missing_info=["a"], by_design="ruled"))[0])
        self.assertIn("must be an array", hist.claude_record_problems(dict(record, missing_info=3, fixed_by=5))[0])
        self.assertIn("at least 1", hist.claude_record_problems(dict(record, missing_info=["a"], fixed_by=0))[0])

    def test_a_reproduced_bug_that_may_be_intended_is_recorded_as_such(self):
        record = {"type": "claude", "status": "reproduced", "classification": "bug", "summary": "s",
                  "comment": "**This may be intended:** the tooltip says so."}
        self.assertIn("set by_design", hist.claude_record_problems(record)[0])
        for value in ("possible", "ruled"):
            self.assertEqual(hist.claude_record_problems(dict(record, by_design=value)), [])
        with mock.patch.object(github, "by_maintainer", return_value=False):
            self.assertIn("ruled_in must link", hist.ruling_problems(dict(record, by_design="ruled"))[0])
            self.assertEqual(hist.ruling_problems(dict(record, by_design="possible")), [])
        with mock.patch.object(github, "by_maintainer", return_value=True):
            self.assertEqual(hist.ruling_problems(dict(record, by_design="ruled", ruled_in="x")), [])
        self.assertTrue(hist.claude_record_problems(dict(record, by_design="yes")))
        self.assertEqual(hist.claude_record_problems(dict(record, comment="It crashes.")), [])

    def test_a_bug_that_showed_isnt_fixed_by_what_the_build_has(self):
        record = {"type": "claude", "status": "reproduced", "classification": "bug", "summary": "s", "comment": "c"}
        self.assertIn("leave fixed_by out", hist.claude_record_problems(dict(record, fixed_by=5))[0])

    def test_a_reason_too_long_to_post_is_refused(self):
        record = {"type": "claude", "status": "out_of_scope", "classification": "feature"}
        self.assertEqual(hist.claude_record_problems(dict(record, scope_reason="x" * 300)), [])
        self.assertIn("301 characters", hist.claude_record_problems(dict(record, scope_reason="x" * 301))[0])
        # Nobody posts the reason of an issue that can't be tested here.
        self.assertEqual(hist.claude_record_problems(dict(record, status="cannot_test_here", scope_reason="x" * 301,
                                                          summary="s", comment="c")), [])

    def test_not_reproduced_takes_all_that_settles_the_report(self):
        here, other = common.this_os(), next(o for o in common.OSES if o != common.this_os())
        settled = {"type": "claude", "status": "not_reproduced", "classification": "bug", "summary": "s",
                   "comment": "c", "tested_with": "reporter_files", "reporter_oses": [here], "intermittent": False}

        def problems(**change):
            return "; ".join(hist.claude_record_problems({**settled, **change}))
        self.assertEqual(problems(), "")
        self.assertEqual(problems(tested_with="exact_steps", reporter_oses=[other, here]), "")
        self.assertIn("missing_info", problems(missing_info=["the project file"]))
        self.assertIn("only shows sometimes", problems(intermittent=True))
        self.assertIn("stand-in", problems(tested_with="stand_in"))
        self.assertIn(f"from {other} and this run was on {here}", problems(reporter_oses=[other]))
        self.assertIn("doesn't say which OS", problems(reporter_oses=[]))
        for key in ("tested_with", "reporter_oses", "intermittent"):
            rec = {k: v for k, v in settled.items() if k != key}
            self.assertEqual(hist.claude_record_problems(rec), [f"a not_reproduced record needs {key}"])
        self.assertIn("intermittent must be a boolean", problems(intermittent="no"))
        # A merged fix in the build stands in for the reporter's file and OS, but not for the rest.
        self.assertEqual(problems(fixed_by=5, tested_with="stand_in", reporter_oses=[other]), "")
        self.assertIn("only shows sometimes", problems(fixed_by=5, intermittent=True))
        self.assertIn("missing_info", problems(fixed_by=5, missing_info=["x"]))

    def test_the_reporters_word_that_it_is_gone_settles_the_report(self):
        other = next(o for o in common.OSES if o != common.this_os())
        url = "https://github.com/OrcaSlicer/OrcaSlicer/issues/42#issuecomment-8"
        record = {"type": "claude", "status": "not_reproduced", "classification": "bug", "summary": "s", "comment": "c",
                  "tested_with": "stand_in", "reporter_oses": [other], "intermittent": False}
        self.assertIn("stand-in", "; ".join(hist.claude_record_problems(record)))
        self.assertEqual(hist.claude_record_problems(dict(record, resolved_in=url)), [])
        self.assertIn("missing_info", hist.claude_record_problems(dict(record, resolved_in=url, missing_info=["x"]))[0])
        asking = dict(record, status="needs_info", missing_info=["x"], resolved_in=url)
        self.assertIn("resolved_in goes with not_reproduced", hist.claude_record_problems(asking)[0])
        self.assertEqual(hist.resolution_problems(record, 42), [])
        with mock.patch.object(github, "by_reporter", return_value=False) as asked:
            self.assertIn("leave resolved_in out", hist.resolution_problems(dict(record, resolved_in=url), 42)[0])
        asked.assert_called_once_with("OrcaSlicer/OrcaSlicer", url, 42)
        rec, err = json.dumps(dict(record, resolved_in=url)), io.StringIO()
        with mock.patch.object(github, "by_reporter", return_value=False), mock.patch("sys.stderr", err):
            self.assertEqual(hist.cli_append([self.path(42), rec]), 1)
        self.assertIn("GitHub doesn't confirm this one", err.getvalue())
        with mock.patch.object(github, "by_reporter", return_value=True) as asked:
            self.assertEqual(hist.cli_append([self.path(42), rec]), 0)
        asked.assert_called_once_with("OrcaSlicer/OrcaSlicer", url, 42)

    def test_cli_refuses_a_fix_github_doesnt_confirm(self):
        os.environ["ORCAMON_BUILD"] = "20261221-1651-abcdef1"
        rec = json.dumps({"type": "claude", "status": "not_reproduced", "classification": "bug", "summary": "s",
                          "comment": "Fixed by #5.", "tested_with": "stand_in", "reporter_oses": ["Windows"],
                          "intermittent": False, "fixed_by": 5})
        err = io.StringIO()
        with mock.patch.object(github, "merged_into", return_value=False), mock.patch("sys.stderr", err):
            self.assertEqual(hist.cli_append([self.path(), rec]), 1)
        self.assertIn("#5 is merged and in this run's build: leave fixed_by out", err.getvalue())
        with mock.patch.object(github, "merged_into", return_value=True) as asked:
            self.assertEqual(hist.cli_append([self.path(), rec]), 0)
        asked.assert_called_once_with("OrcaSlicer/OrcaSlicer", 5, "abcdef1")
        self.assertEqual(len(hist.read(self.path())), 1)

    def test_a_bug_that_comes_and_goes_has_a_status_without_a_question(self):
        rec = {"type": "claude", "classification": "crash", "summary": "s", "comment": "c"}
        refused = hist.claude_record_problems(dict(rec, status="not_reproduced", tested_with="reporter_files",
                                                   reporter_oses=[common.this_os()], intermittent=True))
        self.assertIn("or cannot_test_here when the report has all of that already", refused[0])
        self.assertEqual(hist.claude_record_problems(dict(rec, status="cannot_test_here", scope_reason="a race")), [])

    def test_cli_refuses_a_symlink_out_of_the_data_folder(self):
        os.makedirs(os.path.dirname(self.path()))
        target = os.path.join(self.tmp, "victim.txt")
        open(target, "w").close()
        os.symlink(target, self.path())
        self.assertEqual(hist.cli_append([self.path(), '{"type":"claude"}']), 1)
        self.assertEqual(os.path.getsize(target), 0)


class StopHookTest(TempHome):
    def hook(self, payload):
        return hist.stop_hook(io.StringIO(json.dumps(payload)))

    def test_outside_a_run_it_never_blocks(self):
        self.assertEqual(self.hook({}), 0)

    def test_blocks_until_this_runs_record_exists(self):
        os.environ.update(ORCAMON_ISSUE="5", ORCAMON_RUN_ID="9")
        self.assertEqual(self.hook({"stop_hook_active": False}), 2)
        hist.append(hist.path_for(5), {"type": "claude"}, run="8")  # another run's record
        self.assertEqual(self.hook({}), 2)
        hist.append(hist.path_for(5), {"type": "claude"}, run="9")
        self.assertEqual(self.hook({}), 0)

    def test_second_stop_is_allowed(self):
        os.environ.update(ORCAMON_ISSUE="5", ORCAMON_RUN_ID="9")
        self.assertEqual(self.hook({"stop_hook_active": True}), 0)


if __name__ == "__main__":
    unittest.main()

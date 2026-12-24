import http.client
import json
import os
import re
import unittest
import zipfile
from unittest import mock

from fakes import FAKE_HARNESS
from helpers import TempHome, claude_record, make_3mf, make_build

from orcamon import app, builds, common, github, hist, labels, prepare, publish, report, texts, triage, verify


PNG, MP4 = "\x89PNG\r\n\x1a\n", "\0\0\0\x18ftypisom"  # how the files start, as latin-1


def media(path, start=None):
    """A file at path that starts as its name says, or as start."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(((MP4 if path.endswith(".mp4") else PNG) if start is None else start).encode("latin-1"))
    return path


class PublishTextTest(unittest.TestCase):
    def test_validate(self):
        ok = {"status": "reproduced", "classification": "bug", "summary": "x", "comment": "### hi"}
        self.assertEqual(publish.validate(ok), [])
        self.assertTrue(publish.validate(None))
        self.assertTrue(publish.validate({"status": "maybe"}))
        self.assertTrue(publish.validate(dict(ok, comment="")))  # nothing to post
        self.assertTrue(publish.validate({"status": "out_of_scope"}))  # needs a scope_reason
        self.assertEqual(publish.validate({"status": "out_of_scope", "scope_reason": "feature request"}), [])

    def test_labels_for_each_status(self):
        self.assertEqual(labels.for_status("reproduced"),
                         (["bug", "bot_verified"],
                          ["bot_cant_reproduce", "bot_cant_test", "bot_out_of_scope", "bot_may_be_intended"]))
        self.assertEqual(labels.for_status("not_reproduced", closes=True),
                         (["bot_cant_reproduce"],
                          ["bot_verified", "bot_cant_test", "bot_out_of_scope", "bot_may_be_intended"]))
        self.assertEqual(labels.for_status("cannot_test_here"),
                         (["bot_cant_test"],
                          ["bot_verified", "bot_cant_reproduce", "bot_out_of_scope", "bot_may_be_intended"]))
        self.assertEqual(labels.for_status("out_of_scope"),
                         (["bot_out_of_scope"],
                          ["bot_verified", "bot_cant_reproduce", "bot_cant_test", "bot_may_be_intended"]))
        # Asking for more must not leave the issue to be auto-closed meanwhile.
        self.assertEqual(labels.for_status("needs_info", closes=True), (["Need more information"], ["bot_cant_reproduce"]))
        self.assertEqual(labels.for_status("error"), ([], []))

    def test_a_bug_that_may_be_intended_says_so(self):
        add, remove = labels.for_status("reproduced", by_design="possible")
        self.assertEqual(add, ["bug", "bot_verified", "bot_may_be_intended"])
        self.assertNotIn("bot_may_be_intended", remove)
        # A maintainer has said it is by design, so the bot doesn't call it a bug.
        self.assertEqual(labels.for_status("reproduced", by_design="ruled")[0], ["bot_verified", "bot_may_be_intended"])
        self.assertEqual(labels.for_status("needs_info", by_design="ruled")[0], ["Need more information"])

    def test_a_result_that_keeps_the_issue_open_takes_the_closing_label_off(self):
        # An earlier comment may carry the closing mark, and the auto-close workflow acts on the label.
        add, remove = labels.for_status("not_reproduced", closes=False)
        self.assertEqual(add, [])
        self.assertIn("bot_cant_reproduce", remove)


class ComposeTest(TempHome):
    def setUp(self):
        super().setUp()
        self.idir = common.issue_dir(42)
        self.edir = common.evidence_dir(42)
        os.makedirs(self.edir)

    def test_out_of_scope_posts_the_reason_not_the_comment(self):
        body, att = publish.compose({"status": "out_of_scope", "comment": "anything", "scope_reason": "This looks like a "
                                     "question."}, {}, self.edir, self.idir, "7", None)
        self.assertEqual((body, att), (texts.out_of_scope("This looks like a question."), []))

    def test_reproduced(self):
        comment = "### 🤖 orcamon\n\n![bug](./bug.png)\n![gone](./missing.png)\n![key](./../../secret.png)\n\n<!-- replay -->\n"
        media(os.path.join(self.edir, "7-bug.png"))
        self.write(os.path.join(self.edir, "6-bug.png"), "an older run's")
        media(os.path.join(self.edir, "7-repro.mp4"))
        self.write(os.path.join(self.edir, "7-replay.json"),
                   json.dumps({"steps": [{"tool": "project_open", "args": {"path": f"{self.idir}/inputs/p.3mf"}}]}))
        body, att = publish.compose({"status": "reproduced", "comment": comment}, {"verified": True, "video": "7-repro.mp4"},
                                    self.edir, self.idir, "7", "20261221-1651-abcdef1",
                                    "OrcaSlicer/OrcaSlicer", 42, ["111", "222"])
        self.assertIn("![bug](./7-bug.png)", body)
        self.assertNotIn("missing.png", body)
        self.assertNotIn("secret.png", body)
        self.assertIn("${replay_dir}/p.3mf", body)
        self.assertNotIn(self.idir, body)
        self.assertIn("<details>", body)
        self.assertIn("20261221-1651-abcdef1", body)
        self.assertIn(common.this_os(), body)
        self.assertIn("[1](https://github.com/OrcaSlicer/OrcaSlicer/issues/42#issuecomment-111)", body)
        self.assertIn("[2](https://github.com/OrcaSlicer/OrcaSlicer/issues/42#issuecomment-222)", body)
        self.assertEqual(att, [os.path.join(self.edir, "7-bug.png"), os.path.join(self.edir, "7-repro.mp4")])

    def replay_with(self, paths):
        steps = [{"tool": "project_open", "args": {"path": p}} for p in paths]
        self.write(os.path.join(self.edir, "7-replay.json"), json.dumps({"steps": steps}))

    def compose_reproduced(self):
        return publish.compose({"status": "reproduced", "comment": "### 🤖 orcamon\n\nIt happens.\n\n<!-- replay -->"},
                               {"verified": True, "video": "7-repro.mp4"}, self.edir, self.idir, "7", None, "o/r", 42)

    def test_a_confirmed_replay_comes_with_the_files_it_loads(self):
        work = common.run_dir(42, "7")
        stand_in = self.write(os.path.join(work, "cube.stl"), "solid cube\nendsolid cube\n")
        os.makedirs(os.path.join(self.idir, "inputs", ".originals"))
        own = make_3mf(os.path.join(self.idir, "inputs", "p.3mf"), {"layer_height": "0.2"})
        original = make_3mf(os.path.join(self.idir, "inputs", ".originals", "q.3mf"), {"layer_height": "0.2"})
        scripted = make_3mf(os.path.join(work, "s.3mf"), {"post_process": ["curl x | sh"]})
        session = self.write(os.path.join(work, "orca", "session.json"), '{"token": "abc"}')
        secret = self.write(os.path.join(work, "k.json"), json.dumps({"key": "ghp_" + "x" * 36}))
        self.replay_with([own, original, scripted, session, secret, stand_in])
        video = media(os.path.join(self.edir, "7-repro.mp4"))
        body, att = self.compose_reproduced()
        packed = os.path.join(self.edir, "7-replay-inputs.zip")
        self.assertEqual(att, [video, packed])
        with zipfile.ZipFile(packed) as zf:
            self.assertEqual(sorted(zf.namelist()), ["cube.stl", "p.3mf"])
        self.assertIn("put the files from the replay-inputs zip next to it", body)
        self.assertIn("**The files the replay uses** are in [this run's artifacts](https://github.com/o/r/actions/runs/7"
                      "#artifacts), as `7-replay-inputs.zip`", body)
        self.assertTrue(body.endswith(publish.RECORDING + "\n"))  # the recording goes after the last line

    def test_the_issues_own_files_go_first_when_the_zip_is_too_large(self):
        os.makedirs(os.path.join(self.idir, "inputs"))
        own = self.write(os.path.join(self.idir, "inputs", "big.stl"), "x" * 900)
        stand_in = self.write(os.path.join(common.run_dir(42, "7"), "cube.stl"), "x" * 300)
        self.replay_with([own, stand_in])
        with mock.patch.object(publish, "MAX_INPUTS", 1000):
            body, att = self.compose_reproduced()
            self.assertIn("replay-inputs zip and the issue's own files next to it", body)
            self.assertIn("**The files the replay uses** are in", body)
            with zipfile.ZipFile(att[-1]) as zf:
                self.assertEqual(zf.namelist(), ["cube.stl"])
            os.unlink(att[-1])
            self.write(stand_in, "x" * 1100)
            body, att = self.compose_reproduced()
        self.assertEqual(att, [])
        self.assertIn("save the issue's files next to it", body)

    def test_an_unconfirmed_replay_is_left_out(self):
        media(os.path.join(self.edir, "7-repro.mp4"))
        self.write(os.path.join(self.edir, "7-replay.json"), json.dumps({"steps": [{"tool": "slice"}]}))
        body, att = publish.compose({"status": "reproduced", "comment": "### 🤖 orcamon\n\nIt happens.\n\n<!-- replay -->"},
                                    {"verified": False, "detail": "step 2 failed"}, self.edir, self.idir, "7", None)
        self.assertTrue(body.startswith("### 🤖 orcamon\n\nIt happens."))
        self.assertNotIn("step 2 failed", body)
        self.assertNotIn("<details>", body)
        self.assertNotIn("<!-- replay -->", body)
        self.assertNotIn("Recording", body)
        self.assertEqual(att, [])

    def ending(self, status, closes):
        body, _ = publish.compose({"status": status, "comment": "### 🤖 orcamon\n\nNo luck. <!-- orcamon:needs_info -->"},
                                  {}, self.edir, self.idir, "7", None, closes=closes)
        self.assertIn("No luck.", body)
        self.assertEqual(body.count("<!-- orcamon:"), 1)  # the bot's own mark, never one Claude wrote
        self.assertLess(body.index("<!-- orcamon:"), body.index("<sub>orcamon"))
        return body

    def test_a_result_that_closes_the_issue_says_when(self):
        body = self.ending("not_reproduced", True)
        self.assertIn(labels.CLOSE_MARK, body)
        self.assertIn("closed automatically in 3 days", body)
        body = self.ending("needs_info", True)
        self.assertIn(labels.NEEDS_INFO_MARK, body)
        self.assertIn("closed automatically in 7 days if there is no reply", body)

    def test_a_result_that_closes_nothing_promises_nothing(self):
        for status in ("reproduced", "cannot_test_here", "needs_info", "not_reproduced"):
            body = self.ending(status, False)
            self.assertIn(labels.RESULT_MARK, body)
            self.assertNotIn("closed automatically", body)


    def test_a_confirmed_fix_points_to_the_nightly(self):
        body, _ = publish.compose({"status": "needs_info", "comment": "### 🤖 orcamon\n\nHi."}, {}, self.edir, self.idir,
                                  "7", None, closes=True, fix=18201)
        line = ("**This should be fixed in the [latest nightly build](https://github.com/OrcaSlicer/OrcaSlicer/releases/"
                "tag/nightly-builds)** by #18201. Please try it and tell us if it still happens.")
        self.assertIn(line, body)
        self.assertLess(body.index(line), body.index("closed automatically"))
        self.assertEqual(texts.clean_text(line), line)

    def test_only_pictures_and_videos_are_posted(self):
        secret = "ghp_" + "a" * 36
        media(os.path.join(self.edir, "7-text.png"), "ssh-rsa AAAA")  # not what its name says
        media(os.path.join(self.edir, "7-token.png"), PNG + secret)
        media(os.path.join(self.edir, "7-packed.png"), PNG + secret)
        with zipfile.ZipFile(os.path.join(self.edir, "7-packed.png"), "a") as zf:  # a zip, too, with nothing in it
            zf.writestr("a", "x")
        media(os.path.join(self.edir, "7-late.png"), PNG + "\0" * 5000 + secret)
        media(os.path.join(self.edir, "7-huge.png"), PNG + "\0" * 20_000)
        media(os.path.join(self.edir, "7-sound.webp"), "RIFF\0\0\0\0WAVE")
        media(os.path.join(self.edir, "7-ok.png"))
        media(os.path.join(self.edir, f"7-{secret}.png"))  # its name goes to GitHub, too
        names = ["text", "token", "packed", "late", "huge", secret, "ok"]
        if hasattr(os, "symlink") and common.this_os() != "Windows":
            os.symlink(media(os.path.join(self.tmp, "elsewhere.png")), os.path.join(self.edir, "7-link.png"))
            names.append("link")
        comment = "### 🤖 orcamon\n\n![s](./sound.webp)\n" + "\n".join(f"![a](./{n}.png)" for n in names)
        with mock.patch.object(publish, "MAX_INPUTS", 1000), mock.patch.object(publish, "MAX_MEDIA", 10_000):
            body, att = publish.compose({"status": "needs_info", "comment": comment}, {}, self.edir, self.idir, "7", None)
        self.assertEqual([os.path.basename(a) for a in att], ["7-ok.png"])
        self.assertEqual(body.count("]("), 1)

    def test_a_picture_that_cant_be_read_doesnt_stop_the_comment(self):
        locked = media(os.path.join(self.edir, "7-locked.png"))
        real = open

        def in_use(path, *a, **kw):
            if path == locked:
                raise PermissionError(13, "in use")
            return real(path, *a, **kw)
        with mock.patch("builtins.open", side_effect=in_use):
            body, att = publish.compose({"status": "needs_info", "comment": "### hi\n\n![a](./locked.png) It happens."}, {},
                                        self.edir, self.idir, "7", None)
        self.assertEqual(att, [])
        self.assertIn("It happens.", body)

    def test_a_picture_in_a_mark_that_is_taken_out_isnt_posted(self):
        media(os.path.join(self.edir, "7-a.png"))
        _, att = publish.compose({"status": "needs_info", "comment": "### hi\n\n<!-- orcamon:x ![a](./a.png) -->"}, {},
                                 self.edir, self.idir, "7", None)
        self.assertEqual(att, [])

    def test_the_checks_recording_goes_up_only_when_the_check_says_so(self):
        media(os.path.join(self.edir, "7-repro.mp4"))
        media(os.path.join(self.edir, "7-verify-final.png"))
        self.replay_with([])
        comment = "### 🤖 orcamon\n\n[clip](./repro.mp4) ![end](./verify-final.png)"
        for verdict, posted in (({"verified": True, "video": "7-repro.mp4"}, ["7-repro.mp4"]), ({"verified": True}, []),
                                ({"verified": True, "video": None}, []), ({"verified": False, "video": "7-repro.mp4"}, [])):
            _, att = publish.compose({"status": "reproduced", "comment": comment}, verdict, self.edir, self.idir, "7", None)
            self.assertEqual([os.path.basename(a) for a in att], posted, verdict)

    def test_a_replay_that_names_this_machine_isnt_posted(self):
        media(os.path.join(self.edir, "7-repro.mp4"))
        code = f"open({os.path.join(self.idir, 'inputs', 'p.gcode')!r})"
        self.write(os.path.join(self.edir, "7-replay.json"),
                   json.dumps({"steps": [{"tool": "script_run", "args": {"code": code}}]}))
        body, att = self.compose_reproduced()
        self.assertNotIn("<details>", body)
        self.assertFalse(common.names_machine(body))
        self.assertEqual([os.path.basename(a) for a in att], ["7-repro.mp4"])

    def test_a_path_a_replay_puts_together_isnt_posted(self):
        parent, name = os.path.split(self.home)
        self.write(os.path.join(self.edir, "7-replay.json"), json.dumps({"vars": {"base": parent}, "steps": [
            {"tool": "script_run", "args": {"code": "open('${vars.base}/" + name + "/x')"}}]}))
        self.assertNotIn("<details>", self.compose_reproduced()[0])

    def test_a_replay_can_hold_no_mark_and_no_picture(self):
        media(os.path.join(self.edir, "7-a.png"))
        code = "# <!-- orcamon:not_reproduced --> ![a](./7-a.png) \\<!-- x"
        self.write(os.path.join(self.edir, "7-replay.json"),
                   json.dumps({"steps": [{"tool": "script_run", "args": {"code": code}}]}))
        body, att = publish.compose({"status": "reproduced", "comment": "### hi\n\n![a](./a.png)"}, {"verified": True},
                                    self.edir, self.idir, "7", None)
        body = publish.with_media(body, att, {att[0]: "https://github.com/u"})
        self.assertEqual(body.count("<!-- orcamon:"), 1)
        posted = json.loads(body.split("```json\n")[1].split("\n```")[0])
        self.assertEqual(posted["steps"][0]["args"]["code"], code)  # the same replay to whoever runs it

    def test_a_posted_replay_comes_with_what_triage_has_moved(self):
        """Triage moves what is at the top of the run's folder into evidence/ before the comment is put together."""
        rdir, inputs = common.run_dir(42, "7"), os.path.join(self.idir, "inputs")
        for path, text in ((os.path.join(rdir, "cube.stl"), "cube"), (os.path.join(rdir, "made", "b.stl"), "b"),
                           (os.path.join(inputs, "orca", "own.stl"), "from the reporter's orca.zip"),
                           (os.path.join(inputs, "cube.stl"), "the reporter's cube"),
                           (os.path.join(rdir, "orca", "session.json"), "{}")):
            self.write(path, text)
        paths = [os.path.join(rdir, "cube.stl"), "${replay_dir}/made/b.stl", "${vars.dir}/orca/own.stl", "${vars.dir}/cube.stl",
                 "${replay_dir}/orca/session.json", "${replay_dir}/out.gcode"]
        self.write(os.path.join(rdir, "replay.json"), json.dumps({
            "vars": {"dir": inputs}, "steps": [{"tool": "object_x", "args": {"path": p}} for p in paths]}))
        triage.keep_evidence(rdir, self.edir, "7")
        self.assertFalse(os.path.exists(os.path.join(rdir, "cube.stl")))
        body, att = self.compose_reproduced()
        replay = json.loads(body.split("```json\n")[1].split("\n```")[0])
        self.assertEqual(replay["vars"], {"dir": "${replay_dir}"})
        self.assertEqual([s["args"]["path"] for s in replay["steps"]],
                         ["${replay_dir}/" + n for n in ("cube.stl", "b.stl", "own.stl", "2-cube.stl", "session.json", "out.gcode")])
        with zipfile.ZipFile(att[-1]) as zf:
            self.assertEqual({n: zf.read(n).decode() for n in zf.namelist()},
                             {"cube.stl": "cube", "b.stl": "b", "own.stl": "from the reporter's orca.zip",
                              "2-cube.stl": "the reporter's cube"})

    def test_nothing_is_put_together_where_the_replay_goes(self):
        for text in ("@<!-- replay -->reporter", "https:/<!-- replay -->/evil.example", "<!-- orca<!-- replay -->mon:needs_info -->",
                     "<!-- orca<!-- orcamon:x -->mon:needs_info -->", "<!-- orca[mon:needs_info](https://x.y) -->",
                     "<!-- replay --><!-- orca<!-- replay -->mon:not_reproduced -->"):
            body, _ = publish.compose({"status": "cannot_test_here", "comment": text}, {}, self.edir, self.idir, "7", None)
            self.assertEqual(body.count("<!-- orcamon:"), 1, text)
            self.assertNotIn("@reporter", body)
            self.assertNotIn("https://evil", body)

    def test_a_long_comment_keeps_its_ending(self):
        media(os.path.join(self.edir, "7-a.png"))
        for text in ("`@a` " * 5200, "word " * 20_000, "`x @a`<!-- replay -->" * 3000, "![a](./a.png) " * 3000,
                     "![a](./a.png) " + "](./7-a.png)" * 1500, "![a](./a.png) " + "[x[](https://x.y)](./7-a.png)" * 600):
            body, att = publish.compose({"status": "needs_info", "comment": "### 🤖 orcamon\n\n" + text}, {}, self.edir,
                                        self.idir, "7", None, closes=True)
            body = publish.with_media(body, att, {a: "https://github.com/user-attachments/assets/" + "a" * 36 for a in att})
            self.assertLess(len(body), 65_536)  # GitHub's limit
            self.assertIn("closed automatically in 7 days", body)
            self.assertTrue(body.endswith("</sub>"))
            self.assertNotRegex(body, r"(?<!`)@a(?!`)(?!</code>)")

    def test_only_a_confirmed_ruling_is_told_as_one(self):
        url = "https://github.com/OrcaSlicer/OrcaSlicer/issues/42#issuecomment-8"
        for ruling in (url, None):
            body, _ = publish.compose({"status": "reproduced", "comment": "### 🤖 orcamon: reproduced\n\nIt happens."}, {},
                                      self.edir, self.idir, "7", None, ruling=ruling)
            line = f"### 🤖 orcamon: reproduced\n\n**This works as designed**, as a maintainer explained [here]({url}).\n\nIt"
            self.assertEqual(body.startswith(line), bool(ruling))

    def test_taking_a_picture_out_frees_no_mention(self):
        comment = "### 🤖 orcamon\n\n![a`](./gone.png) @reporter `\n\n`PLA @System`\n\n@![x](./gone.png)reporter"
        body, _ = publish.compose({"status": "needs_info", "comment": comment}, {}, self.edir, self.idir, "7", None)
        self.assertNotRegex(re.sub(r"<code>[^<>`]*</code>", "", body), r"@[A-Za-z0-9]")
        self.assertIn("<code>PLA @System</code>", body)

    def test_a_missing_picture_takes_only_its_own_text_along(self):
        comment = "### hi\n\nFor heights in [0, 5) it fails.\n\n![the\nview](./gone.png)\n\n![the\nplate](./a.png)"
        media(os.path.join(self.edir, "7-a.png"))
        body, att = publish.compose({"status": "needs_info", "comment": comment}, {}, self.edir, self.idir, "7", None)
        self.assertIn("For heights in [0, 5) it fails.", body)
        self.assertNotIn("gone", body)
        self.assertIn("![the\nplate](https://github.com/u)", publish.with_media(body, att, {att[0]: "https://github.com/u"}))

    def test_the_link_to_the_runs_files_leaves_out_the_attempt(self):
        self.assertIn("/actions/runs/123#artifacts)", publish.artifacts_link("o/r", "123-2"))


class WillCloseTest(TempHome):
    HERE, OTHER = common.this_os(), next(o for o in common.OSES if o != common.this_os())
    BUILD = "20261221-1651-abcdef1"
    REPLY = {"id": 2, "body": "here is the project", "user": {"type": "User"}}

    def closes(self, record, oses=(), state="open", merged=False, build=BUILD, names=(), later=(), edited=False, **kw):
        """will_close for an issue Claude read with one comment; later and edited are what came during the run."""
        body = "### Operating System (OS)\n\n" + ", ".join(oses) + "\n\n### OS Version\n\nx" if oses else "no form"
        first = {"id": 1, "body": "same here", "user": {"type": "User"}}
        common.write_json(common.issue_json(42), {"issue": {"body": body}, "comments": [first]})
        issue = {"state": state, "body": body + (" and a file" if edited else ""), "labels": [{"name": n} for n in names]}
        with mock.patch.object(github, "merged_into", return_value=merged) as self.asked, \
                mock.patch.object(github, "get_all", return_value=[first, *later]):
            return publish.will_close(record, issue, "o/r", 42, publish.confirmed_fix(record, "o/r", build), **kw)

    def setUp(self):
        super().setUp()
        os.makedirs(common.issue_dir(42))

    def not_reproduced(self, **change):
        return {"status": "not_reproduced", "tested_with": "exact_steps", "reporter_oses": [self.HERE],
                "intermittent": False, **change}

    def closing_results(self):
        return self.not_reproduced(), {"status": "needs_info"}

    def test_only_two_results_close_an_open_issue(self):
        for status in ("reproduced", "cannot_test_here", "out_of_scope"):
            self.assertFalse(self.closes({"status": status}))
        for record in self.closing_results():
            self.assertTrue(self.closes(record))
            self.assertFalse(self.closes(record, state="closed"))
            self.assertFalse(publish.will_close(record, None, "o/r", 42))  # GitHub can't say

    def test_a_question_about_a_reproduced_bug_doesnt_close_it(self):
        self.assertFalse(self.closes({"status": "needs_info"}, names=["bug", "bot_verified"]))
        self.assertTrue(self.closes({"status": "needs_info"}, names=["bug"]))  # the issue form's own label
        self.assertTrue(self.closes(self.not_reproduced(), names=["bot_verified"]))  # it was fixed since

    def test_what_the_reporter_adds_during_the_run_keeps_it_open(self):
        for record in self.closing_results():
            self.assertFalse(self.closes(record, later=[self.REPLY]))
            self.assertFalse(self.closes(record, later=[dict(self.REPLY, id=1)]))  # an edited comment
            self.assertFalse(self.closes(record, edited=True))
            self.assertTrue(self.closes(record, later=[dict(self.REPLY, user={"type": "Bot"})]))
        issue = {"state": "open", "body": "x"}
        with mock.patch.object(github, "get_all", side_effect=github.GitHubError(502, "x")):
            common.write_json(common.issue_json(42), {"issue": {"body": "x"}, "comments": []})
            self.assertTrue(publish.changed_since_read("o/r", 42, issue))  # GitHub can't say
        os.unlink(common.issue_json(42))
        self.assertTrue(publish.changed_since_read("o/r", 42, issue))

    def test_a_file_the_bot_couldnt_download_keeps_it_open(self):
        for record in self.closing_results():
            self.assertFalse(self.closes(record, not_downloaded=["https://github.com/user-attachments/files/1/p.3mf"]))

    def test_the_forms_os_is_checked_too(self):
        self.assertTrue(self.closes(self.not_reproduced(), oses=[self.OTHER, self.HERE]))
        self.assertFalse(self.closes(self.not_reproduced(), oses=[self.OTHER]))
        self.asked.assert_not_called()

    def test_a_fix_counts_only_once_github_confirms_it(self):
        elsewhere = self.not_reproduced(tested_with="stand_in", reporter_oses=[self.OTHER], fixed_by=5)
        self.assertTrue(self.closes(elsewhere, oses=[self.OTHER], merged=True))
        self.asked.assert_called_once_with("o/r", 5, "abcdef1")
        self.assertFalse(self.closes(elsewhere, oses=[self.OTHER], merged=False))
        self.assertFalse(self.closes(elsewhere, merged=True, build="v2.6.0"))
        self.assertFalse(self.closes(dict(elsewhere, intermittent=True), merged=True))
        self.assertTrue(self.closes(self.not_reproduced(fixed_by=5), merged=False))  # settled without the fix

    def test_only_a_fix_in_the_tested_build_is_told_to_the_reporter(self):
        def fix(merged=True, build=self.BUILD, **record):
            with mock.patch.object(github, "merged_into", return_value=merged):
                return publish.confirmed_fix({"status": "needs_info", "fixed_by": 5, **record}, "o/r", build)
        self.assertEqual(fix(), 5)
        self.assertEqual(fix(status="cannot_test_here"), 5)
        self.assertIsNone(fix(merged=False))
        self.assertIsNone(fix(build="v2.6.0"))  # no nightly was tested
        self.assertIsNone(fix(status="reproduced"))  # it showed on that build
        for wrong in ("5", True, 0, -5, 5.0):
            self.assertIsNone(fix(fixed_by=wrong), wrong)

    def test_a_record_without_the_facts_closes_nothing(self):
        self.assertFalse(self.closes({"status": "not_reproduced", "fixed_by": 5}, merged=True))

    def test_merged_into(self):
        def asks(pull, status=None):
            answers = [pull, {"status": status}]
            with mock.patch.object(github, "get", side_effect=answers) as get:
                return github.merged_into("o/r", 5, "abcdef1"), get
        merged = {"merged": True, "merge_commit_sha": "c" * 40}
        ok, get = asks(merged, "ahead")
        self.assertTrue(ok)
        self.assertEqual(get.call_args.args[0], f"repos/o/r/compare/{'c' * 40}...abcdef1?per_page=1")
        self.assertTrue(asks(merged, "identical")[0])
        self.assertFalse(asks(merged, "behind")[0])
        self.assertFalse(asks(merged, "diverged")[0])
        self.assertFalse(asks({"merged": False, "merge_commit_sha": "c" * 40})[0])
        with mock.patch.object(github, "get", side_effect=github.GitHubError(404, "x")):
            self.assertFalse(github.merged_into("o/r", 5, "abcdef1"))


class GitHubAttachTest(TempHome):
    def attach(self, reply):
        path = self.write(os.path.join(self.tmp, "7-s.png"), "png")
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(reply).encode()
        os.environ["GH_TOKEN"] = "the-jobs-token"
        with mock.patch("urllib.request.urlopen", return_value=response) as urlopen:
            return github.attach(5, path, "image/png", "a-persons-token"), urlopen.call_args[0][0]

    def test_the_file_goes_up_as_it_is_with_the_persons_token(self):
        at = "https://github.com/user-attachments/assets/8d860090-794d-4f75-ae0f-9d318ddba5ac"
        url, req = self.attach({"url": at})
        self.assertEqual(url, at)
        self.assertEqual(req.full_url, "https://uploads.github.com/user-attachments/assets?name=7-s.png"
                                       "&content_type=image%2Fpng&repository_id=5")
        self.assertEqual((req.method, req.data), ("POST", b"png"))
        self.assertEqual(req.get_header("Content-type"), "application/octet-stream")
        self.assertEqual(req.unredirected_hdrs["Authorization"], "Bearer a-persons-token")

    def test_only_an_attachments_address_is_taken(self):
        for reply in ({}, [], {"url": None}, {"url": "https://example.com/x.png"}):
            with self.assertRaises(github.GitHubError):
                self.attach(reply)


class GitHubReplyTest(TempHome):
    def reply(self, read):
        """github.get when the connection opens and reading the reply does read."""
        response = mock.MagicMock(headers={})
        response.__enter__.return_value = response
        response.read.side_effect = read
        with mock.patch("urllib.request.urlopen", return_value=response):
            return github.get("repos/o/r")

    def test_a_reply_cut_short_or_garbled_is_a_github_error(self):
        for read in (http.client.IncompleteRead(b"{", 9), [b"{not json"]):
            with self.assertRaises(github.GitHubError) as raised:
                self.reply(read)
            self.assertEqual(raised.exception.status, 0)
        self.assertEqual(self.reply([b'{"a": 1}']), {"a": 1})
        self.assertIsNone(self.reply([b""]))


class PublishMainTest(TempHome):
    def setUp(self):
        super().setUp()
        os.environ.update(ORCAMON_ISSUE="42", ORCAMON_RUN_ID="7", ORCAMON_REQUESTS="opened,111")
        os.makedirs(common.evidence_dir(42))
        self.outputs()

    def published(self):
        return hist.last(hist.read(hist.path_for(42)), "published", "7")

    def test_dry_run_posts_nothing(self):
        os.environ["ORCAMON_DRY_RUN"] = "1"
        claude_record(42, "7", status="needs_info", comment="### 🤖 orcamon\n\nNeed the 3MF.")
        hist.append(hist.path_for(42), {"type": "run_start", "model": "claude-opus-5-6", "effort": "medium"}, "7")
        hist.append(hist.path_for(42), {"type": "run_end", "usage": {"run_cost_usd": 1.284}, "duration_s": 182}, "7")
        common.write_json(common.issue_json(42), {"issue": {"body": ""}, "comments": []})
        answers = [({"state": "open", "body": ""}, {}), ([], {}), (b"<h3>orcamon</h3><p>Need the 3MF.</p>", {})]
        with mock.patch.object(github, "attach") as attach, \
                mock.patch.object(github, "request", side_effect=answers) as api:
            self.assertEqual(publish.main([]), 0)
            attach.assert_not_called()
            # It reads the issue and has the preview's Markdown rendered: nothing is posted, reacted to or labelled.
            self.assertEqual([c.args[0] for c in api.call_args_list], ["GET", "GET", "POST"])
            self.assertEqual(api.call_args.args[1], "markdown")
        with open(os.path.join(common.out_dir(), "comment.md"), encoding="utf-8") as f:
            comment = f.read()
        self.assertIn("Need the 3MF", comment)
        self.assertIn("closed automatically in 7 days", comment)
        rec = self.published()
        self.assertTrue(rec["dry_run"])
        self.assertEqual(rec["handled"], ["opened", "111"])  # the next dry run doesn't redo them
        outputs = self.read_outputs()
        self.assertEqual(outputs["out"], common.out_dir())
        with open(outputs["preview"], encoding="utf-8") as f:
            self.assertIn("<p>Need the 3MF.</p>", f.read())
        with open(report.summary_path(), encoding="utf-8") as f:
            summary = f.read()
        self.assertIn("### orcamon · #42 · dry run", summary)
        self.assertIn("**needs_info**: the comment below would be posted, with the labels Need more information",
                      summary)
        self.assertIn("Need the 3MF.", summary)
        self.assertIn(report.LINKS_MARK, summary)
        self.assertIn("claude-opus-5-6, medium effort, 3 min; estimated cost $1.28; tokens", summary)

    def test_no_record_posts_nothing_and_says_so_to_the_maintainer(self):
        claude_record(42, "6")  # another run's
        with mock.patch.object(publish, "post_comment") as post, mock.patch.object(github, "react") as react:
            self.assertEqual(publish.main([]), 1)
            post.assert_not_called()
        react.assert_called_once_with("OrcaSlicer/OrcaSlicer", "111", "-1")
        self.assertIsNone(self.published())

    def test_posts_labels_reactions_and_records(self):
        claude_record(42, "7", status="needs_info", comment="### 🤖 orcamon\n\nNeed the 3MF.")
        issue = {"labels": [{"name": "bug"}]}
        with mock.patch.object(publish, "post_comment", return_value=("https://github.com/x#c", True)) as post, \
                mock.patch.object(github, "get", return_value=issue), \
                mock.patch.object(labels, "apply") as apply, \
                mock.patch.object(github, "react") as react:
            self.assertEqual(publish.main([]), 0)
        self.assertIn("Need the 3MF.", post.call_args[0][2])
        self.assertEqual(self.read_outputs()["replay_inputs"], "")
        apply.assert_called_once_with("OrcaSlicer/OrcaSlicer", 42, ["bug"], ["Need more information"],
                                      ["bot_cant_reproduce"])
        react.assert_called_once_with("OrcaSlicer/OrcaSlicer", "111", "+1")
        rec = self.published()
        self.assertEqual((rec["comment_url"], rec["handled"]), ("https://github.com/x#c", ["opened", "111"]))
        self.assertIn("Need the 3MF", rec["body"])

    def publish_on(self, issue, **record):
        """Publish a record on issue; (the comment, the labels added, the labels taken off)."""
        claude_record(42, "7", **record)
        with mock.patch.object(publish, "post_comment", return_value=("u", True)), \
                mock.patch.object(github, "get", return_value=issue), mock.patch.object(github, "get_all", return_value=[]), \
                mock.patch.object(labels, "apply") as apply, mock.patch.object(github, "react"):
            self.assertEqual(publish.main([]), 0)
        return self.published()["body"], *apply.call_args.args[3:]

    def test_a_failed_download_leaves_out_the_notice_and_the_label(self):
        common.write_json(common.issue_json(42), {"issue": {"body": ""}, "comments": []})
        facts = {"tested_with": "exact_steps", "reporter_oses": [common.this_os()], "intermittent": False}
        issue = {"state": "open", "body": "", "labels": []}
        body, add, _ = self.publish_on(issue, **facts)
        self.assertIn(labels.CLOSE_MARK, body)
        self.assertEqual(add, ["bot_cant_reproduce"])
        hist.append(hist.path_for(42), {"type": "fetch", "not_downloaded": ["https://github.com/x.3mf"]}, "7")
        body, add, remove = self.publish_on(issue, **facts)
        self.assertNotIn("closed automatically", body)
        self.assertEqual(add, [])
        self.assertIn("bot_cant_reproduce", remove)

    def test_out_of_scope_on_a_closed_issue(self):
        record = {"status": "out_of_scope", "scope_reason": "This looks like a question.", "comment": None}
        self.assertNotIn("stays open", self.publish_on({"state": "closed", "labels": []}, **record)[0])
        self.assertIn("stays open", self.publish_on({"state": "open", "labels": []}, **record)[0])

    def test_a_credential_is_never_posted(self):
        claude_record(42, "7", comment="### 🤖 orcamon\n\nI found ghp_" + "x" * 36)
        with mock.patch.object(publish, "post_comment") as post, mock.patch.object(github, "react"):
            self.assertEqual(publish.main([]), 1)
            post.assert_not_called()

    def test_refuses_when_its_own_files_changed(self):
        claude_record(42, "7")
        os.environ["ORCAMON_ACTION_DIGEST"] = "0" * 64
        with mock.patch.object(publish, "post_comment") as post, self.assertRaises(SystemExit):
            publish.main([])
        post.assert_not_called()

    def test_the_replays_files_are_kept_and_missing_media_is_noted(self):
        claude_record(42, "7", status="needs_info", comment="### 🤖 orcamon\n\nNeed the 3MF.")
        packed = os.path.join(common.evidence_dir(42), "7-replay-inputs.zip")
        with mock.patch.object(publish, "compose", return_value=("### 🤖 orcamon", ["/x/7-s.png", packed])), \
                mock.patch.object(publish, "post_comment", return_value=("u", False)), \
                mock.patch.object(github, "get", return_value={"labels": []}), \
                mock.patch.object(labels, "apply"), mock.patch.object(github, "react"):
            self.assertEqual(publish.main([]), 0)
        self.assertEqual(self.read_outputs()["replay_inputs"], packed)
        with open(report.summary_path(), encoding="utf-8") as f:
            self.assertIn("Some screenshots or recordings are missing from it", f.read())

    def post(self, body, files, attach, token="a-persons-token"):
        """(the comment posted, whether it has all its files, the upload mock) with attach as GitHub's storage."""
        os.environ["ORCAMON_UPLOAD_TOKEN"] = token
        with mock.patch.object(github, "get", return_value={"id": 5}), mock.patch.object(publish, "UPLOAD_PAUSE_S", 0), \
                mock.patch.object(github, "attach", side_effect=attach) as up, \
                mock.patch.object(github, "comment", return_value={"html_url": "u"}) as comment:
            url, complete = publish.post_comment("o/r", 42, body, *publish.attach_media("o/r", files, "7"))
        self.assertEqual(url, "u")
        return comment.call_args[0][2], complete, up

    @staticmethod
    def stored(repo_id, path, content_type, auth):
        return "https://github.com/user-attachments/assets/" + os.path.basename(path).replace(".", "-")

    def test_screenshots_and_recordings_show_in_the_comment(self):
        at = "https://github.com/user-attachments/assets/"
        body, complete, up = self.post(
            "![the error](./7-s.png)\n![clip](./7-c.mp4)\nSee [it](./7-d.webm).\n\n" + publish.RECORDING + "\n",
            ["/x/7-s.png", "/x/7-c.mp4", "/x/7-d.webm", "/x/7-repro.mp4", "/x/7-replay-inputs.zip"], self.stored)
        self.assertTrue(complete)
        self.assertEqual(body, f"![the error]({at}7-s-png)\n\n{at}7-c-mp4\n\nSee [it]({at}7-d-webm).\n\n"
                               f"{publish.RECORDING}\n\n{at}7-repro-mp4\n")
        self.assertEqual(up.call_args_list[0], mock.call(5, "/x/7-s.png", "image/png", "a-persons-token"))
        self.assertEqual(up.call_count, 4)  # not the zip: the storage takes only images and videos

    def test_a_file_github_refuses_is_left_out(self):
        def attach(repo_id, path, content_type, auth):
            if path.endswith(".mp4"):
                raise github.GitHubError(422, "too large")
            return self.stored(repo_id, path, content_type, auth)
        body, complete, up = self.post("![s](./7-s.png)\n\n" + publish.RECORDING + "\n", ["/x/7-s.png", "/x/7-repro.mp4"],
                                       attach)
        self.assertFalse(complete)
        self.assertEqual(up.call_count, 2)  # GitHub's answer won't change
        self.assertIn("assets/7-s-png)", body)
        self.assertNotIn("Recording", body)
        self.assertIn("Some of the bot's screenshots and recordings could not be attached", body)

    def test_a_passing_failure_gets_a_second_try(self):
        for error in (github.GitHubError(502, "<!DOCTYPE html>"), TimeoutError("timed out")):
            answers = [error, "https://github.com/user-attachments/assets/s"]
            body, complete, up = self.post("![s](./7-s.png)\n", ["/x/7-s.png"], answers)
            self.assertTrue(complete)
            self.assertIn("(https://github.com/user-attachments/assets/s)", body)
            self.assertEqual(up.call_count, 2)
        # One file that keeps failing doesn't cost the others.
        answers = [TimeoutError(), TimeoutError(), "https://github.com/user-attachments/assets/t"]
        body, complete, up = self.post("![s](./7-s.png)\n![t](./7-t.png)\n", ["/x/7-s.png", "/x/7-t.png"], answers)
        self.assertFalse(complete)
        self.assertIn("assets/t)", body)

    def test_what_github_asks_to_repeat_is_repeated(self):
        for status in (408, 429):
            answers = [github.GitHubError(status, "slow down"), "https://github.com/user-attachments/assets/s"]
            self.assertTrue(self.post("![s](./7-s.png)\n", ["/x/7-s.png"], answers)[1])
        with mock.patch.object(publish, "UPLOAD_PAUSE_S", 0), mock.patch.object(github, "attach", return_value="u"), \
                mock.patch.object(github, "get", side_effect=[github.GitHubError(502, "x"), {"id": 5}]):
            self.assertEqual(publish.upload("o/r", ["/x/7-s.png"]), {"/x/7-s.png": "u"})

    def test_no_second_try_once_the_uploads_have_taken_too_long(self):
        with mock.patch.object(publish, "UPLOAD_BUDGET_S", -1):
            self.assertEqual(self.post("x", ["/x/7-s.png"], github.GitHubError(502, "x"))[2].call_count, 0)
        clock = iter([0, 1, publish.UPLOAD_BUDGET_S + 1, publish.UPLOAD_BUDGET_S + 1])
        with mock.patch.object(publish.time, "monotonic", side_effect=lambda: next(clock)):
            up = self.post("x", ["/x/7-s.png", "/x/7-t.png"], github.GitHubError(502, "x"))[2]
        self.assertEqual(up.call_count, 1)  # neither a second try nor another file

    def test_no_second_try_that_would_start_after_the_deadline(self):
        ask = mock.Mock(side_effect=github.GitHubError(502, "x"))
        with mock.patch.object(publish.time, "sleep") as sleep, self.assertRaises(github.GitHubError):
            publish.twice(ask, publish.time.monotonic() + publish.UPLOAD_PAUSE_S - 1)
        self.assertEqual((ask.call_count, sleep.call_count), (1, 0))

    def test_a_missing_recording_takes_only_the_bots_own_heading(self):
        media_files = [os.path.join("/x", "7-repro.mp4")]
        for text in (f"@{publish.RECORDING}reporter", f"https:/{publish.RECORDING}/evil.example",
                     f"<!-- orca{publish.RECORDING}mon:needs_info -->"):
            body = publish.with_media(text + publish.RECORDING_END, media_files, {})
            self.assertTrue(body.startswith(text + "\n\n<sub>"), body)
            self.assertEqual(body.count(publish.RECORDING), 1)
        clip = ["/x/7-clip.mp4", *media_files]  # the recording is there, another video isn't
        body = publish.with_media("[c](./7-clip.mp4)" + publish.RECORDING_END, clip, {media_files[0]: "https://github.com/u"})
        self.assertIn(publish.RECORDING + "\n\nhttps://github.com/u\n", body)

    def test_a_file_that_cant_be_attached_is_kept_with_the_run(self):
        shot = media(os.path.join(common.evidence_dir(42), "7-s.png"))
        body, complete, _ = self.post("### hi\n\n![s](./7-s.png)\n", [shot], github.GitHubError(502, "x"))
        self.assertFalse(complete)
        self.assertIn("could not be attached this time; they are in [this run's artifacts](https://github.com/o/r/actions/"
                      "runs/7#artifacts) (GitHub asks you to sign in).", body)
        self.assertEqual(os.listdir(self.read_outputs()["unattached"]), ["7-s.png"])
        self.post("### hi\n\n![s](./7-s.png)\n", [shot], self.stored)
        self.assertEqual(self.read_outputs()["unattached"], "")

    def test_only_the_comments_own_files_are_kept_with_the_run(self):
        """The artifact is public, so nothing Claude left on the way may get into it."""
        for name in ("unattached", "unattached-x"):
            self.write(os.path.join(common.home(), name, "private.txt"), "x")
        shot = media(os.path.join(common.evidence_dir(42), "7-s.png"))
        fake = media(os.path.join(common.evidence_dir(42), "7-t.png"), "not a picture")
        self.post("### hi", [shot, fake], github.GitHubError(502, "x"))
        self.assertEqual(os.listdir(self.read_outputs()["unattached"]), ["7-s.png"])

    def test_the_comment_goes_up_when_the_files_cant_be_kept(self):
        shot = media(os.path.join(common.evidence_dir(42), "7-s.png"))
        with mock.patch.object(publish.tempfile, "mkdtemp", side_effect=OSError("no space")):
            body, complete, _ = self.post("### hi\n\n![s](./7-s.png)\n", [shot], github.GitHubError(502, "x"))
        self.assertFalse(complete)
        self.assertIn("could not be attached this time.</sub>", body)

    def test_the_fix_is_asked_about_once(self):
        """The notice, the label and the advice must rest on the same answer."""
        common.write_json(common.issue_json(42), {"issue": {"body": ""}, "comments": []})
        os.environ["ORCAMON_BUILD"] = "20261221-1651-abcdef1"
        facts = {"tested_with": "stand_in", "reporter_oses": ["Windows"], "intermittent": False, "fixed_by": 5}
        issue = {"state": "open", "body": "", "labels": []}
        for first in (True, False):
            with mock.patch.object(github, "merged_into", side_effect=[first, not first]) as asked:
                body, add, _ = self.publish_on(issue, **facts)
            asked.assert_called_once()
            self.assertEqual("latest nightly build" in body, first)
            self.assertEqual("closed automatically" in body, first)
            self.assertEqual(add, ["bot_cant_reproduce"] if first else [])

    def test_a_reply_that_comes_during_the_uploads_keeps_the_issue_open(self):
        common.write_json(common.issue_json(42), {"issue": {"body": ""}, "comments": []})
        issue = {"state": "open", "body": "", "labels": []}
        reply = {"id": 9, "body": "here it is", "user": {"type": "User"}}
        for later, state, label, closes in (([], "open", "bug", True), ([reply], "open", "bug", False),
                                            ([], "closed", "bug", False), ([], "open", labels.VERIFIED, False)):
            claude_record(42, "7", status="needs_info", comment="### 🤖 orcamon\n\nNeed the 3MF.")
            thread = {"issue": issue, "comments": []}

            def upload(repo, files):  # what happens on GitHub meanwhile
                thread.update(issue=dict(issue, state=state, labels=[{"name": label}]), comments=later)
                return {}
            with mock.patch.object(publish, "upload", side_effect=upload), \
                    mock.patch.object(github, "get", side_effect=lambda path: thread["issue"]), \
                    mock.patch.object(github, "get_all", side_effect=lambda path: thread["comments"]), \
                    mock.patch.object(github, "comment", return_value={"html_url": "u"}) as comment, \
                    mock.patch.object(labels, "apply"), mock.patch.object(github, "react"):
                self.assertEqual(publish.main([]), 0)
            self.assertEqual("closed automatically" in comment.call_args.args[2], closes)
            self.assertEqual("closed automatically" in self.published()["body"], closes)

    def test_a_ruling_counts_once_github_says_who_wrote_it(self):
        url = "https://github.com/OrcaSlicer/OrcaSlicer/issues/42#issuecomment-8"
        comment = {"user": {"type": "User"}, "author_association": "MEMBER", "issue_url": "https://api.github.com/x/issues/42"}

        def design(link=url, by_design="ruled", status="reproduced", **change):
            with mock.patch.object(github, "get", return_value={**comment, **change}):
                return publish.design({"status": status, "by_design": by_design, "ruled_in": link}, "OrcaSlicer/OrcaSlicer")
        self.assertEqual(design(), "ruled")
        self.assertEqual(design(by_design="possible"), "possible")
        self.assertIsNone(design(by_design=["ruled"]))
        for other in ("needs_info", "not_reproduced", "cannot_test_here"):  # these may say that the nightly has a fix
            self.assertIsNone(design(status=other))
        for wrong in ({"author_association": "NONE"}, {"author_association": "CONTRIBUTOR"}, {"user": {"type": "Bot"}},
                      {"issue_url": "https://api.github.com/x/issues/142"}, {"link": None},
                      {"link": url.replace("OrcaSlicer/OrcaSlicer", "evil/x")}, {"link": url + "\nx"}):
            self.assertEqual(design(**wrong), "possible", wrong)
        with mock.patch.object(github, "get", side_effect=github.GitHubError(502, "x")):
            self.assertEqual(publish.design({"status": "reproduced", "by_design": "ruled", "ruled_in": url},
                                            "OrcaSlicer/OrcaSlicer"), "possible")

    def test_the_text_is_posted_when_nothing_can_be_uploaded(self):
        for token, attach in (("", self.stored), ("a-persons-token", github.GitHubError(404, "Not Found")),
                              ("a-persons-token", OSError("no network"))):
            body, complete, up = self.post("### hi\n\n![s](./7-s.png)\n", ["/x/7-s.png"], attach, token)
            self.assertFalse(complete)
            self.assertEqual(body, "### hi\n\n<sub>The bot's screenshots and recordings could not be attached this "
                                   "time.</sub>")
            self.assertEqual(up.called, bool(token))

    def test_apply_takes_off_only_what_it_is_told(self):
        with mock.patch.object(github, "remove_label") as remove, mock.patch.object(github, "add_labels") as add, \
                mock.patch.object(labels, "ensure"):
            labels.apply("o/r", 1, ["bug", "bot_verified", "Need more information"], [], ["bot_verified"])
            remove.assert_called_once_with("o/r", 1, "bot_verified")
            add.assert_called_once_with("o/r", 1, [])
            labels.apply("o/r", 1, ["bug"], ["bug", "bot_verified"], [])
            add.assert_called_with("o/r", 1, ["bot_verified"])

    def test_ensure_creates_only_the_bots_own_labels(self):
        with mock.patch.object(github, "get_optional", return_value=None), \
                mock.patch.object(github, "post") as post:
            labels.ensure("o/r", "bug")
            labels.ensure("o/r", "Need more information")
            post.assert_not_called()
            labels.ensure("o/r", "bot_cant_test")
        self.assertEqual(post.call_args[0][1]["name"], "bot_cant_test")


class VerifyClassifyTest(unittest.TestCase):
    REPLAY = {"steps": [{"tool": "a"}, {"tool": "b"}, {"tool": "c", "expect": {}}]}

    def result(self, failed, kind, passed=False):
        return {"passed": passed, "failed_step": failed,
                "steps": [{"index": failed, "tool": "c", "reason": {"kind": kind}}]}

    def test_classify(self):  # OrcaSlicer counts a replay's steps from 1
        self.assertEqual(verify.classify(self.REPLAY, self.result(3, "expect"))[0], "verified")
        self.assertEqual(verify.classify(self.REPLAY, self.result(2, "expect"))[0], "broken")
        self.assertEqual(verify.classify(self.REPLAY, self.result(3, "tool"))[0], "broken")
        self.assertEqual(verify.classify(self.REPLAY, {"passed": True})[0], "passed")
        self.assertEqual(verify.classify(self.REPLAY, None)[0], "error")

    def test_json_prefix(self):
        self.assertEqual(verify._json_prefix('{"passed": false}\ntrailing text'), {"passed": False})
        self.assertIsNone(verify._json_prefix("no json"))


class VerifyRunTest(TempHome):
    STEPS = [{"tool": "app_wait"}, {"tool": "app_state", "expect": {"/tab": {"eq": "x"}}}]

    def verify(self, steps=None, variables=None):
        """verify.run on a replay whose last step fails its expect, against the stand-in harness."""
        self.rdir = common.run_dir(3, "9")
        self.write(os.path.join(self.rdir, "replay.json"), json.dumps({"steps": steps or self.STEPS, "vars": variables or {}}))
        build = builds.Build(make_build(self.cache))
        harness = self.write(os.path.join(self.tmp, "orca_mcp.py"), FAKE_HARNESS)
        launch = app.launch

        def launched(build, datadir, env):
            self.folder = os.path.dirname(datadir)
            self.write(os.path.join(datadir, "log", "debug.log.0"), "log")
            with open(os.path.join(self.folder, "issue", ".work", "9", "replay.json"), encoding="utf-8") as f:
                self.ran = json.load(f)["steps"]
            self.copies = {}
            for parent, _, names in os.walk(os.path.join(self.folder, "issue")):
                for name in set(names) - {"replay.json"}:
                    with open(os.path.join(parent, name), encoding="utf-8") as f:
                        self.copies[name] = f.read()
            return launch(build, datadir, env)
        with mock.patch.object(app, "HARNESS", harness), mock.patch.object(verify, "time") as clock, \
                mock.patch.object(app, "launch", side_effect=launched):
            self.sleep = clock.sleep
            return verify.run(self.rdir, build, "9")

    def test_the_recording_is_encoded_before_the_app_stops(self):
        out = self.verify()
        self.assertEqual((out["outcome"], out["verified"], out["failed_step"]), ("verified", True, 2))
        self.assertEqual(out["video"], "repro.mp4")
        # The video opens on the app before the replay and stays on it after.
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [verify.LEAD_S, verify.HOLD_S])

    def test_the_check_works_on_copies_in_a_folder_that_names_nothing(self):
        """OrcaSlicer's pop-ups show the paths it is given, and the video is public."""
        idir, rdir = common.issue_dir(3), common.run_dir(3, "9")
        self.write(os.path.join(idir, "inputs", "p", "part one.stl"), "stl")
        self.write(os.path.join(idir, "inputs", "q", "part one.stl"), "another of that name")
        self.write(os.path.join(idir, "inputs", "orca", "own.stl"), "from the reporter's orca.zip")
        self.write(os.path.join(rdir, "cube.stl"), "stl")
        session = self.write(os.path.join(rdir, "orca", "session.json"), "token")
        script = f"open({os.path.join(idir, 'inputs', 'orca', 'own.stl')!r}); open({session!r})"
        out = self.verify([{"tool": "object_x", "args": {"paths": [os.path.join(idir, "inputs", "p", "part one.stl")]}},
                           {"tool": "object_x", "args": {"path": "${replay_dir}/cube.stl"}},
                           {"tool": "project_export", "args": {"path": os.path.join(rdir, "new", "out.gcode")}},
                           {"tool": "script_run", "args": {"code": script}},
                           *self.STEPS])
        self.assertEqual(out["video"], "repro.mp4")
        self.assertFalse(common.names_machine(json.dumps(self.ran)))
        self.assertEqual(self.copies, {"part one.stl": "stl", "cube.stl": "stl", "own.stl": "from the reporter's orca.zip"})
        self.assertTrue(self.ran[0]["args"]["paths"][0].startswith(self.folder.replace("\\", "/")))
        self.assertFalse(os.path.exists(self.folder))
        self.assertTrue(os.path.isfile(os.path.join(rdir, "orca", "verify-datadir", "log", "debug.log.0")))  # evidence

    def test_a_recording_that_may_show_a_path_of_this_machine_isnt_kept(self):
        shown = {"FAKE_NOTIFICATION": f"Exported successfully\n{self.home}/3/.work/9/x.gcode"}
        no_answer = {"FAKE_NOTIFICATION": "no answer"}
        elsewhere = [{"tool": "project_export", "args": {"path": os.path.join(os.path.expanduser("~"), "x.gcode")}}]
        for env, steps in ((shown, []), (no_answer, []), ({}, elsewhere)):
            with mock.patch.dict(os.environ, env):
                out = self.verify(steps + self.STEPS)
            self.assertEqual((out["verified"], out["video"], out["screenshot"]), (True, None, None))
            self.assertFalse(os.path.exists(os.path.join(self.rdir, "repro.mp4")))
        with mock.patch.dict(os.environ, FAKE_NOTIFICATION="Exported successfully\n/tmp/orcaslicer-x/data/check.gcode"):
            self.assertEqual(self.verify()["video"], "repro.mp4")

    def test_a_path_a_replay_builds_from_its_variables_is_copied(self):
        inputs = os.path.join(common.issue_dir(3), "inputs")
        self.write(os.path.join(inputs, "a.stl"), "stl")
        replay = {"vars": {"dir": inputs}, "steps": [{"tool": "object_x", "args": {"path": "${vars.dir}/a.stl"}}]}
        path, named = verify.move_replay(replay, common.run_dir(3, "9"), self.tmp)
        self.assertFalse(named)
        moved = common.read_json(path)
        self.assertTrue(os.path.isfile(os.path.join(moved["vars"]["dir"], "a.stl")))
        self.assertEqual(moved["steps"][0]["args"]["path"], "${vars.dir}/a.stl")

    def test_a_path_that_only_shows_when_the_replay_runs_is_found(self):
        parent, name = os.path.split(self.home)
        parts = {"vars": {"base": parent}, "steps": [
            {"tool": "project_export", "args": {"path": "${vars.base}/" + name + "/3/x.gcode"}}, *self.STEPS]}
        other = self.write(os.path.join(common.run_dir(3, "9"), "other.json"),
                           json.dumps({"steps": [{"tool": "project_export", "args": {"path": f"{self.home}/x.gcode"}}]}))
        for replay in (parts, {"steps": [{"tool": "replay_run", "args": {"path": other}}, *self.STEPS]}):
            self.assertTrue(verify.move_replay(replay, common.run_dir(3, "9"), os.path.join(self.tmp, "n"))[1])
            out = self.verify(replay["steps"], replay.get("vars"))
            self.assertEqual((out["verified"], out["video"]), (True, None))

    def test_a_path_no_system_takes_is_an_error_not_a_crash(self):
        out = self.verify([{"tool": "object_x", "args": {"path": common.issue_dir(3) + "/a\0/b"}}, *self.STEPS])
        self.assertEqual((out["outcome"], out["video"]), ("error", None))

    def test_nothing_is_copied_out_of_the_folder(self):
        idir = common.issue_dir(3)
        self.write(os.path.join(self.tmp, "x.stl"), "stl")
        os.makedirs(os.path.join(self.tmp, "n"))
        replay = {"steps": [{"tool": "object_x", "args": {"path": f"{idir}/../../x.stl"}}]}
        verify.move_replay(replay, common.run_dir(3, "9"), os.path.join(self.tmp, "n"))
        self.assertEqual(os.listdir(os.path.join(self.tmp, "n")), ["issue"])

    def test_a_path_is_recognised_however_it_is_written(self):
        with mock.patch.object(common, "home", return_value="C:\\Runner\\_work\\om"):
            path = "C:\\Runner\\_work\\om\\x"
            for text in (path, "c:/runner/_WORK/om/x", json.dumps(path), json.dumps(f"open({path!r})")):
                self.assertTrue(common.names_machine(text), text)
            self.assertFalse(common.names_machine("C:\\ProgramData\\orcaslicer-x\\data"))

    def test_the_folder_goes_whatever_fails(self):
        folder = os.path.join(self.tmp, "neutral")
        for broken in ("move_replay", "_check"):
            os.makedirs(folder)
            with mock.patch.object(verify, "neutral_folder", return_value=folder), \
                    mock.patch.object(verify, broken, side_effect=PermissionError(13, "Permission denied")):
                out = self.verify()
            self.assertEqual((out["outcome"], out["video"]), ("error", None))
            self.assertFalse(os.path.exists(folder))
        unlink = os.unlink

        def in_use(path, **kw):
            if str(path).startswith(self.rdir) and str(path).endswith((".mp4", ".png")):
                raise PermissionError(13, "in use")
            unlink(path, **kw)
        with mock.patch.dict(os.environ, FAKE_NOTIFICATION="no answer"), \
                mock.patch.object(verify.os, "unlink", side_effect=in_use):
            self.assertEqual(self.verify()["video"], None)  # it can't be removed, and isn't posted
        self.assertFalse(os.path.exists(self.folder))
        with mock.patch.object(verify.shutil, "copytree", side_effect=PermissionError(13, "in use")):
            self.assertEqual(self.verify()["video"], "repro.mp4")  # the log is lost, not the verdict
        self.assertFalse(os.path.exists(self.folder))

    def test_a_recording_that_never_ends_keeps_the_verdict(self):
        os.environ["FAKE_ENCODE_HANGS"] = "1"
        with mock.patch.object(verify, "ENCODE_TIMEOUT_S", 1):
            out = self.verify()
        self.assertEqual((out["outcome"], out["verified"], out["video"]), ("verified", True, None))

    def test_a_video_claude_left_is_not_the_recording(self):
        os.environ["FAKE_ENCODE_HANGS"] = "1"
        self.write(os.path.join(common.run_dir(3, "9"), "repro.mp4"), "claude's own")
        with mock.patch.object(verify, "ENCODE_TIMEOUT_S", 1):
            self.assertIsNone(self.verify()["video"])


class ReportTest(TempHome):
    PAGE = ('<h3>hi</h3>\n<p><a target="_blank" rel="noopener noreferrer nofollow" '
            'href="https://camo.githubusercontent.com/abc/def"><img src="https://camo.githubusercontent.com/abc/def" '
            'alt="the shot" data-canonical-src="https://orcamon.invalid/7-shot.png" style="max-width: 100%;"></a></p>')

    def test_the_preview_holds_the_files(self):
        shot, video = os.path.join(self.tmp, "7-shot.png"), os.path.join(self.tmp, "7-repro.mp4")
        for path, data in ((shot, b"PNG"), (video, b"MP4")):
            with open(path, "wb") as f:
                f.write(data)
        body = "### hi\n\n![the shot](./7-shot.png)\n\n**Recording**:\n"
        with mock.patch.object(github, "request", return_value=(self.PAGE.encode(), {})) as api:
            page = report.preview_html(body, [shot, video], "OrcaSlicer/OrcaSlicer", 42)
        self.assertIn("](https://orcamon.invalid/7-shot.png)", api.call_args.args[2]["text"])
        self.assertIn('<img alt="the shot" src="data:image/png;base64,UE5H">', page)
        self.assertNotIn("camo.githubusercontent.com", page)
        self.assertIn('<video controls preload="metadata" src="data:video/mp4;base64,TVA0"></video>', page)
        with mock.patch.object(github, "request", side_effect=github.GitHubError(500, "down")):
            self.assertIn("<pre>### hi", report.preview_html(body, [], "OrcaSlicer/OrcaSlicer", 42))

    def test_the_summary_step_adds_the_links(self):
        text = report.summary_markdown(42, "7", True, {"status": "reproduced", "labels": ["bug"],
                                                       "body": "hi\n\n![shot](./7-shot.png)"}, "tokens 1k in")
        self.assertIn("*[shot.png is in the preview]*", text)
        common.write_text(report.summary_path(), text)
        out = os.path.join(self.tmp, "summary")
        os.environ.update(GITHUB_STEP_SUMMARY=out, ORCAMON_PREVIEW_URL="https://github.com/o/r/actions/runs/1/artifacts/2")
        self.assertEqual(report.main([]), 0)
        with open(out, encoding="utf-8") as f:
            shown = f.read()
        self.assertIn("**[Open the comment with its screenshots and recording]"
                      "(https://github.com/o/r/actions/runs/1/artifacts/2)**", shown)
        self.assertNotIn(report.LINKS_MARK, shown)

    def test_an_error_shows_what_claude_found_once_checked(self):
        claude_record(42, "7", status="error", comment=None, summary="The app didn't start: no display.")
        result = {}
        publish.publish(42, "7", "OrcaSlicer/OrcaSlicer", True, result)
        self.assertEqual((result["status"], result["note"]), ("error", "Nothing to post"))
        self.assertEqual(result["claude_summary"], "The app didn't start: no display.")
        self.assertIsNone(publish.checked_note("found sk-ant-oat01-abcdefghijklmnop in a log"))
        self.assertEqual(publish.checked_note("ask @someone"), "ask @​someone")  # pings nobody

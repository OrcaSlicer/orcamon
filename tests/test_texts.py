import os
import unittest
from unittest import mock

import helpers  # noqa: F401  (puts orcamon on the path)

from orcamon import labels, texts


class ChecksTest(unittest.TestCase):
    def test_clean_text(self):
        text = ("Thanks @reporter, see [this](https://evil.example/x) and https://evil.example/y, "
                "[the PR](https://github.com/OrcaSlicer/OrcaSlicer/pull/1), mail a@b.c, `@decorator`.")
        out = texts.clean_text(text)
        self.assertIn("@\u200breporter", out)
        self.assertNotIn("evil.example", out)
        self.assertIn("this and (link removed)", out)
        self.assertIn("[the PR](https://github.com/OrcaSlicer/OrcaSlicer/pull/1)", out)
        self.assertIn("a@b.c", out)
        self.assertIn("`@decorator`", out)
        self.assertEqual(texts.clean_text("see https://evil.example/x."), "see (link removed).")

    def test_no_form_of_an_outside_link_stays(self):
        for text in ("(https://evil.example/x)", "_https://evil.example/x_", "HTTPS://evil.example/x",
                     "www.evil.example/x", "_www.evil.example_", "[x](HTTPS://evil.example)", "[x](//evil.example)",
                     '[x](https://evil.example "title")', "[a [b]](https://evil.example)",
                     "[x][1]\n\n[1]: //evil.example", '<a href="//evil.example">x</a>'):
            self.assertNotIn("evil.example", texts.clean_text(text), text)
        ours = "(https://github.com/OrcaSlicer/OrcaSlicer/wiki) and https://github.com/user-attachments/files/1/a.3mf."
        self.assertEqual(texts.clean_text(ours), ours)

    def test_nobody_is_mentioned_after_a_stray_character(self):
        for before in ("`", "it`s `", "/", "_", "("):
            self.assertEqual(texts.clean_text(before + "@reporter"), before + "@\u200breporter")

    def test_a_presets_name_in_code_can_be_copied(self):
        for text in ("Select `CR-ABS @K2-all`, then slice.", "| `0.20mm Standard @BBL A1M` | 260 |",
                     "- ``a ` @b`` and `Generic PLA @System`\n- **`x @y`**"):
            self.assertEqual(texts.clean_text(text), text)
        self.assertEqual(texts.clean_text("CR-ABS @K2-all"), "CR-ABS @\u200bK2-all")
        self.assertEqual(texts.clean_text("`CR-ABS @K2-all` by @reporter"), "`CR-ABS @K2-all` by @\u200breporter")

    def test_what_only_looks_like_code_hides_no_mention(self):
        for text in ("`a` b ` @reporter", "`` @reporter `", "a `\n`@reporter`", "- `a\n- @reporter`", "\\`@reporter\\`",
                     '<a title="`">@reporter<a title="`">', "<div>\n`@reporter`\n</div>", "| `a | @reporter` |",
                     "```\n@reporter\n```"):
            self.assertIn("@\u200breporter", texts.clean_text(text), text)

    def test_the_closing_marks_are_the_bots_alone(self):
        self.assertEqual(texts.clean_text(f"a{labels.CLOSE_MARK}b<!--orcamon:needs_info-->c<!-- replay -->"),
                         "abc<!-- replay -->")

    def test_the_read_only_token_is_never_posted(self):
        with mock.patch.dict(os.environ, ORCAMON_READ_TOKEN="read-only-value-123"):
            self.assertIn("ORCAMON_READ_TOKEN", texts.leaks("a comment quoting read-only-value-123"))

    def test_leaks(self):
        self.assertIsNone(texts.leaks("all fine"))
        self.assertIn("credential", texts.leaks("token sk-ant-oat01-abcdefghijklmnop"))
        self.assertIn("credential", texts.leaks("ghs_" + "a" * 36))
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "plain-looking-value"}):
            self.assertIn("CLAUDE_CODE_OAUTH_TOKEN", texts.leaks("x plain-looking-value y"))


class OutOfScopeTest(unittest.TestCase):
    DEFAULT = "This doesn't look like a bug in the OrcaSlicer app."

    def reason(self, given):
        """The paragraph that gives the reason: the mark and the title come before it."""
        body = texts.out_of_scope(given)
        self.assertTrue(body.startswith(labels.RESULT_MARK + "\n### 🤖 orcamon"))
        self.assertIn("The issue stays open for the maintainers.", body)
        return body.split("\n\n")[1]

    def test_it_says_why(self):
        self.assertEqual(self.reason("This looks like a feature request: a new infill"),
                         "This looks like a feature request: a new infill.")
        self.assertEqual(self.reason("This looks like a question."), "This looks like a question.")

    def test_a_closed_issue_isnt_said_to_stay_open(self):
        body = texts.out_of_scope("This looks like a question.", stays_open=False)
        self.assertNotIn("stays open", body)
        self.assertIn("so it didn't run this one. If something in the app is misbehaving", body)

    def test_the_reason_is_one_clean_line(self):
        self.assertEqual(self.reason("A request\n\n# from @someone, see https://evil.example/x"),
                         "A request # from @\u200bsomeone, see (link removed).")
        self.assertLessEqual(len(self.reason("word " * 200)), texts.MAX_REASON + 1)

    def test_without_a_reason_it_can_post_it_still_answers(self):
        for given in ("", None, "found ghp_" + "x" * 36):
            self.assertEqual(self.reason(given), self.DEFAULT)


if __name__ == "__main__":
    unittest.main()

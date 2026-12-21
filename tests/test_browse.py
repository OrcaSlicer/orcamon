"""orcamon-browse: page text, bot checks, and how Chrome is started (with a stand-in for Chrome)."""

import contextlib
import io
import os
import unittest

from fakes import make_fake_chrome
from helpers import TempHome
from orcamon import browse

PAGE = """<html><head><title> Gnome oven </title><style>.x{color:red}</style>
<script>var secret = "not text";</script></head>
<body><nav><a href="/login">Log in</a></nav>
<h1>Gnome oven with cooktop</h1><p>Print with <b>supports</b> on the build plate.</p>
<img src="a.png" alt="the oven"><a href="https://files.example.com/oven.stl">Download STL</a>
<a href="javascript:void(0)">menu</a><a href="/login">Log in again</a><noscript>Enable JS</noscript>
</body></html>"""

CHALLENGE = """<html><head><title>Just a moment...</title></head><body>
<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script>Checking your browser</body></html>"""


class BrowseTest(TempHome):
    def setUp(self):
        super().setUp()
        fake = make_fake_chrome(os.path.join(self.tmp, "fake"))
        self.log = os.path.join(self.tmp, "chrome.log")
        self.run_dir = os.path.join(self.tmp, "run")
        os.makedirs(self.run_dir)
        self.page = os.path.join(self.tmp, "page.html")
        self._env = {k: os.environ.get(k) for k in ("ORCAMON_CHROME", "FAKE_LOG", "FAKE_PAGE", "DISPLAY",
                                                    "WAYLAND_DISPLAY", "ORCAMON_RUN_DIR")}
        os.environ.update(ORCAMON_CHROME=fake, FAKE_LOG=self.log, FAKE_PAGE=self.page, DISPLAY=":9",
                          ORCAMON_RUN_DIR=self.run_dir, CLAUDE_CODE_OAUTH_TOKEN="sk-ant-oat01-secret")

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()

    def browse(self, html, *args):
        self.write(self.page, html)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                code = browse.main(list(args))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def chrome_log(self):
        with open(self.log, encoding="utf-8") as f:
            return f.read()

    def test_page_text_and_links(self):
        code, out = self.browse(PAGE, "https://makerworld.example/models/1")
        self.assertEqual(code, 0)
        self.assertIn("Title: Gnome oven\n", out)
        self.assertIn("Gnome oven with cooktop\nPrint with supports on the build plate.", out)
        self.assertIn("[image: the oven]", out)
        for hidden in ("not text", "color:red", "Enable JS", "javascript:"):
            self.assertNotIn(hidden, out)
        self.assertIn("- Download STL: https://files.example.com/oven.stl", out)
        self.assertEqual(out.count("https://makerworld.example/login"), 1)  # each link once

    def test_how_chrome_starts(self):
        self.browse(PAGE, "https://example.com/a")
        log = self.chrome_log()
        self.assertIn("--headless=new", log)
        self.assertIn("--dump-dom https://example.com/a", log)
        self.assertIn("profile exists", log)  # a profile of its own, in the run's folder …
        self.assertIn("--user-data-dir=" + os.path.join(self.run_dir, "chrome-"), log)
        self.assertEqual(os.listdir(self.run_dir), [])  # … deleted afterwards
        self.assertIn("display= token=\n", log)  # no display, no Claude token
        self.assertNotIn("user-agent", log)

    def test_bot_check(self):
        code, out = self.browse(CHALLENGE, "https://makerworld.example/models/1")
        self.assertEqual(code, 3)
        self.assertIn("this page is a bot check", out)
        self.assertNotIn("Checking your browser", out.split("\n\n", 1)[1].split("orcamon:")[0])

    def test_a_long_page_that_embeds_a_captcha_is_not_a_bot_check(self):
        page = "<html><title>Forum</title><body>" + "<p>a reply</p>" * 400 + '<div class="g-recaptcha"></div></body>'
        code, _ = self.browse(page, "https://forum.example/t/1")
        self.assertEqual(code, 0)

    def test_html_and_screenshot(self):
        html, shot = os.path.join(self.tmp, "out", "page.html"), os.path.join(self.tmp, "out", "page.png")
        code, _ = self.browse(PAGE, "https://example.com/", "--html", html, "--screenshot", shot)
        self.assertEqual(code, 0)
        with open(html) as f:
            self.assertEqual(f.read(), PAGE)
        with open(shot) as f:
            self.assertEqual(f.read(), "png")
        self.assertIn("--window-size=1280,2000", self.chrome_log())

    def test_long_text_is_cut(self):
        code, out = self.browse("<p>" + "word " * 10000 + "</p>", "https://example.com/")
        self.assertEqual(code, 0)
        self.assertIn("more characters (--html FILE keeps the whole page)", out)

    def test_only_web_pages(self):
        for url in ("file:///etc/passwd", "chrome://settings", "https://", "ftp://example.com/x"):
            code, out = self.browse(PAGE, url)
            self.assertEqual(code, 1, url)
            self.assertIn("http and https pages only", out)
        self.assertFalse(os.path.exists(self.log))

    def test_empty_page_is_an_error(self):
        code, out = self.browse("", "https://example.com/")
        self.assertEqual(code, 1)
        self.assertIn("Chrome couldn't open the page", out)


if __name__ == "__main__":
    unittest.main()

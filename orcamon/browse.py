"""orcamon-browse: open a web page in headless Chrome and print its text, after the page's scripts ran.

    orcamon-browse URL                      the page's title, text and links
    orcamon-browse URL --html FILE          also keep the rendered HTML
    orcamon-browse URL --screenshot FILE    also take a screenshot (PNG, 1280 px wide)

For pages that curl and WebFetch can't read because they build themselves with JavaScript. Each call
starts Chrome with a new, empty profile (no logins, no cookies) and deletes it afterwards. Chrome keeps
its own user agent, which says it is headless: the bot doesn't pass itself off as a person. A page that
is a bot check (Cloudflare and the like) ends the call with exit code 3: the site doesn't want automated
visitors, so the bot leaves it.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import common, procs

BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
MAX_TEXT = 30000
MAX_LINKS = 150
BOT_CHECK = re.compile(r"just a moment\.\.\.|attention required|verify (?:you are|that you're) (?:a )?human"
                       r"|checking (?:if the site connection is secure|your browser)|are you a robot"
                       r"|enable javascript and cookies to continue|/cdn-cgi/challenge-platform/|captcha-delivery"
                       r"|cf-turnstile|g-recaptcha|h-captcha", re.I)
SKIP = {"script", "style", "noscript", "template", "svg", "canvas", "iframe"}
BLOCK = {"address", "article", "aside", "blockquote", "br", "dd", "div", "dl", "dt", "fieldset", "figcaption",
         "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav",
         "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul"}


class PageText(HTMLParser):
    """The text a reader would see, the title, and the page's links (absolute)."""

    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.skip, self.in_title = base, 0, False
        self.title, self.parts, self.links, self._href, self._label = "", [], [], None, []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in BLOCK:
            self.parts.append("\n")
        if tag == "a":
            href = dict(attrs).get("href") or ""
            self._href, self._label = urljoin(self.base, href.strip()), []
        elif tag == "img" and not self.skip:
            alt = (dict(attrs).get("alt") or "").strip()
            if alt:
                self.parts.append(f" [image: {alt}] ")

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self.in_title = False
        elif tag in BLOCK:
            self.parts.append("\n")
        if tag == "a" and self._href is not None:
            if urlsplit(self._href).scheme in ("http", "https"):
                self.links.append((" ".join("".join(self._label).split()), self._href))
            self._href = None

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)
            if self._href is not None:
                self._label.append(data)

    def text(self):
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        return "\n".join(line for line in lines if line)

    def unique_links(self):
        seen, out = set(), []
        for label, href in self.links:
            if href not in seen:
                seen.add(href)
                out.append((label, href))
        return out


# Where Chrome lives when it isn't on PATH.
INSTALLED = {
    "darwin": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               "/Applications/Chromium.app/Contents/MacOS/Chromium"],
    "win32": [os.path.join(os.environ.get(v) or "", "Google", "Chrome", "Application", "chrome.exe")
              for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(v)],
}


def find_chrome():
    if os.environ.get("ORCAMON_CHROME"):
        return os.environ["ORCAMON_CHROME"]
    for name in BROWSERS:
        path = shutil.which(name)
        if path:
            return path
    for path in INSTALLED.get(sys.platform, []):
        if os.path.isfile(path):
            return path
    common.die("no Chrome or Chromium on this machine")


def chrome(args, profile, timeout):
    """One headless Chrome call with its own profile; returns (exit code, stdout, stderr)."""
    cmd = [find_chrome(), "--headless=new", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
           "--disable-sync", "--mute-audio", "--hide-scrollbars", f"--user-data-dir={profile}",
           "--virtual-time-budget=10000", *args]
    # No display (it's headless) and none of Claude's credentials.
    env = common.without(os.environ, ("DISPLAY", "WAYLAND_DISPLAY") + common.CLAUDE_SECRETS + common.GITHUB_SECRETS)
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, **procs.group_kwargs())
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        procs.kill_tree(proc, grace=2)
        proc.communicate()
        common.die(f"the page didn't finish loading in {timeout} s")
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="orcamon-browse", description=__doc__.split("\n\n")[0])
    ap.add_argument("url")
    ap.add_argument("--html", metavar="FILE", help="keep the rendered HTML here")
    ap.add_argument("--screenshot", metavar="FILE", help="save a screenshot (PNG) here")
    a = ap.parse_args(argv)
    parts = urlsplit(a.url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        common.die("orcamon-browse opens http and https pages only")
    timeout = common.env_int("ORCAMON_BROWSE_TIMEOUT_S", 60)

    profile = tempfile.mkdtemp(prefix="chrome-", dir=os.environ.get("ORCAMON_RUN_DIR") or None)
    try:
        code, html, err = chrome(["--dump-dom", a.url], profile, timeout)
        if not html.strip():
            last = next((ln for ln in reversed(err.splitlines()) if ln.strip()), "no output")
            common.die(f"Chrome couldn't open the page (exit {code}): {last[:300]}")
        if a.html:
            common.write_text(a.html, html)
        if a.screenshot:
            shot = os.path.abspath(a.screenshot)
            os.makedirs(os.path.dirname(shot), exist_ok=True)
            chrome([f"--screenshot={shot}", "--window-size=1280,2000", a.url], profile, timeout)
            if not os.path.isfile(shot):
                common.log("no screenshot: Chrome didn't write one")
    finally:
        shutil.rmtree(profile, ignore_errors=True)

    page = PageText(a.url)
    page.feed(html)
    page.close()
    title, text = " ".join(page.title.split()), page.text()
    # A challenge page is short; a real page that merely embeds a captcha (a login form) is not.
    if BOT_CHECK.search(title) or (BOT_CHECK.search(html[:200000]) and len(text) < 3000):
        print(f"Title: {title}\nURL: {a.url}\n")
        common.log("this page is a bot check: the site doesn't want automated visitors. "
                   "Don't try to get past it; say you tried and the site blocked the bot.")
        return 3
    print(f"Title: {title}\nURL: {a.url}\n")
    if len(text) > MAX_TEXT:
        rest = len(text) - MAX_TEXT
        text = text[:MAX_TEXT] + f"\n… {rest} more characters (--html FILE keeps the whole page)"
    print(text)
    links = page.unique_links()
    if links:
        print("\nLinks:")
        for label, href in links[:MAX_LINKS]:
            print(f"- {label + ': ' if label else ''}{href}")
        if len(links) > MAX_LINKS:
            print(f"… {len(links) - MAX_LINKS} more (--html FILE keeps them)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

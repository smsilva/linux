"""Tests of open-signed: the signature, the untouched original, and a copy whose relative links still work.

Run: python3 -m unittest discover -s scripts/tests -p test_open_signed.py
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "bin" / "open-signed"
CHROME = shutil.which("google-chrome") or shutil.which("chromium")


class OpenSigned(unittest.TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.root = pathlib.Path(directory.name)
    self.site = self.root / "site"
    self.site.mkdir()
    self.cache = self.root / "cache"

  def page(self, content, name="page.html"):
    path = self.site / name
    path.write_text(content)
    return path

  def run_script(self, *args, **extra):
    environment = {key: value for key, value in os.environ.items() if not key.startswith(("AGENT_NAME", "CLAUDE_CODE_SESSION_ID"))}
    environment.update({"XDG_CACHE_HOME": str(self.cache), "AGENT_NAME_STATE_DIR": str(self.root / "names"), "AGENT_NAME": "kilo"})
    environment.update(extra)
    return subprocess.run([str(SCRIPT), *map(str, args)], env=environment, cwd=self.site, capture_output=True, text=True)

  def signed(self, *args, **extra):
    result = self.run_script("--no-open", *args, **extra)
    self.assertEqual(result.returncode, 0, result.stderr)
    return pathlib.Path(result.stdout.strip())

  def test_signs_the_title_and_the_body_and_leaves_the_original(self):
    content = "<!doctype html><html><head><title>Old</title></head><body class=a><p>x</p></body></html>"
    page = self.page(content)
    copy = self.signed(page, "login draft")
    text = copy.read_text()
    self.assertIn("<title>kilo &#183; login draft</title>", text)
    self.assertRegex(text, r'<body class=a><div id="opened-by"[^>]*>kilo &#183; login draft &#183; \d\d:\d\d</div><p>')
    self.assertEqual(page.read_text(), content)
    self.assertEqual(list(self.site.iterdir()), [page])
    self.assertTrue(copy.is_relative_to(self.cache / "open-signed" / "kilo"))

  def test_about_defaults_to_the_title_then_to_the_file_name(self):
    titled = self.signed(self.page("<title>\n  Ships &amp; ports\n</title><body></body>"))
    self.assertIn("<title>kilo &#183; Ships &amp; ports</title>", titled.read_text())
    untitled = self.signed(self.page("<body></body>", "report.html"))
    self.assertIn("<title>kilo &#183; report.html</title>", untitled.read_text())

  def test_escapes_both_texts(self):
    text = self.signed(self.page("<body></body>"), "<script>é", AGENT_NAME='a"<b').read_text()
    self.assertIn("<title>a&quot;&lt;b &#183; &lt;script&gt;&#233;</title>", text)
    self.assertNotIn("<script>", text)

  def test_replaces_only_the_pages_own_first_title(self):
    embedded = "<template><title>t</title><body></template><script>'<title>s</title><body>'</script><svg><title>v</title></svg><svg/>"
    text = self.signed(self.page(f"<head>{embedded}<title>Real</title></head><body><title>later</title></body>")).read_text()
    self.assertIn(embedded, text)
    self.assertIn("<title>kilo &#183; Real</title></head><body><div", text)
    self.assertIn("<title>later</title>", text)

  def test_a_page_without_title_or_body(self):
    text = self.signed(self.page("<!DOCTYPE html>\n<p>x</p>"), "bare").read_text()
    self.assertTrue(text.startswith("<!DOCTYPE html><title>kilo &#183; bare</title>\n<p>x</p><div id="), text)
    empty = self.signed(self.page("", "empty.html")).read_text()
    self.assertTrue(empty.startswith("<title>kilo &#183; empty.html</title><div id="), empty)

  def test_bytes_that_are_not_utf8_survive(self):
    page = self.site / "latin.html"
    page.write_bytes(b"<body>caf\xe9</body>")
    self.assertIn(b"caf\xe9</body>", self.signed(page).read_bytes())

  def test_relative_links_resolve_from_the_copy(self):
    for name in ("site/style.css", "site/img/a.png", "shared/app.js"):
      path = self.root / name
      path.parent.mkdir(parents=True, exist_ok=True)
      path.write_text(name)
    copy = self.signed(self.page('<link href="style.css"><img src="img/a.png"><script src="../shared/app.js"></script>'))
    for link in ("style.css", "img/a.png", "../shared/app.js"):
      # normpath, because a browser resolves ".." in the URL's text, not through the symlinks.
      target = pathlib.Path(os.path.normpath(copy.parent / link))
      self.assertTrue(target.is_relative_to(self.cache), target)
      self.assertEqual(target.read_text(), (self.site / link).resolve().read_text())

  def test_reopening_replaces_the_copy_and_keeps_the_originals(self):
    asset = self.site / "img" / "a.png"
    asset.parent.mkdir()
    asset.write_text("a")
    page = self.page("<body>one</body>")
    first = self.signed(page)
    page.write_text("<body>two</body>")
    second = self.signed("page.html")
    self.assertEqual(first, second)
    self.assertIn("two", second.read_text())
    self.assertEqual(asset.read_text(), "a")
    self.assertNotEqual(first, self.signed(page, AGENT_NAME="lima"))

  def test_the_name_agent_name_holds_for_the_session_signs(self):
    state = self.root / "names"
    state.mkdir()
    (state / "carol").write_text("session_id=s1\npid=1\n")
    page = self.page("<body></body>")
    self.assertIn("carol &#183;", self.signed(page, CLAUDE_CODE_SESSION_ID="s1").read_text())
    self.assertEqual([entry.name for entry in state.glob("[!.]*")], ["carol"])

  def test_without_a_name_it_says_unknown_agent(self):
    copy = self.signed(self.page("<body></body>"), AGENT_NAME="", CLAUDE_CODE_SESSION_ID="nobody")
    self.assertIn("unknown agent &#183;", copy.read_text())

  def test_opens_the_copy_unless_told_not_to(self):
    # A stand-in for xdg-open: no real browser is reached.
    fake = self.root / "fake"
    fake.mkdir()
    (fake / "xdg-open").write_text(f'#!/bin/sh\necho "$1" >> {self.root}/opened\n')
    (fake / "xdg-open").chmod(0o755)
    path = f"{fake}{os.pathsep}{os.environ['PATH']}"
    page = self.page("<body></body>")
    self.signed(page, PATH=path)
    self.assertFalse((self.root / "opened").exists())
    result = self.run_script(page, PATH=path)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual((self.root / "opened").read_text(), result.stdout)

  def test_refuses_a_missing_page_and_its_own_copy(self):
    self.assertNotEqual(self.run_script("--no-open", "none.html").returncode, 0)
    copy = self.signed(self.page("<body></body>"))
    self.assertNotEqual(self.run_script("--no-open", copy).returncode, 0)
    self.assertTrue(copy.exists())

  @unittest.skipUnless(CHROME, "needs Chrome or Chromium")
  def test_a_headless_browser_loads_the_links_and_keeps_anchors_on_the_page(self):
    (self.root / "shared").mkdir()
    (self.root / "shared" / "up.js").write_text("window.up = 'up';")
    (self.site / "near.js").write_text("window.near = 'near';")
    page = self.page(
      '<title>t</title><body><a href="#end">end</a><p id="end"></p><p id="out"></p>'
      '<script src="near.js"></script><script src="../shared/up.js"></script><script>'
      "const start = location.pathname; document.querySelector('a').click(); const clicked = location.hash;"
      "history.replaceState(null, '', '#two');"
      "out.textContent = [window.near, window.up, location.pathname === start, clicked, location.hash].join('|');"
      "</script></body>"
    )
    copy = self.signed(page)
    dom = subprocess.run(
      [CHROME, "--headless", "--disable-gpu", f"--user-data-dir={self.root / 'profile'}", "--dump-dom", copy.as_uri()],
      capture_output=True, text=True, timeout=90,
    ).stdout
    self.assertIn('<p id="out">near|up|true|#end|#two</p>', dom)


if __name__ == "__main__":
  unittest.main()

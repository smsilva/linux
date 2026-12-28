"""Tests of claude-usage-state: the line one coordinator gives the other, what it refuses to hand over, and the alarm clock.

Run: python3 -m unittest discover -s scripts/tests
"""
import json
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"


class State(unittest.TestCase):
  """The other scripts are stand-ins beside it, and origin is a folder, so no test reads this machine nor a network."""

  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.root = pathlib.Path(root.name)
    self.bin = self.root / "bin"
    self.bin.mkdir()
    self.script = self.stand_in("claude-usage-state", (BIN / "claude-usage-state").read_text())
    self.saved = self.root / "state" / "claude-status-line"
    self.saved.mkdir(parents=True)
    self.posted = self.root / "posted"
    self.environment = {
      **{name: value for name, value in os.environ.items() if not name.startswith("GIT_")}, "TZ": "America/Sao_Paulo", "XDG_STATE_HOME": str(self.root / "state"), "AGENT_NAME": "ana",
      "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
    }
    self.week(2)
    self.window(3)
    self.line(0)
    self.stand_in("nereus", f'#!/bin/bash\nprintf "%s\\n" "$@" > "{self.posted}"\necho "note posted"\n')

  def stand_in(self, name, text):
    path = self.bin / name
    path.write_text(text)
    path.chmod(0o755)
    return path

  def reading(self, name, used, resets_in, **more):
    now = int(time.time())
    (self.saved / name).write_text(json.dumps({"used_percentage": used, "resets_at": now + resets_in, "saved_at": now, **more}))

  def week(self, implementers, resets_in=86400):
    self.reading("weekly.json", 6, resets_in)
    self.stand_in("claude-usage-weekly", f'#!/bin/bash\necho "weekly: 6% used, goal 13%, reserve 0, 7 left: {implementers} implementers"\nexit {0 if implementers else 1}\n')

  def window(self, used, forecast=None, resets_in=3600):
    self.reading("five-hour.json", used, resets_in, projection_percentage=forecast)

  def line(self, waiting):
    self.stand_in("heavy-run", f"#!/bin/bash\necho '{json.dumps({'slots': 4, 'held': 1, 'waiting': [{}] * waiting})}'\n")

  def run_it(self, *args, cwd=None):
    return subprocess.run([self.script, *args], capture_output=True, text=True, env=self.environment, timeout=20, cwd=cwd or self.root)

  def repository(self):
    origin, clone = self.root / "origin.git", self.root / "clone"

    def git(*args, cwd=clone):
      subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd, check=True, capture_output=True, env=self.environment)

    git("init", "--bare", str(origin), cwd=self.root)
    git("clone", str(origin), str(clone), cwd=self.root)
    git("switch", "--create", "feat/one")
    git("commit", "--allow-empty", "--message", "one")
    git("push", "origin", "feat/one")
    return clone, git

  def test_the_line_says_each_limit_and_the_room(self):
    done = self.run_it()
    self.assertEqual(done.returncode, 0, done.stderr)
    self.assertRegex(done.stdout, r"^state ana \d\d:\d\d \| room for 2 \| week 6% of 13% today, resets \w+ \d\d/\d\d \d\d:\d\d \| 5h 3%, resets \d\d:\d\d \| slots 3 of 4 free, 0 waiting \| working \| next by \d\d:\d\d\n$")
    self.assertFalse(self.posted.exists())

  def test_the_strictest_limit_wins(self):
    for name, change in {"week": lambda: self.week(0), "window": lambda: self.window(40, 86), "used up": lambda: self.window(100), "line": lambda: self.line(5)}.items():
      with self.subTest(name):
        self.week(2)
        self.window(40, 85)
        self.line(4)
        self.assertIn("| room for 2 |", self.run_it().stdout)
        change()
        self.assertIn("| room for 0 |", self.run_it().stdout)

  def test_a_limit_not_read_is_said_and_never_guessed(self):
    (self.saved / "weekly.json").unlink()
    self.assertIn("| room for ? | week unread |", self.run_it().stdout)

  def test_an_old_reading_says_when_it_was_read(self):
    self.reading("five-hour.json", 3, 3600, saved_at=int(time.time()) - 3600)
    self.assertRegex(self.run_it().stdout, r"5h 3%, resets \d\d:\d\d \(read at \w+ \d\d:\d\d\)")

  def test_a_pushed_branch_is_handed_over_with_its_commit_and_the_message_is_posted(self):
    clone, _ = self.repository()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=clone, capture_output=True, text=True).stdout[:9]
    done = self.run_it("--saving-until", "16:20", "--give", "feat/one=test_y is red", "--fable-out", "--post", cwd=clone)
    self.assertEqual(done.returncode, 0, done.stderr)
    first, second = done.stdout.splitlines()[:2]
    self.assertIn("| room for 0 |", first)
    self.assertTrue(first.endswith("| fable out | saving until 16:20 | next by 16:20"), first)
    self.assertEqual(second, f"give feat/one@{commit}: test_y is red")
    self.assertIn(second, self.posted.read_text())

  def test_a_branch_github_does_not_have_as_it_is_here_is_refused_and_nothing_is_posted(self):
    clone, git = self.repository()
    git("commit", "--allow-empty", "--message", "two")
    git("branch", "feat/two")
    for name, why in {"feat/one": "is at", "feat/two": "is not on origin", "feat/none": "is not on origin"}.items():
      with self.subTest(name):
        done = self.run_it("--saving-until", "16:20", "--keep", name, "--post", cwd=clone)
        self.assertEqual(done.returncode, 3)
        self.assertIn(f"{name} {why}", done.stderr)
        self.assertFalse(self.posted.exists())

  def test_a_branch_needs_the_time_the_saving_ends(self):
    self.assertEqual(self.run_it("--give", "feat/one").returncode, 2)

  def test_a_room_that_refuses_is_an_error(self):
    self.stand_in("nereus", "#!/bin/bash\necho 'not connected' >&2\nexit 1\n")
    done = self.run_it("--post")
    self.assertEqual(done.returncode, 4)
    self.assertIn("not connected", done.stderr)

  def test_the_wait_ends_when_the_window_resets(self):
    self.window(100, resets_in=3)
    started = time.time()
    done = self.run_it("--wait", "--every", "1")
    self.assertEqual(done.returncode, 0, done.stderr)
    self.assertGreaterEqual(time.time() - started, 1)
    self.assertIn("There is room again", done.stdout)

  def test_the_wait_goes_on_while_the_week_has_no_room(self):
    self.week(0)
    with self.assertRaises(subprocess.TimeoutExpired):
      subprocess.run([self.script, "--wait", "--every", "1"], capture_output=True, env=self.environment, timeout=3)

  def test_the_wait_ends_with_an_error_when_nothing_can_be_read(self):
    (self.saved / "five-hour.json").unlink()
    self.assertEqual(self.run_it("--wait", "--every", "1").returncode, 1)


if __name__ == "__main__":
  unittest.main()

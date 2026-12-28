"""Tests of claude-usage-weekly: the points left under today's goal, and how many implementers fit in them.

Run: python3 -m unittest discover -s scripts/tests
"""
import fcntl
import json
import os
import pathlib
import stat
import subprocess
import tempfile
import time
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"


class Weekly(unittest.TestCase):
  """The goal comes from a stand-in of claude-usage-plan, so no test depends on the day or the hour it runs at."""

  def setUp(self):
    root = tempfile.TemporaryDirectory()
    self.addCleanup(root.cleanup)
    self.root = pathlib.Path(root.name)
    self.bin = self.root / "bin"
    self.bin.mkdir()
    self.script = self.bin / "claude-usage-weekly"
    self.script.write_text((BIN / "claude-usage-weekly").read_text())
    self.script.chmod(0o755)
    self.state = self.root / "state" / "claude-status-line"
    self.state.mkdir(parents=True)
    self.config = self.root / "config"
    self.environment = {**os.environ, "TZ": "America/Sao_Paulo", "XDG_STATE_HOME": str(self.root / "state"), "XDG_CONFIG_HOME": str(self.config)}

  def goal(self, answer):
    plan = self.bin / "claude-usage-plan"
    plan.write_text(f'#!/bin/bash\n[[ "${{1}}" == --today-goal ]] || exit 9\n{answer}\n')
    plan.chmod(plan.stat().st_mode | stat.S_IXUSR)

  def reading(self, used, age=0, resets_in=86400):
    now = int(time.time())
    (self.state / "weekly.json").write_text(json.dumps({"used_percentage": used, "resets_at": now + resets_in, "saved_at": now - age}))

  def reserve(self, text):
    folder = self.config / "claude-usage"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "weekly-reserve").write_text(text)

  def run_it(self, *args):
    return subprocess.run([self.script, *args], capture_output=True, text=True, env=self.environment, timeout=20)

  def assert_fits(self, used, goal, implementers, code):
    self.reading(used)
    self.goal(f"echo {goal}")
    done = self.run_it()
    self.assertIn(f"{goal - used} left: {implementers} implementer", done.stdout)
    self.assertEqual(done.returncode, code, done.stdout + done.stderr)

  def test_the_points_left_say_how_many_implementers_fit(self):
    for left, implementers, code in [(12, 2, 0), (6, 2, 0), (5, 1, 0), (3, 1, 0), (2, 0, 1), (0, 0, 1), (-4, 0, 1)]:
      with self.subTest(left=left):
        self.assert_fits(50, 50 + left, implementers, code)

  def test_from_ninety_percent_on_none_fits(self):
    self.assert_fits(89, 100, 2, 0)
    self.assert_fits(90, 100, 0, 1)

  def test_the_used_share_is_rounded_up(self):
    self.reading(54.2)
    self.goal("echo 60")
    self.assertIn("55% used, goal 60%, reserve 0, 5 left: 1 implementer\n", self.run_it().stdout)

  def test_the_reserve_is_read_at_each_run(self):
    self.reading(50)
    self.goal("echo 58")
    self.assertIn("reserve 0, 8 left: 2 implementers", self.run_it().stdout)
    self.reserve("3\n")
    self.assertIn("reserve 3, 5 left: 1 implementer", self.run_it().stdout)
    self.reserve("08")
    done = self.run_it()
    self.assertIn("reserve 8, 0 left: 0 implementers", done.stdout)
    self.assertEqual(done.returncode, 1)

  def test_a_reserve_that_is_no_number_is_refused_with_its_file(self):
    self.reading(50)
    self.goal("echo 58")
    for text in ["three", "-3", ""]:
      with self.subTest(text=text):
        self.reserve(text)
        done = self.run_it()
        self.assertEqual(done.returncode, 3)
        self.assertIn("weekly-reserve must be a number", done.stderr)

  def test_no_fresh_reading_is_no_answer(self):
    self.goal("echo 58")
    self.assertEqual(self.run_it().returncode, 2)
    self.reading(50, age=3600)
    self.assertEqual(self.run_it().returncode, 2)
    self.reading(50, resets_in=-60)
    done = self.run_it()
    self.assertEqual(done.returncode, 2)
    self.assertIn("the window reset", done.stdout)
    self.reading(50)
    self.goal("exit 1")
    done = self.run_it()
    self.assertEqual(done.returncode, 2)
    self.assertIn("no goal", done.stdout)

  def test_a_note_keeps_the_line_in_the_log(self):
    self.reading(50)
    self.goal("echo 58")
    self.run_it("--log", "before: two implementers")
    self.run_it("--log", "after")
    lines = (self.state / "weekly-rounds.log").read_text().splitlines()
    self.assertEqual(len(lines), 2)
    self.assertTrue(lines[0].endswith("weekly: 50% used, goal 58%, reserve 0, 8 left: 2 implementers | before: two implementers"), lines[0])

  def test_a_wait_ends_when_the_goal_goes_up_though_the_reading_is_old(self):
    self.reading(57, age=7200)
    self.goal(f'if [[ -f "{self.root}/looked" ]]; then echo 71; else touch "{self.root}/looked"; echo 59; fi')
    done = self.run_it("--wait", "--every", "1")
    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
    lines = done.stdout.splitlines()
    self.assertEqual(len(lines), 2)
    self.assertIn("2 left: 0 implementers (read at", lines[0])
    self.assertIn("14 left: 2 implementers", lines[1])

  def test_a_wait_ends_once_the_window_reset(self):
    self.reading(98, resets_in=-60)
    self.goal("exit 1")
    self.assertEqual(self.run_it("--wait", "--every", "1").returncode, 0)

  def test_a_wait_gives_up_after_three_looks_with_no_goal(self):
    self.reading(50)
    self.goal("exit 1")
    done = self.run_it("--wait", "--every", "1")
    self.assertEqual(done.returncode, 2)
    self.assertEqual(len(done.stdout.splitlines()), 3)

  def test_a_second_wait_is_refused(self):
    self.reading(50)
    self.goal("echo 50")
    with open(self.state / "weekly-wait.lock", "w") as lock:
      fcntl.flock(lock, fcntl.LOCK_EX)
      done = self.run_it("--wait", "--every", "1")
    self.assertEqual(done.returncode, 3)
    self.assertIn("runs on this machine already", done.stderr)

  def test_the_real_plan_gives_the_goal(self):
    self.reading(10, resets_in=6 * 86400)
    done = subprocess.run([BIN / "claude-usage-weekly"], capture_output=True, text=True, env=self.environment, timeout=20)
    self.assertRegex(done.stdout, r"^weekly: 10% used, goal \d+%, reserve 0, ")


if __name__ == "__main__":
  unittest.main()

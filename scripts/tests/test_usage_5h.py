"""Tests of claude-usage-5h, fed by the five-hour.json that claude-status-line writes on each render.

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


class FiveHour(unittest.TestCase):
  def setUp(self):
    state = tempfile.TemporaryDirectory()
    self.addCleanup(state.cleanup)
    self.cache = pathlib.Path(state.name) / "claude-status-line" / "five-hour.json"
    self.environment = {**os.environ, "TZ": "America/Sao_Paulo", "XDG_STATE_HOME": state.name, "HOME": state.name}

  def render(self, used, elapsed_seconds):
    resets_at = int(time.time()) + 5 * 3600 - elapsed_seconds
    payload = {"model": {"display_name": "x"}, "rate_limits": {"five_hour": {"used_percentage": used, "resets_at": resets_at}}}
    subprocess.run([BIN / "claude-status-line"], input=json.dumps(payload), text=True, capture_output=True, env=self.environment, check=True)

  def usage(self, *args):
    return subprocess.run([BIN / "claude-usage-5h", *args], capture_output=True, text=True, env=self.environment)

  def test_a_render_writes_the_reading_and_a_forecast_at_most_100_exits_0(self):
    self.render(20, 2 * 3600)
    reading = json.loads(self.cache.read_text())
    self.assertEqual(reading["projection_percentage"], 50)
    self.assertEqual(reading["verdict"], "ok")
    result = self.usage()
    self.assertEqual(result.returncode, 0)
    self.assertRegex(result.stdout, r"^5h: 20% used, forecast 50% at \d\d:\d\d \(ok\)\n$")

  def test_a_forecast_above_100_exits_1(self):
    self.render(60, 2 * 3600)
    self.assertEqual(json.loads(self.cache.read_text())["verdict"], "slow")
    self.assertEqual(self.usage().returncode, 1)

  def test_json_prints_the_file(self):
    self.render(20, 2 * 3600)
    self.assertEqual(json.loads(self.usage("--json").stdout), json.loads(self.cache.read_text()))

  def test_no_file_exits_2(self):
    self.assertEqual(self.usage().returncode, 2)

  def test_a_reading_older_than_10_minutes_exits_2(self):
    self.render(60, 2 * 3600)
    reading = json.loads(self.cache.read_text())
    reading["saved_at"] -= 601
    self.cache.write_text(json.dumps(reading))
    self.assertEqual(self.usage().returncode, 2)

  def test_a_reset_already_passed_exits_2(self):
    self.render(60, 2 * 3600)
    reading = json.loads(self.cache.read_text())
    reading["resets_at"] = int(time.time()) - 1
    self.cache.write_text(json.dumps(reading))
    self.assertEqual(self.usage().returncode, 2)

  def test_the_first_30_minutes_have_no_forecast_and_exit_0(self):
    self.render(5, 600)
    self.assertIsNone(json.loads(self.cache.read_text())["projection_percentage"])
    self.assertEqual(self.usage().returncode, 0)


if __name__ == "__main__":
  unittest.main()

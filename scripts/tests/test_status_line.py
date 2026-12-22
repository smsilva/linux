"""Tests of claude-status-line's usage segments: each window's verdict and projection at its reset.

Run: python3 -m unittest discover -s scripts/tests
"""
import json
import os
import pathlib
import re
import signal
import subprocess
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "bin" / "claude-status-line"
HOUR = 3600
DAY = 24 * HOUR
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def status_line(five_hour_used, five_hour_left, seven_day_used, seven_day_left, pace=None, cache_shift=0):
  """The line for a reading; with pace, a fake nereus CLI on the PATH and its cache holding that word for the week
  (resetsAt shifted by cache_shift seconds, as a cache of another window)."""
  now = int(time.time())
  reading = {
    "workspace": {"current_dir": "/tmp"},
    "model": {"display_name": "Opus 5.5"},
    "context_window": {"total_input_tokens": 1000},
    "rate_limits": {
      "five_hour": {"used_percentage": five_hour_used, "resets_at": now + five_hour_left},
      "seven_day": {"used_percentage": seven_day_used, "resets_at": now + seven_day_left},
    },
  }
  with tempfile.TemporaryDirectory() as home:
    # Without the nereus CLI on the PATH: no cache read, no report started; the state and config stay in the temp home
    path = "/usr/bin:/bin"
    if pace is not None:
      bin_dir = pathlib.Path(home) / "bin"
      bin_dir.mkdir()
      (bin_dir / "nereus").write_text("#!/bin/sh\nexit 0\n")
      (bin_dir / "nereus").chmod(0o755)
      path = f"{bin_dir}:{path}"
      cache = pathlib.Path(home) / "nereus" / "usage" / "weekly.json"
      cache.parent.mkdir(parents=True)
      figures = {} if pace == "" else {"pace": pace}
      cache.write_text(json.dumps({"resetsAt": now + seven_day_left + cache_shift, "figures": figures}))
    result = subprocess.run(
      [SCRIPT],
      input=json.dumps(reading),
      capture_output=True,
      text=True,
      env={"PATH": path, "HOME": home, "XDG_STATE_HOME": home, "XDG_CONFIG_HOME": home},
    )
  return result.returncode, result.stdout


class StatusLineVerdicts(unittest.TestCase):
  def line(self, *reading, **cache):
    returncode, line = status_line(*reading, **cache)
    self.assertEqual(returncode, 0)
    return ANSI.sub("", line)

  # The week's word from Nereus (spec 0015 of getnereus/nereus, #2326): the cache wins, the local rule is the fallback
  WEEK_OK = (27, 2 * HOUR + 15 * 60, 59, 2 * DAY + 12 * HOUR)  # the local rule says ok (about 92%)

  def test_the_week_takes_the_word_of_the_nereus_cache(self):
    self.assertRegex(self.line(*self.WEEK_OK, pace="slow"), r"↻ \w{3} \d\d:\d\d ▼ 9[12]%")
    self.assertRegex(self.line(*self.WEEK_OK, pace="push"), r"↻ \w{3} \d\d:\d\d ▲ 9[12]%")

  def test_final_is_neutral_gray(self):
    returncode, line = status_line(*self.WEEK_OK, pace="final")
    self.assertRegex(line, r"\x1b\[38;5;247m• 9[12]%")

  def test_a_cache_of_another_window_falls_back_to_the_local_rule(self):
    self.assertRegex(self.line(*self.WEEK_OK, pace="slow", cache_shift=DAY), r"↻ \w{3} \d\d:\d\d • 9[12]%")

  def test_no_word_in_the_cache_falls_back_to_the_local_rule(self):
    self.assertRegex(self.line(*self.WEEK_OK, pace=""), r"↻ \w{3} \d\d:\d\d • 9[12]%")

  def test_both_windows_on_pace_are_ok(self):
    # 5h: 27% after 2h45m of 5h ends at 49%; week: 59% after 4d12h of 7d ends near 92%
    line = self.line(27, 2 * HOUR + 15 * 60, 59, 2 * DAY + 12 * HOUR)
    self.assertIn("27% ↻", line)
    self.assertRegex(line, r"↻ \d\d:\d\d • 49%")
    self.assertRegex(line, r"↻ \w{3} \d\d:\d\d • 9[12]%")

  def test_a_week_left_over_says_push(self):
    self.assertRegex(self.line(27, 2 * HOUR + 15 * 60, 30, 2 * DAY + 12 * HOUR), r"▲ 4[67]%")

  def test_a_week_past_99_says_slow(self):
    self.assertRegex(self.line(27, 2 * HOUR + 15 * 60, 65, 2 * DAY + 12 * HOUR), r"▼ \+[12]% ◷")

  def test_a_week_past_100_says_when_it_reaches_100(self):
    # 78% after 4d12h reaches 100% after 138h27m41s; the render may start a second or more after this clock
    now = time.time()
    line = self.line(27, 2 * HOUR + 15 * 60, 78, 2 * DAY + 12 * HOUR)
    runs_out = now - 108 * HOUR + 108 * HOUR * 100 / 78
    expected = {time.strftime("%a %H:%M", time.localtime(runs_out + drift)) for drift in range(0, 61, 10)}
    self.assertRegex(line, rf"▼ \+2[12]% ◷ ({'|'.join(expected)})")

  def test_the_time_of_100_has_the_gray_of_the_reset(self):
    _, line = status_line(27, 2 * HOUR + 15 * 60, 78, 2 * DAY + 12 * HOUR)
    self.assertRegex(line, r"\x1b\[38;5;203m▼ \+2[12]% \x1b\[38;5;247m◷ \w{3} \d\d:\d\d")

  def test_a_week_that_lasts_shows_no_time_for_100(self):
    self.assertNotIn("◷", self.line(*self.WEEK_OK))

  def test_a_week_already_used_up_shows_no_time_for_100(self):
    self.assertNotIn("◷", self.line(27, 2 * HOUR + 15 * 60, 100, 2 * DAY + 12 * HOUR))

  def test_a_5_hour_window_below_70_is_ok_not_push(self):
    self.assertRegex(self.line(10, 2 * HOUR + 15 * 60, 59, 2 * DAY + 12 * HOUR), r"↻ \d\d:\d\d • 18%")

  # 5h with 2h15m left (2h45m gone): 53% ends at 96%, 55% at 100%, 62% at 113%; the week lasts, so any ◷ is the 5-hour one
  def five_hour(self, used):
    return self.line(used, 2 * HOUR + 15 * 60, 59, 2 * DAY + 12 * HOUR)

  def test_a_5_hour_window_past_95_says_slow(self):
    self.assertRegex(self.five_hour(53), r"↻ \d\d:\d\d ▼ 96%")

  def test_a_5_hour_window_past_100_says_its_excess_and_when_it_reaches_100(self):
    # 62% after 2h45m reaches 100% after 4h26m8s; the render may start a second or more after this clock
    now = time.time()
    line = self.five_hour(62)
    runs_out = now - 165 * 60 + 165 * 60 * 100 / 62
    expected = {time.strftime("%H:%M", time.localtime(runs_out + drift)) for drift in range(0, 61, 10)}
    self.assertRegex(line, rf"↻ \d\d:\d\d ▼ \+13% ◷ ({'|'.join(expected)}) ")

  def test_the_5_hour_time_of_100_has_the_gray_of_the_reset(self):
    _, line = status_line(62, 2 * HOUR + 15 * 60, 59, 2 * DAY + 12 * HOUR)
    self.assertRegex(line, r"\x1b\[38;5;203m▼ \+13% \x1b\[38;5;247m◷ \d\d:\d\d")

  def test_a_5_hour_window_at_100_shows_no_excess_nor_time(self):
    line = self.five_hour(55)
    self.assertRegex(line, r"↻ \d\d:\d\d ▼ 100%")
    self.assertNotIn("◷", line)

  def test_a_5_hour_window_already_used_up_shows_no_time_for_100(self):
    line = self.five_hour(100)
    self.assertRegex(line, r"↻ \d\d:\d\d ▼ \+8[12]%")
    self.assertNotIn("◷", line)

  def test_no_5_hour_projection_in_its_first_30_minutes(self):
    line = self.line(3, 4 * HOUR + 40 * 60, 59, 2 * DAY + 12 * HOUR)
    self.assertRegex(line, r"3% ↻ \d\d:\d\d +\S")
    self.assertNotRegex(line, r"3% ↻ \d\d:\d\d [•▲▼]")

  def test_the_old_today_and_forecast_segments_are_gone(self):
    line = self.line(27, 2 * HOUR + 15 * 60, 59, 2 * DAY + 12 * HOUR)
    self.assertNotIn("today", line)
    self.assertNotIn("forecast", line)


def report_arguments(session_id=None):
  """The arguments the status line starts `nereus usage report` with, from a fake nereus CLI that records them; the
  reading has session_id when given."""
  now = int(time.time())
  reading = {
    "workspace": {"current_dir": "/tmp"}, "model": {"display_name": "Opus 5.5"}, "context_window": {"total_input_tokens": 1000},
    "rate_limits": {"seven_day": {"used_percentage": 59, "resets_at": now + 2 * DAY}},
    **({"session_id": session_id} if session_id else {}),
  }
  with tempfile.TemporaryDirectory() as home:
    bin_dir = pathlib.Path(home) / "bin"
    bin_dir.mkdir()
    recorded = pathlib.Path(home) / "arguments"
    (bin_dir / "nereus").write_text(f'#!/bin/sh\n[ "$1" = usage ] && echo "$@" > "{recorded}.partial" && mv "{recorded}.partial" "{recorded}"\nexit 0\n')
    (bin_dir / "nereus").chmod(0o755)
    subprocess.run(
      [SCRIPT], input=json.dumps(reading), capture_output=True, text=True,
      env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": home, "XDG_STATE_HOME": home, "XDG_CONFIG_HOME": home},
    )
    for _ in range(50):  # the report starts detached
      if recorded.exists():
        return recorded.read_text().split()
      time.sleep(0.1)
  return None


class StatusLineReport(unittest.TestCase):
  # The session that read it (getnereus/nereus#2467): a lower share read by the same session replaces the kept one
  def test_the_report_names_the_first_8_characters_of_the_session(self):
    arguments = report_arguments("3f2a9c1e-4b5d-4e6f-8a9b-0c1d2e3f4a5b")
    self.assertEqual(arguments[:3], ["usage", "report", "weekly"])
    self.assertEqual(arguments[-2:], ["--session", "3f2a9c1e"])

  def test_without_a_session_the_report_names_none(self):
    arguments = report_arguments()
    self.assertEqual(arguments[:3], ["usage", "report", "weekly"])
    self.assertNotIn("--session", arguments)


def five_hour_saved(limits, used=27.5):
  """The five-hour.json a refresh saves with the limits choice set to limits (None when it saves none), and the line."""
  now = int(time.time())
  reading = {
    "workspace": {"current_dir": "/tmp"}, "model": {"display_name": "Opus 5.5"}, "context_window": {"total_input_tokens": 1000},
    "rate_limits": {
      "five_hour": {"used_percentage": used, "resets_at": now + 2 * HOUR},
      "seven_day": {"used_percentage": 59, "resets_at": now + 2 * DAY},
    },
  }
  with tempfile.TemporaryDirectory() as home:
    config = pathlib.Path(home) / "claude-status-line" / "limits"
    config.parent.mkdir(parents=True)
    config.write_text(f"{limits}\n")
    result = subprocess.run(
      [SCRIPT], input=json.dumps(reading), capture_output=True, text=True,
      env={"PATH": "/usr/bin:/bin", "HOME": home, "XDG_STATE_HOME": home, "XDG_CONFIG_HOME": home},
    )
    saved = pathlib.Path(home) / "claude-status-line" / "five-hour.json"
    return (json.loads(saved.read_text()) if saved.exists() else None), ANSI.sub("", result.stdout)


class StatusLineFiveHourSave(unittest.TestCase):
  # claude-usage-5h reads the 5-hour window from this file, whatever segments the status line shows (#308)
  def test_the_5_hour_reading_is_saved_with_no_segment_shown(self):
    saved, line = five_hour_saved("none")
    self.assertEqual(saved["used_percentage"], 27.5)
    self.assertNotIn("28%", line)

  def test_the_5_hour_reading_is_saved_with_only_the_weekly_segment_shown(self):
    saved, line = five_hour_saved("weekly")
    self.assertEqual(saved["used_percentage"], 27.5)
    self.assertNotIn("28%", line)
    self.assertIn("59%", line)

  def test_the_5_hour_reading_saved_with_its_segment_shown_keeps_its_verdict(self):
    saved, line = five_hour_saved("both")
    self.assertEqual(saved["used_percentage"], 27.5)
    self.assertIsNotNone(saved["projection_percentage"])
    self.assertEqual(saved["verdict"], "ok")
    self.assertIn("28%", line)

  def test_the_5_hour_projection_past_100_is_saved_whole_while_the_line_shows_its_excess(self):
    # claude-usage-5h and heavy-run compare the saved figure with 100: 75% after 3h ends at 125%
    saved, line = five_hour_saved("both", used=75)
    self.assertEqual(saved["projection_percentage"], 125)
    self.assertEqual(saved["verdict"], "slow")
    self.assertIn("▼ +25% ◷", line)


def model_segment(effort=None):
  """The raw line for a reading with effort.level set to effort (absent when None)."""
  reading = {"workspace": {"current_dir": "/tmp"}, "model": {"display_name": "Opus 5.5"}, "context_window": {"total_input_tokens": 1000}}
  if effort is not None:
    reading["effort"] = {"level": effort}
  with tempfile.TemporaryDirectory() as home:
    result = subprocess.run(
      [SCRIPT], input=json.dumps(reading), capture_output=True, text=True,
      env={"PATH": "/usr/bin:/bin", "HOME": home, "XDG_STATE_HOME": home, "XDG_CONFIG_HOME": home},
    )
  return result.stdout


class StatusLineEffort(unittest.TestCase):
  # The icon before the model gains points and a warmer color as the session's effort rises
  def test_each_effort_level_has_its_icon_and_color(self):
    for effort, icon, color in [("low", "✦", 75), ("medium", "★", 114), ("high", "✶", 214), ("xhigh", "✷", 203), ("max", "✹", 177)]:
      with self.subTest(effort=effort):
        self.assertIn(f"\x1b[38;5;{color}m{icon}\x1b[38;5;247m Opus 5.5", model_segment(effort))

  def test_a_model_without_effort_keeps_the_gray_star(self):
    self.assertIn("\x1b[38;5;247m✦\x1b[38;5;247m Opus 5.5", model_segment())


TEMP_FILE = re.compile(r"^(weekly|five-hour)\.json\.\d+$")


def render_reading():
  now = int(time.time())
  return {
    "workspace": {"current_dir": "/tmp"}, "model": {"display_name": "Opus 5.5"}, "context_window": {"total_input_tokens": 1000},
    "rate_limits": {
      "five_hour": {"used_percentage": 27.5, "resets_at": now + 2 * HOUR},
      "seven_day": {"used_percentage": 59, "resets_at": now + 2 * DAY},
    },
  }


def fake_mv(home, body):
  """A bin directory, first on the PATH, whose mv runs body (a failing or a hanging rename of the saved readings)."""
  bin_dir = pathlib.Path(home) / "fake-bin"
  bin_dir.mkdir()
  (bin_dir / "mv").write_text(f"#!/bin/sh\n{body}\n")
  (bin_dir / "mv").chmod(0o755)
  return f"{bin_dir}:/usr/bin:/bin"


def render(home, path="/usr/bin:/bin"):
  return subprocess.run(
    [SCRIPT], input=json.dumps(render_reading()), capture_output=True, text=True,
    env={"PATH": path, "HOME": home, "XDG_STATE_HOME": home, "XDG_CONFIG_HOME": home},
  )


def temp_files(state):
  return sorted(entry.name for entry in state.iterdir() if TEMP_FILE.match(entry.name))


class StatusLineTempFiles(unittest.TestCase):
  # Each save writes <name>.json.<pid> and renames it: no render may leave one behind, and old leftovers are swept
  def setUp(self):
    self.home = tempfile.TemporaryDirectory()
    self.addCleanup(self.home.cleanup)
    self.state = pathlib.Path(self.home.name) / "claude-status-line"
    self.state.mkdir()

  def leftover(self, name, minutes_old):
    path = self.state / name
    path.write_text("{}")
    mtime = time.time() - minutes_old * 60
    os.utime(path, (mtime, mtime))
    return path

  def test_a_temp_file_older_than_10_minutes_is_swept(self):
    self.leftover("weekly.json.12345", 11)
    self.leftover("five-hour.json.12346", 30)
    self.assertEqual(render(self.home.name).returncode, 0)
    self.assertEqual(temp_files(self.state), [])

  def test_a_fresh_temp_file_of_another_render_is_kept(self):
    self.leftover("weekly.json.12345", 2)
    self.assertEqual(render(self.home.name).returncode, 0)
    self.assertEqual(temp_files(self.state), ["weekly.json.12345"])

  def test_a_normal_render_saves_both_readings_and_leaves_no_temp_file(self):
    self.assertEqual(render(self.home.name).returncode, 0)
    self.assertEqual(json.loads((self.state / "weekly.json").read_text())["used_percentage"], 59)
    self.assertEqual(json.loads((self.state / "five-hour.json").read_text())["used_percentage"], 27.5)
    self.assertEqual(temp_files(self.state), [])

  def test_a_failed_rename_leaves_no_temp_file_and_the_render_still_prints(self):
    result = render(self.home.name, fake_mv(self.home.name, "exit 1"))
    self.assertEqual(result.returncode, 0)
    self.assertIn("Opus 5.5", result.stdout)
    self.assertEqual(temp_files(self.state), [])

  def test_a_render_stopped_with_sigterm_leaves_no_temp_file(self):
    # The rename hangs, so the render is stopped between writing the temp file and renaming it, as a slow render is
    process = subprocess.Popen(
      [SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True, start_new_session=True,
      env={"PATH": fake_mv(self.home.name, "exec sleep 30"), "HOME": self.home.name, "XDG_STATE_HOME": self.home.name, "XDG_CONFIG_HOME": self.home.name},
    )
    process.stdin.write(json.dumps(render_reading()))
    process.stdin.close()
    for _ in range(100):
      if temp_files(self.state):
        break
      time.sleep(0.05)
    self.assertEqual(len(temp_files(self.state)), 1)
    os.killpg(process.pid, signal.SIGTERM)
    self.assertEqual(process.wait(timeout=10), 143)
    self.assertEqual(temp_files(self.state), [])


if __name__ == "__main__":
  unittest.main()

"""nereus-registry-cleanup's hourly: one cleanup a day, never in line behind an end-to-end test (getnereus/nereus#3840)."""
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "utilities" / "nereus-registry-cleanup" / "hourly"
RESOURCE = """#!/bin/bash
echo "resource $*" >> "${CALLS}"
[[ -n "${BUSY}" ]] && exit 75
while [[ "${1}" != "--" ]]; do shift; done
shift
exec "$@"
"""
CLEANUP = """#!/bin/bash
echo "cleanup $*" >> "${CALLS}"
exit "${CLEANUP_CODE:-0}"
"""


class Hourly(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.work = pathlib.Path(folder.name)
    self.calls = self.work / "calls"
    self.stamp = self.work / "state" / "nereus-registry-cleanup" / "last-success"
    for name, text in (("lock/resource", RESOURCE), ("registry/cleanup", CLEANUP)):
      path = self.work / "nereus" / "scripts" / name
      path.parent.mkdir(parents=True)
      path.write_text(text)
      path.chmod(0o755)

  def cleaned(self, hours):
    self.stamp.parent.mkdir(parents=True, exist_ok=True)
    self.stamp.touch()
    then = time.time() - hours * 3600 - 60
    os.utime(self.stamp, (then, then))

  def age(self):
    return (time.time() - self.stamp.stat().st_mtime) / 3600

  def hourly(self, **environment):
    self.calls.write_text("")
    result = subprocess.run([SCRIPT], capture_output=True, text=True, env={
      "PATH": os.environ["PATH"], "HOME": str(self.work), "XDG_STATE_HOME": str(self.work / "state"),
      "NEREUS_FOLDER": str(self.work / "nereus"), "CALLS": str(self.calls), **environment,
    })
    return result.returncode, [line.replace(str(self.work), "") for line in self.calls.read_text().splitlines()]

  def asked(self, seconds):
    return f"resource --max-wait {seconds} registry -- /nereus/scripts/registry/cleanup --apply"

  def test_nothing_runs_within_23_hours_of_the_last_one(self):
    self.cleaned(22)
    self.assertEqual(self.hourly(), (0, []))

  def test_one_that_is_due_runs_and_is_recorded(self):
    self.cleaned(23)
    self.assertEqual(self.hourly(), (0, [self.asked(0), "cleanup --apply"]))
    self.assertLess(self.age(), 0.1)

  def test_a_registry_in_use_is_left_for_the_next_hour(self):
    self.cleaned(30)
    self.assertEqual(self.hourly(BUSY="yes"), (0, [self.asked(0)]))
    self.assertGreater(self.age(), 29)

  def test_past_72_hours_it_waits_for_15_minutes(self):
    self.cleaned(72)
    self.assertEqual(self.hourly(BUSY="yes"), (0, [self.asked(900)]))

  def test_with_none_on_record_it_is_due_and_overdue_48_hours_later(self):
    self.assertEqual(self.hourly(BUSY="yes"), (0, [self.asked(0)]))
    self.assertAlmostEqual(self.age(), 24, delta=0.1)

  def test_a_cleanup_that_fails_is_said_and_not_recorded(self):
    self.cleaned(25)
    self.assertEqual(self.hourly(CLEANUP_CODE="3"), (3, [self.asked(0), "cleanup --apply"]))
    self.assertGreater(self.age(), 24)


if __name__ == "__main__":
  unittest.main()

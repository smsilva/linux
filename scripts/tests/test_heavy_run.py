"""heavy-run: the number of slots follows the readings by the table; a run takes a slot, or waits and says why.

The decision is a pure function (decide), and so is the settle time after a grant (settle): the tests give them
readings and assert the number and the wait. The runs get a state folder of their own, every reading and no settle
time unless the test is about it, so they neither see nor change the machine's slots.

Run: python3 -m unittest scripts/tests/test_heavy_run.py
"""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "bin" / "heavy-run"
README = pathlib.Path(__file__).resolve().parents[2] / "claude" / "heavy-run" / "README.md"
GAVE_UP = 75
TOO_DEEP = 78
AS_SUITE = ("env", "RUN=make deck-test")  # before a command: it runs the same, in the class of a suite, so it takes a slot
CANCELLED = 79

# A machine with nothing to say: 8 cores, every machine reading on its quiet side.
CALM = {
  "cores": 8,
  "memory-available": 60.0,
  "memory-total": 32.0,
  "cpu-pressure": 5.0,
  "memory-pressure": 0.0,
  "memory-full-pressure": 0.0,
  "io-pressure": 2.0,
  "clusters": 0,
  "cluster-memory": 0.0,
  "cluster-ceiling": 3,
  "cluster-banned": None,
}
OMIT = ...  # a reading left out of --reading, so the run measures it (the learned ceiling, in its own state folder)


def with_changes(changes):
  return {**CALM, **{name.replace("_", "-"): value for name, value in changes.items()}}


def load():
  """The script as a module, for its pure function."""
  sys.dont_write_bytecode = True  # no __pycache__ next to the scripts
  loader = importlib.machinery.SourceFileLoader("heavy_run", str(SCRIPT))
  module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
  loader.exec_module(module)
  return module


class Decision(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()

  def decide(self, **changes):
    return self.heavy_run.decide(with_changes(changes))

  def slots(self, **changes):
    return self.decide(**changes).slots

  def test_the_base_is_one_slot_per_4_cores_and_at_least_one(self):
    for cores, slots in ((1, 1), (2, 1), (4, 1), (7, 1), (8, 2), (12, 3), (16, 4)):
      with self.subTest(cores=cores):
        self.assertEqual(self.slots(cores=cores), slots)

  def test_each_row_of_the_table(self):
    # 16 cores: a base of 4
    rows = (
      ({}, 4),
      ({"memory_available": 25.0}, 4),
      ({"memory_available": 24.9}, 1),
      ({"memory_available": 10.0}, 1),
      ({"memory_available": 9.9}, 0),   # pause
      ({"cpu_pressure": 19.9}, 4),
      ({"cpu_pressure": 20.0}, 2),
      ({"cpu_pressure": 39.9}, 2),
      ({"cpu_pressure": 40.0}, 1),
      ({"memory_pressure": 9.9}, 4),
      ({"memory_pressure": 10.0}, 1),
      ({"memory_pressure": 29.9}, 1),
      ({"memory_pressure": 30.0}, 0),   # pause
      ({"memory_full_pressure": 4.9}, 4),
      ({"memory_full_pressure": 5.0}, 0),  # pause: every task waited on memory for 5% of the last 10 seconds
      ({"io_pressure": 39.9}, 4),
      ({"io_pressure": 40.0}, 1),
    )
    for changes, slots in rows:
      with self.subTest(changes=changes):
        self.assertEqual(self.slots(cores=16, **changes), slots)

  def test_the_slots_are_the_lowest_any_reading_allows(self):
    self.assertEqual(self.slots(cores=16), 4)
    self.assertEqual(self.slots(cores=16, cpu_pressure=25.0), 2)
    self.assertEqual(self.slots(cores=16, cpu_pressure=25.0, io_pressure=50.0), 1)
    self.assertEqual(self.slots(cores=16, cpu_pressure=25.0, io_pressure=50.0, memory_available=5.0), 0)
    self.assertEqual(self.slots(cores=4, cpu_pressure=25.0), 1, "at most 2 never raises a base of 1")

  def test_a_worse_reading_never_gives_more_slots_and_its_worst_value_gives_fewer(self):
    # The negative control of the table: each reading swept from its quiet side to its worst, on 16 cores
    sweeps = {
      "memory_available": (90.0, 40.0, 25.0, 20.0, 10.0, 9.0, 0.0),
      "cpu_pressure": (0.0, 19.0, 20.0, 39.0, 40.0, 70.0, 100.0),
      "memory_pressure": (0.0, 5.0, 10.0, 20.0, 30.0, 80.0),
      "memory_full_pressure": (0.0, 2.0, 4.9, 5.0, 50.0),
      "io_pressure": (0.0, 20.0, 39.0, 40.0, 90.0),
    }
    for name, values in sweeps.items():
      with self.subTest(reading=name):
        slots = [self.slots(cores=16, **{name: value}) for value in values]
        self.assertEqual(slots, sorted(slots, reverse=True), "a worse value gave more slots")
        self.assertLess(slots[-1], slots[0], "the worst value did not lower the number")

  def test_only_memory_pauses(self):
    self.assertEqual(self.slots(cpu_pressure=100.0, io_pressure=100.0), 1)
    self.assertEqual(self.slots(memory_available=0.0), 0)
    self.assertEqual(self.slots(memory_pressure=100.0), 0)
    self.assertEqual(self.slots(memory_full_pressure=100.0), 0)

  def test_an_unknown_reading_never_raises(self):
    for name in CALM:
      for context in ({}, {"cores": 16}):
        with self.subTest(reading=name, context=context):
          known = self.heavy_run.decide(with_changes(context)).slots
          unknown = self.heavy_run.decide({**with_changes(context), name: None}).slots
          self.assertLessEqual(unknown, known)
    self.assertEqual(self.slots(cores=16, cpu_pressure=None), 1, "an unknown machine reading allows one")
    self.assertEqual(self.slots(cores=None), 1, "unknown cores give the base of one")

  def test_the_readings_are_the_machine_s_alone(self):
    # No audio call, load average or Claude window: neither measured nor shown (smsilva/linux#390)
    self.assertEqual(set(self.heavy_run.MEASURES), set(CALM))
    self.assertEqual([verdict.name for verdict in self.decide().verdicts], [
      "cores", "memory-available", "cpu-pressure", "memory-pressure", "memory-full-pressure", "io-pressure",
      "cluster-ceiling", "cluster-limit", "clusters",
    ])

  def test_three_scene_clusters_pause_a_scene_and_nothing_else(self):
    scene = self.heavy_run.SCENE
    self.assertEqual(self.heavy_run.decide(with_changes({"clusters": 2}), scene).slots, 2)
    decision = self.heavy_run.decide(with_changes({"clusters": 3}), scene)
    self.assertEqual(decision.slots, 0)
    self.assertEqual([(verdict.name, verdict.value) for verdict in decision.deciding], [("cluster-ceiling", "3"), ("cluster-limit", "3"), ("clusters", "3")])
    self.assertEqual(decision.deciding[-1].rule, "3 or more, a scene: pause")
    self.assertEqual(self.heavy_run.decide(with_changes({"clusters": 5}), self.heavy_run.SUITE).slots, 2)
    self.assertEqual(self.slots(clusters=5), 2, "a small command")
    rules = {verdict.name: verdict.rule for verdict in self.decide(clusters=5).verdicts}
    self.assertEqual(rules["clusters"], "not a scene: no limit")
    self.assertEqual(self.heavy_run.decide(with_changes({"clusters": None}), scene).slots, 1, "unknown allows one scene")
    self.assertEqual(self.heavy_run.decide(with_changes({"clusters": None}), self.heavy_run.SUITE).slots, 2)

  def scene(self, **changes):
    return self.heavy_run.decide(with_changes(changes), self.heavy_run.SCENE)

  def limit(self, **changes):
    verdict = {verdict.name: verdict for verdict in self.scene(**changes).verdicts}["cluster-limit"]
    return int(verdict.value), verdict.rule

  def test_the_cluster_limit_is_what_the_memory_over_the_floor_fits_on_top_of_the_clusters_running(self):
    # 60% of 32 GiB is 19.2 available, 12.8 over the floor of 6.4: three clusters of 4 GiB
    self.assertEqual(self.limit(cluster_ceiling=5), (3, "lowest of memory 3 (12.8 GiB over the floor at 4.0 GiB a cluster: 3 more than 0 running), ceiling 5"))
    self.assertEqual(self.limit(cluster_ceiling=5, memory_available=40.0)[0], 1, "6.4 GiB over the floor: one more")
    # Two running clusters holding 12 GiB are 6 GiB each: two more fit
    self.assertEqual(self.limit(cluster_ceiling=5, clusters=2, cluster_memory=12.0),
                     (4, "lowest of memory 4 (12.8 GiB over the floor at 6.0 GiB a cluster: 2 more than 2 running), ceiling 5"))
    self.assertEqual(self.scene(cluster_ceiling=5, clusters=3, cluster_memory=9.0).slots, 2, "three small clusters and room for more: a fourth scene runs")
    self.assertEqual(self.limit(cluster_ceiling=5, clusters=2, cluster_memory=2.0)[0], 5, "a cluster counts at least 4 GiB, however young")

  def test_the_ceiling_bounds_the_cluster_limit(self):
    self.assertEqual(self.limit(cluster_ceiling=2), (2, "lowest of memory 3 (12.8 GiB over the floor at 4.0 GiB a cluster: 3 more than 0 running), ceiling 2"))
    self.assertEqual(self.scene(cluster_ceiling=2, clusters=2).slots, self.heavy_run.PAUSE)

  def test_the_cluster_limit_is_never_under_one(self):
    # 26% of 32 GiB is 8.3 available, 1.9 over the floor: no cluster fits, and one scene still runs on an empty machine
    self.assertEqual(self.limit(memory_available=26.0), (1, "lowest of memory 0 (1.9 GiB over the floor at 4.0 GiB a cluster: 0 more than 0 running), ceiling 3, at least 1"))
    self.assertEqual(self.scene(memory_available=26.0).slots, 2)
    self.assertEqual(self.scene(memory_available=26.0, clusters=1).slots, self.heavy_run.PAUSE)

  def test_pressure_holds_the_clusters_at_those_running(self):
    for changes, part in (
      ({"cpu_pressure": 45.0}, "cpu pressure 45.0% (40% or more: 2 running)"),
      ({"memory_pressure": 6.0}, "memory pressure 6.0% (5% or more: 2 running)"),
      ({"cpu_pressure": None}, "cpu pressure unknown (2 running)"),
    ):
      with self.subTest(changes=changes):
        limit, rule = self.limit(cluster_ceiling=5, clusters=2, cluster_memory=8.0, **changes)
        self.assertEqual(limit, 2)
        self.assertIn(part, rule)
        self.assertEqual(self.scene(cluster_ceiling=5, clusters=2, cluster_memory=8.0, **changes).slots, self.heavy_run.PAUSE)
    self.assertEqual(self.limit(cluster_ceiling=5, memory_pressure=4.9, cpu_pressure=39.0)[0], 3, "under the thresholds: the memory decides")

  def test_the_scenes_granted_count_as_clusters_before_their_cluster_shows(self):
    decision = self.scene(clusters=0, scenes=2, cluster_ceiling=2)
    self.assertEqual(decision.slots, self.heavy_run.PAUSE)
    clusters = {verdict.name: verdict for verdict in decision.verdicts}["clusters"]
    self.assertEqual((clusters.value, clusters.rule), ("0, 2 scenes held", "2 or more, a scene: pause"))
    self.assertEqual(self.scene(clusters=2, scenes=1, cluster_ceiling=3).slots, 2, "the larger of the two counts")
    self.assertEqual({verdict.name: verdict.value for verdict in self.scene(clusters=1, scenes=1).verdicts}["clusters"], "1")
    self.assertEqual(self.scene(clusters=None, scenes=2).slots, 1, "an unknown count stays unknown: one scene")

  def test_a_banned_value_caps_the_cluster_limit_under_it(self):
    limit, rule = self.limit(cluster_ceiling=5, cluster_banned=3)
    self.assertEqual(limit, 2)
    self.assertTrue(rule.endswith(", ceiling 5, banned from 3 (2)"), rule)
    rules = {verdict.name: verdict.rule for verdict in self.scene(cluster_ceiling=2, cluster_banned=3).verdicts}
    self.assertEqual(rules["cluster-ceiling"], "learned from the scenes' runs, 1 to 5; 3 or more banned")
    self.assertNotIn("banned", self.limit(cluster_ceiling=5)[1], "nothing banned: no part")

  def test_an_unknown_cluster_reading_never_raises_the_limit(self):
    self.assertEqual(self.limit(memory_available=None), (1, "lowest of memory unknown (1), ceiling 3"))
    self.assertEqual(self.limit(cluster_ceiling=None)[0], 1)
    self.assertIn("ceiling unknown (1)", self.limit(cluster_ceiling=None)[1])
    self.assertEqual(self.limit(cluster_ceiling=5, clusters=2, cluster_memory=None),
                     (2, "lowest of memory unknown with 2 running (2), ceiling 5"), "an unknown cluster memory holds the clusters running")
    self.assertEqual(self.limit(cluster_ceiling=5, clusters=0, cluster_memory=None)[0], 3, "with none running, a cluster counts 4 GiB")
    for changes in ({}, {"cluster_memory": 3.0}, {"cluster_memory": None}, {"memory_available": None}, {"cluster_ceiling": None}):
      with self.subTest(changes=changes):
        known = self.limit(cluster_ceiling=5, clusters=1, cluster_memory=8.0)[0]
        self.assertLessEqual(self.limit(**{"cluster_ceiling": 5, "clusters": 1, "cluster_memory": 8.0, **changes})[0], max(known, 5))

  def test_a_suite_or_a_small_command_never_waits_for_the_cluster_limit(self):
    for kind in (self.heavy_run.SUITE, self.heavy_run.SMALL):
      with self.subTest(kind=kind):
        self.assertEqual(self.heavy_run.decide(with_changes({"clusters": 4, "cluster_ceiling": 1, "memory_available": 26.0}), kind).slots, 2)

  def test_the_class_of_a_command(self):
    classes = {
      # Nereus's end-to-end, real-tools and contract tests bring up a k3d cluster, through make or run directly (getnereus/nereus#3465)
      "scene": (["make", "test-e2e"], ["make", "test-e2e-idp"], ["make", "-C", "nereus", "test-e2e-platform"], ["make", "test-contract"],
                ["sh", "-c", "make lint test-e2e-foo"], ["test/core", "--level", "e2e"], ["./test/core"], ["test/e2e/platform", "--keep-cluster"],
                ["/home/u/git/nereus/test/e2e/presentations"], ["k3d", "cluster", "create", "nereus-scn-1"]),
      "suite": (["make", "checks"], ["make", "test"], ["make", "lint", "test"], ["make", "deck-test"], ["make", "docs-build", "shellcheck"],
                ["make", "test-integration-kube"], ["make", "test-contracts-list"], ["make", "checks", "CHECKS=lint"], ["uv", "run", "pytest"], ["python3", "-m", "unittest", "discover"],
                ["docker", "build", "."]),
      "small": (["sleep", "5"], ["make", "lint"], ["make", "docs-build"], ["make", "-C", "nereus", "lint", "docs-build"], ["make", "build"], ["sh", "-c", "touch started"], ["python3", "-m", "unittest", "scripts/tests/test_x.py"],
                ["cat", "scenes"], ["make", "scenes-list"], ["scripts/checks/scenes"], ["cat", "test/scene-timing.md"],
                # Nereus's old scene targets only print a hint now (getnereus/nereus#3465)
                ["make", "scene"], ["make", "-C", "nereus", "scene-core"], ["make", "scene-presentations"],
                ["test/core-phases-test"], ["cat", "test/e2e/presentations-deck.yaml"], ["ls", "test/e2e/"]),
    }
    for expected, commands in classes.items():
      for command in commands:
        with self.subTest(command=command):
          self.assertEqual(self.heavy_run.classify(command), expected)

  def test_the_suites_that_keep_the_most_cores_busy_count_as_two_slots(self):
    weights = {
      2: ("make test", "make checks", "make --no-print-directory test-integration-browser", "make test-integration-browser-full", "make -C nereus lint test", "sh -c 'make test'"),
      1: ("make deck-test", "make test-integration-kube", "make test-contract", "make test-e2e-presentations", "uv run pytest", "make tests", None),
    }
    for expected, commands in weights.items():
      for command in commands:
        with self.subTest(command=command):
          self.assertEqual(self.heavy_run.weight({"command": command}), expected)
    self.assertEqual(self.heavy_run.weight(None), 1, "a lock taken outside heavy-run")
    self.assertEqual(self.heavy_run.used({1: {"command": "make test"}, 2: {"command": "make test-contract"}, 3: None}), 4)

  def test_a_run_that_counts_as_two_needs_two_free_or_all_there_are(self):
    fits = lambda command: [[self.heavy_run.fits({"command": command}, taken, slots) for taken in range(slots + 1)] for slots in (1, 2, 4)]
    self.assertEqual(fits("make test"), [[True, False], [True, False, False], [True, True, True, False, False]])
    self.assertEqual(fits("make test-contract"), [[True, False], [True, True, False], [True, True, True, True, False]])

  def test_the_same_readings_always_give_the_same_number(self):
    readings = with_changes({"cpu_pressure": 25.0, "cores": 16})
    self.assertEqual({self.heavy_run.decide(dict(readings)).slots for _ in range(50)}, {2})

  def test_each_reading_names_the_rule_it_triggered_and_the_ones_that_decide(self):
    decision = self.decide(cpu_pressure=59.8, io_pressure=45.0)
    rules = {verdict.name: (verdict.value, verdict.rule) for verdict in decision.verdicts}
    self.assertEqual(rules["cores"], ("8", "base 2"))
    self.assertEqual(rules["memory-available"], ("60.0%", "25% or more: no limit"))
    self.assertEqual(rules["cpu-pressure"], ("59.8%", "40% or more: at most 1"))
    self.assertEqual(rules["memory-pressure"], ("0.0%", "under 10%: no limit"))
    self.assertEqual(rules["memory-full-pressure"], ("0.0%", "under 5%: no limit"))
    self.assertEqual([verdict.name for verdict in decision.deciding], ["cpu-pressure", "io-pressure"])

    def rule(name, **changes):
      return {verdict.name: verdict.rule for verdict in self.decide(**changes).verdicts}[name]
    self.assertEqual(rule("memory-available", memory_available=5.0), "under 10%: pause")
    self.assertEqual(rule("cpu-pressure", cpu_pressure=20.0), "20% or more: at most 2")
    self.assertEqual(rule("cpu-pressure"), "under 20%: no limit")
    self.assertEqual(rule("io-pressure", io_pressure=None), "unknown: at most 1")
    self.assertEqual([verdict.name for verdict in self.decide().deciding], ["cores"])


class SettleTime(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()
    cls.seconds = cls.heavy_run.SETTLE_SECONDS

  def wait(self, held, since, seconds=None):
    return self.heavy_run.settle(held, since, self.seconds if seconds is None else seconds).wait

  def test_the_settle_time_is_30_seconds(self):
    self.assertEqual(self.seconds, 30)

  def test_after_a_grant_no_other_slot_is_granted_for_the_settle_time(self):
    for since, wait in ((0, 30), (0.4, 29.6), (12, 18), (29, 1), (29.9, 0.1), (30, 0), (31, 0), (3600, 0)):
      with self.subTest(since=since):
        self.assertAlmostEqual(self.wait(1, since), wait)
    self.assertEqual(self.wait(2, 12), 18, "with two slots held as with one")

  def test_with_no_slot_held_nothing_is_settling(self):
    # A run on an idle machine never waits for it, whatever the last grant
    for since in (0, 1, 29, 30, None):
      with self.subTest(since=since):
        self.assertEqual(self.wait(0, since), 0)

  def test_an_unknown_last_grant_never_raises(self):
    self.assertEqual(self.wait(1, None), float("inf"), "with a slot held it grants no new slot")

  def test_a_grant_further_back_never_waits_longer(self):
    # The negative control: swept from a grant just made to one long settled, the wait only falls, down to none
    waits = [self.wait(1, since) for since in (0, 5, 15, 29, 30, 600)]
    self.assertEqual(waits, sorted(waits, reverse=True))
    self.assertGreater(waits[0], 0)
    self.assertEqual(waits[-1], 0)

  def test_a_settle_time_of_zero_is_none(self):
    self.assertEqual(self.wait(1, 0, seconds=0), 0)
    self.assertEqual(self.wait(1, None, seconds=0), 0)

  def test_it_names_the_rule_it_triggered(self):
    def verdict(held, since):
      found = self.heavy_run.settle(held, since, self.seconds).verdict
      return found.label, found.value, found.rule
    self.assertEqual(verdict(1, 3.7), ("last grant", "3s ago", "under 30s ago, with a slot held: no new slot"))
    self.assertEqual(verdict(1, 95), ("last grant", "1m35s ago", "30s ago or more: no limit"))
    self.assertEqual(verdict(1, None), ("last grant", "unknown", "unknown, with a slot held: no new slot"))
    self.assertEqual(verdict(0, 3.7), ("last grant", "3s ago", "no slot held: no limit"))
    self.assertEqual(verdict(0, None), ("last grant", "unknown", "no slot held: no limit"))


class Reservations(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()

  def admit(self, kind, available, reserved, total=32.0):
    return self.heavy_run.admit(getattr(self.heavy_run, kind.upper()), available, total, reserved)

  def test_the_sizes_the_window_and_the_floor(self):
    heavy_run = self.heavy_run
    self.assertEqual(heavy_run.RESERVE_GIB, {heavy_run.SCENE: 4.0, heavy_run.SUITE: 2.0, heavy_run.SMALL: 0.5})
    self.assertEqual((heavy_run.RESERVE_MINUTES, heavy_run.MEMORY_FLOOR), (10, 20))

  def test_a_grant_leaves_the_floor_of_memory_after_the_reservations_and_its_own(self):
    # 32 GiB, the floor 6.4: at 30% (9.6 GiB) a scene would leave 5.6, a suite 7.6, a small command 9.1
    self.assertTrue(self.admit("scene", 30.0, 0.0).holds)
    self.assertFalse(self.admit("suite", 30.0, 0.0).holds)
    self.assertFalse(self.admit("small", 30.0, 0.0).holds)
    # At 50% (16 GiB): one scene reserved lets another one in (8.0 left), two do not (4.0)
    self.assertFalse(self.admit("scene", 50.0, 4.0).holds)
    self.assertTrue(self.admit("scene", 50.0, 8.0).holds)
    self.assertTrue(self.admit("scene", 50.0, 6.0).holds, "6.0 left")
    self.assertFalse(self.admit("suite", 50.0, 6.0).holds, "a suite still fits: 8.0 left")
    self.assertFalse(self.admit("scene", 32.5, 0.0).holds, "exactly the floor is enough")

  def test_more_reserved_or_less_available_never_admits_what_was_held(self):
    for kind in ("scene", "suite", "small"):
      with self.subTest(kind=kind):
        holds = [self.admit(kind, 50.0, reserved).holds for reserved in (0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0)]
        self.assertEqual(holds, sorted(holds))
        holds = [self.admit(kind, available, 0.0).holds for available in (90.0, 50.0, 30.0, 25.0, 20.0, 10.0)]
        self.assertEqual(holds, sorted(holds))
        self.assertTrue(holds[-1])

  def test_an_unknown_memory_never_holds(self):
    for available, total, reserved in ((None, 32.0, 0.0), (50.0, None, 0.0)):
      verdict, holds = self.heavy_run.admit(self.heavy_run.SCENE, available, total, reserved)
      self.assertFalse(holds)
      self.assertEqual((verdict.value, verdict.rule), ("unknown", "unknown: no limit"))

  def test_it_names_the_rule_it_triggered(self):
    verdict, holds = self.admit("scene", 40.0, 4.0)
    self.assertEqual((verdict.label, verdict.value, verdict.rule), (
      "memory reserved", "4.0 GiB",
      "12.8 GiB available - 4.0 reserved - 4.0 for a scene = 4.8 GiB, under the floor of 6.4: no new slot",
    ))
    verdict, holds = self.admit("small", 60.0, 0.0)
    self.assertEqual(verdict.rule, "19.2 GiB available - 0.0 reserved - 0.5 for a small command = 18.7 GiB, the floor of 6.4 or more: no limit")

  def test_the_reservations_are_those_of_the_slots_granted_in_the_last_10_minutes(self):
    now = 10_000.0
    held = {
      1: {"pid": 1, "class": "scene", "reserve": 4.0, "since": now - 60},
      2: {"pid": 2, "class": "suite", "reserve": 2.0, "since": now - 601},  # past the 10 minutes: its use shows in MemAvailable
      3: None,  # a lock taken outside heavy-run: counted as a suite
      4: {"pid": 4, "since": now - 30},  # an older heavy-run's record, with no class: counted as a suite
      5: {"pid": 5, "command": "make test-e2e-tenancy", "since": now - 30},  # with no class but its command: a scene
    }
    self.assertEqual(self.heavy_run.reserved(held, now), 12.0)
    self.assertEqual(self.heavy_run.reserved({}, now), 0.0)


class Line(unittest.TestCase):
  """The queue: a run yields to each run that asked earlier and could take a slot now (ahead, pure)."""

  NOW = 100000.0

  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()

  def waiter(self, ticket=1, kind="small", slots=2, waited=30.0, seen=1.0, poll=5.0):
    return {"ticket": ticket, "pid": 4000 + ticket, "class": kind, "slots": slots, "asked": self.NOW - waited, "seen": self.NOW - seen, "poll": poll}

  def ahead(self, *earlier, held=1, available=60.0, reserved=0.0, total=32.0):
    found = self.heavy_run.ahead(list(earlier), held, available, total, reserved, self.NOW)
    return found and found["ticket"]

  def test_the_bounds(self):
    self.assertEqual((self.heavy_run.QUEUE_STALE, self.heavy_run.PASS_SECONDS), (60, 600))

  def test_a_run_that_counts_as_two_is_passed_for_10_minutes_at_most(self):
    checks = {**self.waiter(1, kind="suite", slots=4), "command": "make checks"}
    self.assertEqual(self.ahead(checks, held=2), 1, "its two slots are free")
    self.assertIsNone(self.ahead(checks, held=3), "one is free: a run that needs one goes first")
    aged = {**checks, "asked": self.NOW - 600.0}
    self.assertEqual(self.ahead(aged, held=3), 1, "the free slot is kept for it")
    self.assertIsNone(self.ahead(aged, held=4))

  def test_a_run_yields_to_the_first_earlier_run_that_could_take_a_slot(self):
    self.assertIsNone(self.ahead())
    self.assertEqual(self.ahead(self.waiter(1)), 1)
    self.assertEqual(self.ahead(self.waiter(1), self.waiter(2)), 1)

  def test_an_earlier_run_with_no_slot_free_by_its_own_reading_is_passed(self):
    # A scene over the cluster limit reads 0 slots, one whose call cannot be read 1: the runs behind them go on
    self.assertIsNone(self.ahead(self.waiter(1, kind="scene", slots=0)))
    self.assertIsNone(self.ahead(self.waiter(1, slots=1), held=1))
    self.assertEqual(self.ahead(self.waiter(1, slots=1), held=0), 1, "it has a slot again once none is held")
    self.assertEqual(self.ahead(self.waiter(1, kind="scene", slots=0), self.waiter(2)), 2, "the next one in line still comes first")

  def test_an_earlier_run_whose_reservation_does_not_fit_is_passed_for_10_minutes(self):
    # 32 GiB, floor 6.4: 30% is 9.6 GiB, less 0.5 reserved; a scene's 4.0 leave 5.1 (held), a small command's 0.5 fit
    scene = self.waiter(1, kind="scene", waited=599.0)
    self.assertIsNone(self.ahead(scene, available=30.0, reserved=0.5))
    self.assertEqual(self.ahead(self.waiter(1, waited=599.0), available=30.0, reserved=0.5), 1, "a small command fits: it comes first")

  def test_after_10_minutes_the_reservations_no_longer_count_against_an_earlier_run(self):
    # 36% is 11.5 GiB: with 2.0 reserved a scene's 4.0 leave 5.5 (held); with nothing reserved 7.5 (it fits)
    self.assertIsNone(self.ahead(self.waiter(1, kind="scene", waited=599.0), available=36.0, reserved=2.0))
    self.assertEqual(self.ahead(self.waiter(1, kind="scene", waited=600.0), available=36.0, reserved=2.0), 1)
    # 30%: not even with nothing reserved (5.6), so the memory in use keeps it out and the runs behind it go on
    self.assertIsNone(self.ahead(self.waiter(1, kind="scene", waited=3600.0), available=30.0, reserved=2.0))

  def test_an_earlier_run_that_stopped_asking_holds_no_place(self):
    self.assertEqual(self.ahead(self.waiter(1, seen=64.9)), 1)
    self.assertIsNone(self.ahead(self.waiter(1, seen=65.0)), "60 seconds and its poll of 5 without asking")
    self.assertEqual(self.ahead(self.waiter(1, seen=65.0, poll=30.0)), 1, "a longer poll is given its time")

  def test_a_record_it_cannot_read_holds_no_place(self):
    for broken in ({"ticket": 1}, {**self.waiter(1), "seen": "soon"}, {**self.waiter(1), "slots": None}, {**self.waiter(1), "slots": True}):
      with self.subTest(broken=broken):
        self.assertIsNone(self.heavy_run.ahead([broken], 1, 60.0, 32.0, 0.0, self.NOW))
    self.assertEqual(self.ahead({**self.waiter(1), "class": "other", "asked": None}), 1, "an unknown class counts as a suite")

  def test_an_unknown_memory_never_passes_an_earlier_run(self):
    self.assertEqual(self.heavy_run.ahead([self.waiter(1, kind="scene")], 1, None, None, 9.0, self.NOW)["ticket"], 1)


class Worktree(unittest.TestCase):
  """A run waits for its worktree before it takes a slot (smsilva/linux#392): busy and worktree_of."""

  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()

  def test_a_worktree_is_taken_by_a_suite_or_a_scene_that_holds_a_slot_there(self):
    def busy(kind, held_kind, worktree="/work/a", held_worktree="/work/a"):
      return self.heavy_run.busy({"class": kind, "worktree": worktree}, {1: None, 3: {"class": held_kind, "worktree": held_worktree}})
    for kind in ("suite", "scene"):
      for held_kind in ("suite", "scene"):
        with self.subTest(kind=kind, held=held_kind):
          self.assertEqual(busy(kind, held_kind), 3, "the slot that holds it")
    self.assertIsNone(busy("small", "suite"), "a small command is not held by the rule")
    self.assertIsNone(busy("suite", "small"), "nor does one hold a worktree")
    self.assertIsNone(busy("suite", "suite", worktree="/work/b"), "another worktree")
    self.assertIsNone(busy("suite", "suite", worktree=None, held_worktree=None), "no worktree known: never held")

  def test_an_older_record_with_no_worktree_holds_none(self):
    self.assertIsNone(self.heavy_run.busy({"class": "suite", "worktree": "/work/a"}, {1: {"class": "suite", "command": "make checks"}}))
    self.assertIsNone(self.heavy_run.busy({"class": "suite", "command": "make checks"}, {1: {"class": "suite", "worktree": "/work/a"}}))

  def test_an_earlier_run_whose_worktree_is_taken_is_passed(self):
    now = 1000.0
    waiter = {"ticket": 1, "class": "suite", "slots": 4, "asked": now - 5, "seen": now - 1, "poll": 5.0, "worktree": "/work/a"}
    held = {1: {"class": "suite", "worktree": "/work/a"}}
    self.assertIsNone(self.heavy_run.ahead([waiter], 1, 60.0, 32.0, 0.0, now, held))
    self.assertEqual(self.heavy_run.ahead([{**waiter, "worktree": "/work/b"}], 1, 60.0, 32.0, 0.0, now, held)["ticket"], 1)

  def test_the_worktree_is_the_linked_one_the_command_runs_in(self):
    with tempfile.TemporaryDirectory() as name:
      root = pathlib.Path(name).resolve()
      for tree in ("one", "two"):
        (root / tree / "docs").mkdir(parents=True)
        (root / tree / ".git").write_text(f"gitdir: {root}/main/.git/worktrees/{tree}\n")
      (root / "main" / ".git").mkdir(parents=True)
      (root / "module").mkdir()
      (root / "module" / ".git").write_text("gitdir: ../main/.git/modules/module\n")
      one, two, main = (str(root / tree) for tree in ("one", "two", "main"))
      for command, folder, expected in (
        (["make", "checks"], one, one),
        (["make", "checks"], f"{one}/docs", one),
        (["make", "-C", two, "checks"], one, two),
        (["make", "--directory", "../two", "checks"], one, two),
        (["make", f"--directory={two}/docs", "checks"], main, two),
        (["make", f"-C{two}", "checks"], main, two),
        (["make", "checks"], main, None),    # the main clone: its sessions may work in any worktree
        (["make", "checks"], str(root / "module"), None),
        (["make", "checks"], str(root), None),
      ):
        with self.subTest(command=command, folder=folder):
          self.assertEqual(self.heavy_run.worktree_of(command, folder), expected)


class Small(unittest.TestCase):
  """The small commands, in no slot (decide_small, long_small; pure)."""

  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()

  def most(self, held=0, **changes):
    return self.heavy_run.decide_small(with_changes({"cores": 16, **changes}), held).slots

  def test_two_at_a_time_held_by_the_memory_rows_and_the_cpu_pressure(self):
    self.assertEqual((self.heavy_run.SMALL_AT_ONCE, self.heavy_run.SMALL_SECONDS), (2, 120))
    self.assertEqual(self.most(), 2)
    self.assertEqual(self.most(io_pressure=100.0, clusters=9), 2)
    self.assertEqual([self.most(cpu_pressure=each) for each in (19.9, 20.0, 39.9, 40.0, None)], [2, 1, 1, 0, 1])
    self.assertEqual((self.most(memory_available=24.9), self.most(memory_pressure=10.0), self.most(memory_available=None)), (1, 1, 1))
    self.assertEqual((self.most(memory_available=9.9), self.most(memory_pressure=30.0), self.most(memory_full_pressure=5.0)), (0, 0, 0))

  def test_the_long_ones_past_the_slots_take_the_places_of_the_short_ones(self):
    self.assertEqual([self.most(held) for held in (0, 3, 4, 5, 6, 9)], [2, 2, 2, 1, 0, 0])

  def test_a_small_command_counts_after_2_minutes_unless_a_run_inside_it_does(self):
    small = {1: {"pid": 10, "since": 880.0, "class": "small"}, 2: {"pid": 20, "since": 880.1, "class": "small"}, 3: None}
    self.assertEqual(self.heavy_run.long_small(small, {}, [], 1000.0), {1})
    suite = {"class": "suite", "inside": 10}
    self.assertEqual(self.heavy_run.long_small(small, {1: suite}, [], 1000.0), set(), "its suite holds a slot")
    self.assertEqual(self.heavy_run.long_small(small, {1: None}, [suite], 1000.0), set(), "its suite waits for one")
    self.assertEqual(self.heavy_run.long_small(small, {}, [{"class": "small", "inside": 10}], 1000.0), {1})


class CancelRace(unittest.TestCase):
  """A cancel and a grant are decided under one gate: a cancel that says it cancelled is never followed by the run
  taking a slot, and one that comes right after the grant is refused. The script runs here as a module, in a state
  folder of its own, with a cancel placed right before a chosen taking of the gate."""

  def setUp(self):
    self.heavy_run = load()
    state = tempfile.TemporaryDirectory()
    self.addCleanup(state.cleanup)
    folder = pathlib.Path(state.name) / "heavy-run"
    folder.mkdir()
    for patch in (
      unittest.mock.patch.multiple(self.heavy_run, STATE=folder, LAST_GRANT=folder / "last-grant", CEILING=folder / "cluster-ceiling.json", EVENTS=folder / "events.jsonl"),
      unittest.mock.patch.dict(os.environ),
    ):
      patch.start()
      self.addCleanup(patch.stop)
    os.environ.pop("AGENT_NAME", None)
    # The one slot of 4 cores, held by this process
    self.holder = self.heavy_run.try_lock(self.heavy_run.slot_file(1))
    self.holder.write(json.dumps({"pid": os.getpid(), "command": "sleep 30", "class": "suite", "since": time.time()}))
    self.holder.flush()
    self.addCleanup(self.holder.close)
    self.record = {"pid": os.getpid(), "holder": None, "command": "touch ran", "cwd": "/work", "class": "suite", "reserve": 2.0}

  def wait_for_slot(self, before_gate, max_wait=5):
    """wait_for_slot with `before_gate(count)` called right before each taking of the gate, its stderr kept."""
    gate, count = self.heavy_run.gate, [0]

    @contextlib.contextmanager
    def counted():
      count[0] += 1
      before_gate(count[0])
      with gate():
        yield

    self.said = io.StringIO()
    with unittest.mock.patch.object(self.heavy_run, "gate", counted), contextlib.redirect_stderr(self.said):
      return self.heavy_run.wait_for_slot(with_changes({"cores": 4}), self.record, max_wait, 0.05, 0)

  def cancel(self, entry):
    output, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
      return self.heavy_run.cancel(entry), output.getvalue(), errors.getvalue()

  def test_a_cancel_between_two_readings_of_a_run_whose_slot_frees_is_never_followed_by_its_grant(self):
    cancels = []

    def before_gate(count):
      # The first gate is the reading that puts the run in line, and each later one a reading in line. Before the
      # fourth, the cancel, and the slot frees: with the cancel read under one gate and the slot taken under the
      # next (two gates a reading, as 914a369 did), the fourth is the one that takes the slot, right after the one
      # that read no cancel
      if count == 4:
        cancels.append(self.cancel(1))
        self.holder.close()

    slot = self.wait_for_slot(before_gate)
    self.assertEqual([(code, errors) for code, _, errors in cancels], [(0, "")])
    self.assertRegex(cancels[0][1], r"^Cancelled entry 1: ")
    self.assertEqual(slot, self.heavy_run.CANCELLED, "the cancel said it cancelled, and the run took a slot or stayed in line")
    self.assertRegex(self.said.getvalue().splitlines()[-1], r"^heavy-run: cancelled from a terminal with no agent name after waiting \d+s \(entry 1\); the command did not run$")
    self.assertEqual(list(self.heavy_run.STATE.glob("queue-*.lock")), [])

  def test_a_cancel_right_after_the_grant_is_refused_and_the_run_keeps_its_slot(self):
    def before_gate(count):
      if count == 3:
        self.holder.close()

    number, handle, _ = self.wait_for_slot(before_gate)
    self.addCleanup(handle.close)
    code, output, errors = self.cancel(1)
    self.assertEqual((code, output, errors), (1, "", "heavy-run: entry 1 already holds slot 1 (touch ran): it keeps running\n"))
    self.assertEqual(number, 1)
    self.assertEqual(json.loads(self.heavy_run.slot_file(1).read_text())["entry"], 1)
    self.assertIsNone(self.heavy_run.try_lock(self.heavy_run.slot_file(1)), "the run lost its slot")


class Learning(unittest.TestCase):
  """The cluster ceiling: what a scene's run says about the clusters the machine holds (judge), and the ceiling that
  follows (learn). Both pure: the tests give them the run and the state and check the outcome."""

  @classmethod
  def setUpClass(cls):
    cls.heavy_run = load()

  def judge(self, code=0, oom_kills=0, pause=None, clusters=3, ceiling=3, contained=0, held=None, usual=None):
    return self.heavy_run.judge(code, oom_kills, pause, clusters, ceiling, contained, held, usual)

  def test_the_bounds(self):
    self.assertEqual((self.heavy_run.CLUSTERS_START, self.heavy_run.CLUSTERS_MAX, self.heavy_run.CLIMB_RUNS, self.heavy_run.CLIMB_HOURS), (3, 5, 3, 6))

  def test_an_oom_kill_or_a_memory_pause_during_the_run_is_an_overload_whatever_the_exit(self):
    self.assertEqual(self.judge(code=2, oom_kills=1), ("overload", "1 OOM kill (the kernel's or systemd-oomd's) while 3 clusters ran"))
    self.assertEqual(self.judge(code=0, oom_kills=2).kind, "overload")
    self.assertEqual(self.judge(code=1, pause="memory full pressure 8.0% (5% or more: pause)"),
                     ("overload", "memory full pressure 8.0% (5% or more: pause) while 3 clusters ran"))

  def test_a_failure_with_no_sign_of_memory_overload_is_an_ordinary_one(self):
    self.assertEqual(self.judge(code=1), ("failed", "exit 1 with no OOM kill and no memory pause: an ordinary failure"))
    self.assertEqual(self.judge(code=137).kind, "failed", "a SIGKILL alone may be anyone's")

  def test_a_container_s_own_memory_limit_oom_is_not_an_overload_and_its_cause_says_so(self):
    self.assertEqual(self.judge(code=1, contained=2),
                     ("failed", "exit 1 with 2 container OOM kills (a cgroup at its own memory.max) and no machine OOM kill nor memory pause: an ordinary failure"))
    self.assertEqual(self.judge(code=0, contained=1, clusters=3, ceiling=3),
                     ("clean", "exit 0 with 3 clusters, at the ceiling of 3, 1 container OOM kill (a cgroup at its own memory.max)"))
    self.assertEqual(self.judge(code=1, contained=1, pause="memory full pressure 8.0% (5% or more: pause)").kind, "overload",
                     "a container OOM with the machine at its pause is an overload all the same")

  def test_a_run_at_the_ceiling_is_clean_and_one_under_it_says_nothing(self):
    self.assertEqual(self.judge(clusters=3, ceiling=3), ("clean", "exit 0 with 3 clusters, at the ceiling of 3"))
    self.assertEqual(self.judge(clusters=2, ceiling=3), ("below", "exit 0 with 2 clusters, under the ceiling of 3"))
    self.assertEqual(self.judge(clusters=None, ceiling=3).kind, "below", "an unknown count never climbs")

  def test_the_duration_bounds(self):
    self.assertEqual((self.heavy_run.SCENE_BUDGET, self.heavy_run.SLOW_FACTOR, self.heavy_run.SLOW_RUNS), (5400, 2.0, 5))

  def test_a_scene_past_the_budget_at_the_ceiling_is_an_overload_whatever_the_exit(self):
    self.assertEqual(self.judge(held=6000, usual=1800),
                     ("overload", "ran 1h40m, past the budget of 1h30m for a scene whose runs alone take 30m0s, while 3 clusters ran"))
    self.assertEqual(self.judge(code=1, held=5400, usual=1800).kind, "overload")

  def test_the_budget_spares_a_scene_with_no_usual_duration_and_one_under_the_ceiling(self):
    self.assertEqual(self.judge(held=14913, usual=None).kind, "clean", "a gameday's command line is its own: no usual duration")
    self.assertEqual(self.judge(held=6000, usual=1800, clusters=2, ceiling=3).kind, "below")
    self.assertEqual(self.judge(code=1, held=6000, usual=None).kind, "failed")

  def test_a_clean_run_at_the_ceiling_twice_its_usual_duration_is_slow(self):
    self.assertEqual(self.judge(held=3700, usual=1800),
                     ("slow", "exit 0 with 3 clusters in 1h1m, 2x or more the 30m0s of its runs alone: the climb waits"))
    self.assertEqual(self.judge(held=3500, usual=1800).kind, "clean")
    self.assertEqual(self.judge(held=3700, usual=1800, clusters=2).kind, "below", "under the ceiling a slow run says nothing either")

  def test_the_usual_duration_is_the_median_of_enough_runs_alone(self):
    usual = self.heavy_run.usual
    self.assertIsNone(usual([1700, 1800, 1750, 1720]))
    self.assertEqual(usual([1700, 1800, 1750, 1720, 3000]), 1750)
    self.assertEqual(usual([1700, 1800, 1750, 1720, 3000, 1710]), 1735)

  def test_a_slow_run_never_climbs_and_clears_its_clusters_count(self):
    state = self.state(3, clean=2, changed_at=0.0, failures={"3": 2})
    self.assertEqual(self.learn(state, "slow", clusters=3), (self.state(3, clean=2, changed_at=0.0), None))

  def state(self, ceiling=3, clean=0, lowered_at=None, failures=None, banned=None, changed_at=None):
    return {"ceiling": ceiling, "clean": clean, "lowered_at": lowered_at, "changed_at": changed_at, "failures": failures or {}, "banned": banned or {}}

  def learn(self, state, kind, clusters=3, now=100000.0, granted=None):
    return self.heavy_run.learn(state, kind, clusters, now, now - 60 if granted is None else granted)

  def test_an_overload_lowers_the_ceiling_one_step(self):
    self.assertEqual(self.learn(self.state(4, clean=2), "overload", clusters=4),
                     (self.state(3, lowered_at=100000.0, changed_at=100000.0, failures={"4": 1}), (4, 3)))
    for clusters in (1, 2, 5, None):
      with self.subTest(clusters=clusters):
        self.assertEqual(self.learn(self.state(4), "overload", clusters=clusters)[1], (4, 3), "fewer clusters than the ceiling, more, or unknown: one step")

  def test_one_incident_lowers_once_however_many_scenes_saw_it(self):
    # Three scenes ran through the same OOM kill: the first to end lowers, the two granted before that lowering do not
    state, change = self.learn(self.state(3), "overload", clusters=3, now=1000.0, granted=100.0)
    self.assertEqual((state["ceiling"], change), (2, (3, 2)))
    for granted in (200.0, 999.0):
      with self.subTest(granted=granted):
        again, change = self.learn(state, "overload", clusters=3, now=1010.0, granted=granted)
        self.assertEqual((again, change), (state, None))
    self.assertEqual(self.learn(state, "overload", clusters=2, now=2000.0, granted=1500.0)[1], (2, 1), "a scene granted after the lowering: a new incident")

  def test_the_ceiling_never_goes_under_one(self):
    self.assertEqual(self.learn(self.state(2), "overload", clusters=1)[1], (2, 1))
    state, change = self.learn(self.state(1), "overload", clusters=1)
    self.assertEqual((state["ceiling"], change), (1, None))
    self.assertEqual(state["lowered_at"], 100000.0, "the wait to climb starts again")

  def test_clean_runs_at_the_ceiling_climb_one_step_6_hours_after_the_last_change(self):
    hours = 3600
    state = self.state(2, lowered_at=100000.0, changed_at=100000.0)
    for _ in range(3):
      state, change = self.learn(state, "clean", clusters=2, now=100000.0 + 5 * hours)
      self.assertIsNone(change, "within 6 hours of the lowering")
    self.assertEqual(state["clean"], 3)
    climb = 100000.0 + 6 * hours
    state, change = self.learn(state, "clean", clusters=2, now=climb)
    self.assertEqual((state, change), (self.state(3, lowered_at=100000.0, changed_at=climb), (2, 3)))
    for _ in range(3):
      state, change = self.learn(state, "clean", clusters=3, now=climb + 5 * hours)
      self.assertIsNone(change, "within 6 hours of the climb")
    self.assertEqual(self.learn(state, "clean", clusters=3, now=climb + 6 * hours)[1], (3, 4))

  def test_a_ceiling_never_lowered_climbs_once_then_waits(self):
    state = self.state(3)
    for _ in range(2):
      state, _ = self.learn(state, "clean", clusters=3)
    state, change = self.learn(state, "clean", clusters=3)
    self.assertEqual(change, (3, 4))
    for _ in range(4):
      state, change = self.learn(state, "clean", clusters=4)
      self.assertIsNone(change)

  def test_the_ceiling_never_goes_above_the_maximum(self):
    state, change = self.learn(self.state(5, clean=2), "clean", clusters=5)
    self.assertEqual((state["ceiling"], change), (5, None))

  def test_an_ordinary_failure_or_a_run_under_the_ceiling_changes_nothing(self):
    for kind in ("failed", "below"):
      with self.subTest(kind=kind):
        self.assertEqual(self.learn(self.state(3, clean=1), kind, clusters=None), (self.state(3, clean=1), None))

  def test_a_state_it_cannot_read_starts_from_one_and_a_missing_one_from_three(self):
    self.assertEqual(self.heavy_run.ceiling_state(None)["ceiling"], 3)
    for broken in ("not json", "[]", '{"ceiling": "x"}', '{"ceiling": 0}', '{"ceiling": true}'):
      with self.subTest(broken=broken):
        self.assertEqual(self.heavy_run.ceiling_state(broken), self.state(1))
    self.assertEqual(self.heavy_run.ceiling_state('{"ceiling": 9, "clean": 1}'), self.state(5, clean=1), "held to the bounds; an older file has no failures nor bans")
    self.assertEqual(self.heavy_run.ceiling_state('{"ceiling": 2, "clean": 0, "lowered_at": 50.0}'), self.state(2, lowered_at=50.0, changed_at=50.0), "an older file: the last change is the last lowering")
    self.assertEqual(
      self.heavy_run.ceiling_state('{"ceiling": 3, "clean": 0, "failures": {"4": 2, "x": 1, "5": -1}, "banned": {"4": 10.0, "1": 5.0, "9": 3.0, "5": "x"}}'),
      self.state(3, failures={"4": 2}, banned={"4": 10.0}), "only counts and times of values from 2 to 5",
    )

  def test_three_overloads_in_a_row_at_a_value_ban_it(self):
    state, change = self.learn(self.state(4), "overload", clusters=4)
    self.assertEqual((state["ceiling"], state["failures"], state["banned"], change), (3, {"4": 1}, {}, (4, 3)))
    state = {**state, "ceiling": 4}  # climbed back to 4
    state, _ = self.learn(state, "overload", clusters=4, now=200000.0, granted=150000.0)
    self.assertEqual(state["failures"], {"4": 2})
    state = {**state, "ceiling": 4}
    state, change = self.learn(state, "overload", clusters=4, now=300000.0, granted=250000.0)
    self.assertEqual((state["ceiling"], state["failures"], state["banned"], change), (3, {}, {"4": 300000.0}, (4, 3)))
    self.assertEqual(self.heavy_run.banned_from(state), 4)
    self.assertIsNone(self.heavy_run.banned_from(self.state(3)))

  def test_one_cluster_is_never_banned(self):
    state = self.state(1, failures={"1": 2})
    state, _ = self.learn(state, "overload", clusters=1)
    self.assertEqual((state["ceiling"], state["banned"]), (1, {}))

  def test_a_run_with_no_overload_at_a_value_clears_its_failures_and_an_ordinary_failure_does_not(self):
    self.assertEqual(self.learn(self.state(4, failures={"4": 2, "5": 1}), "clean", clusters=4)[0]["failures"], {"5": 1})
    self.assertEqual(self.learn(self.state(5, failures={"4": 2}), "below", clusters=4)[0]["failures"], {})
    self.assertEqual(self.learn(self.state(4, failures={"4": 2}), "failed", clusters=4)[0]["failures"], {"4": 2})

  def test_the_ceiling_never_climbs_to_a_banned_value(self):
    state, change = self.learn(self.state(3, clean=2, banned={"4": 1.0}), "clean", clusters=3)
    self.assertEqual((state["ceiling"], state["clean"], change), (3, 3, None))
    self.assertEqual(self.learn(self.state(3, clean=2, banned={"5": 1.0}), "clean", clusters=3)[1], (3, 4), "a ban above the next step")

  def test_unban_takes_a_value_off_and_its_failures(self):
    state = self.state(3, failures={"4": 1}, banned={"4": 1.0, "5": 2.0})
    self.assertEqual(self.heavy_run.unban(state, 4), self.state(3, banned={"5": 2.0}))

  def watch(self, samples, kills, granted_clusters=0):
    """A Watch whose readings and OOM kills come from these lists, one item per sample, the first at its start."""
    samples, kills = list(samples), list(kills)
    patches = [
      unittest.mock.patch.object(self.heavy_run, "readings", lambda given, names=None: with_changes(samples.pop(0))),
      unittest.mock.patch.object(self.heavy_run, "oom_kills", lambda: kills.pop(0)),
      unittest.mock.patch.object(self.heavy_run, "oomd_kills", lambda since: 0),
    ]
    for patch in patches:
      patch.start()
      self.addCleanup(patch.stop)
    return self.heavy_run.Watch({}, {"clusters": granted_clusters})

  def test_the_overload_is_blamed_on_the_clusters_when_it_showed(self):
    # Three clusters for a while, then one: the OOM kill came with one, so it counts against one, not three
    watch = self.watch([{"clusters": 3}, {"clusters": 1}, {"clusters": 1}], [0, 0, 0, 1, 1], granted_clusters=2)
    watch.sample()
    watch.sample()
    watch.sample()
    self.assertEqual((watch.clusters, watch.overloaded), (3, 1))
    self.assertEqual(watch.kills(), 1)

  def test_an_overload_at_the_end_counts_the_clusters_of_the_sample_before_its_own_cluster_went(self):
    watch = self.watch([{"clusters": 3}, {"clusters": 2, "memory_full_pressure": 8.0}], [0, 0, 0])
    watch.sample()
    watch.sample()
    self.assertEqual((watch.overloaded, watch.pause), (3, "memory full pressure 8.0% (5% or more: pause)"))

  def test_kills_it_cannot_count_are_unknown(self):
    self.assertIsNone(self.watch([], [None, 3]).kills())
    self.assertIsNone(self.watch([], [0, None]).kills())

  def test_a_memory_pause_is_the_first_memory_reading_that_pauses(self):
    calm = with_changes({})
    self.assertIsNone(self.heavy_run.memory_pause(calm))
    self.assertEqual(self.heavy_run.memory_pause(with_changes({"memory_full_pressure": 8.0})), "memory full pressure 8.0% (5% or more: pause)")
    self.assertEqual(self.heavy_run.memory_pause(with_changes({"memory_available": 9.0})), "memory available 9.0% (under 10%: pause)")
    self.assertIsNone(self.heavy_run.memory_pause(with_changes({"memory_pressure": None, "cpu_pressure": 99.0})), "unknown or not memory: no pause")


class Signals(unittest.TestCase):
  def test_a_signal_that_arrives_while_the_command_starts_is_passed_on_to_it(self):
    heavy_run = load()
    passed_on, missed = [], []

    class Child:
      def send_signal(self, received):
        passed_on.append(received)

      def wait(self):
        return 0

    def popen(command, **options):
      os.kill(os.getpid(), signal.SIGTERM)  # after the command was asked for, before run has its child
      return Child()

    handled = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    before = {signum: signal.getsignal(signum) for signum in handled}
    self.addCleanup(lambda: [signal.signal(signum, handler) for signum, handler in before.items()])
    # In place of the default, which would end this test run when run is not yet handling the signal
    signal.signal(signal.SIGTERM, lambda received, frame: missed.append(received))
    with unittest.mock.patch.object(heavy_run.subprocess, "Popen", popen):
      code = heavy_run.run(["true"])
    self.assertEqual((code, passed_on, missed), (0, [signal.SIGTERM], []))


class Runs(unittest.TestCase):
  def setUp(self):
    state = tempfile.TemporaryDirectory()
    work = tempfile.TemporaryDirectory()
    self.addCleanup(state.cleanup)
    self.addCleanup(work.cleanup)
    self.state = pathlib.Path(state.name)
    self.work = pathlib.Path(work.name)
    # Outside any slot and with no session name, whatever runs these tests
    self.environment = {name: value for name, value in os.environ.items() if name not in ("HEAVY_RUN_SLOT", "HEAVY_RUN_SMALL", "HEAVY_RUN_DEPTH", "AGENT_NAME", "AGENT_NAME_STATE_DIR", "TMUX", "TMUX_PANE")}
    self.environment.update(XDG_STATE_HOME=state.name, HOME=state.name)
    # Nereus's end-to-end tests' reservations, never the real ones of whoever runs these tests (getnereus/nereus#2640)
    self.environment["HEAVY_RUN_RESERVATIONS"] = str(self.work / "reservations")
    # No unit in the user's systemd, except in the tests about it (Scopes)
    self.environment["HEAVY_RUN_SCOPE"] = "off"

  def readings(self, **changes):
    arguments = []
    for name, value in with_changes(changes).items():
      if value is OMIT:
        continue
      text = "unknown" if value is None else "yes" if value is True else "no" if value is False else str(value)
      arguments += ["--reading", f"{name}={text}"]
    return arguments

  def settle(self, seconds):
    """No settle time unless the test is about it; None leaves the script's own."""
    return [] if seconds is None else ["--settle", str(seconds)]

  def heavy_run(self, *arguments, environment=None, settle=0, small=False, **changes):
    if "--" in arguments and not small and not any(re.search(r"\bmake\b|test/", argument) for argument in arguments):
      at = arguments.index("--") + 1
      arguments = (*arguments[:at], *AS_SUITE, *arguments[at:]) if arguments[at:] else arguments
    return subprocess.run(
      [SCRIPT, *self.readings(**changes), *self.settle(settle), *arguments],
      capture_output=True, text=True, cwd=self.work, env={**self.environment, **(environment or {})}, timeout=30,
    )

  def row(self, status, label):
    """A reading's row of --status: its label, its value, its rule and its mark, whatever the columns' widths."""
    for line in status.splitlines():
      cells = re.split(r"\s{2,}", line.strip())
      if cells[0] == label:
        return cells
    self.fail(f"--status has no row for {label}")

  def started(self, process, mark="started"):
    for _ in range(100):
      if (self.work / mark).exists():
        return process
      time.sleep(0.05)
    self.fail(f"the holder did not get to {mark}")

  def holder(self, script, environment=None, settle=0, name=(), small=False, **changes):
    """A heavy-run in the background, in its own process group, whose command has started. The name is the command's
    $0, which gives it a class: test/scene-<x> is a scene."""
    process = subprocess.Popen(
      [SCRIPT, *self.readings(**changes), *self.settle(settle), "--", *(() if small or name else AS_SUITE), "sh", "-c", f"touch started; {script}", *name],
      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.work,
      env={**self.environment, **(environment or {})}, start_new_session=True,
    )
    self.addCleanup(self.stop, process)
    return self.started(process)

  def stop(self, process):
    try:
      os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
      pass
    process.communicate()

  def in_window(self, name, *agents):
    """The environment of a tmux window with that name, while the agents hold their names."""
    names = self.state / "agent-names"
    names.mkdir(exist_ok=True)
    for agent in agents:
      (names / agent).write_text("session_id=0f3c9a1e\n")
    tools = self.work / "tools"
    tools.mkdir(exist_ok=True)
    tmux = tools / "tmux"
    tmux.write_text(f'#!/bin/sh\n[ "$*" = "display-message -p -t %7 #{{window_name}}" ] && echo "{name}"\n')
    tmux.chmod(0o755)
    return {"TMUX_PANE": "%7", "PATH": f"{tools}:{os.environ['PATH']}"}

  def recorded_holder(self, environment):
    self.assertEqual(self.heavy_run("--", "true", environment=environment).returncode, 0)
    events = (self.state / "heavy-run" / "events.jsonl").read_text().splitlines()
    return next(event for event in map(json.loads, reversed(events)) if event["event"] == "release")["holder"]

  def test_a_run_with_no_agent_name_is_the_agents_whose_name_starts_its_tmux_window(self):
    self.assertEqual(self.recorded_holder(self.in_window("ellie-merge-queue", "ellie", "wanda")), "ellie")
    self.assertEqual(self.recorded_holder(self.in_window("ellie", "ellie")), "ellie")
    # ploto-2 is an agent of its own, not a window of ploto
    self.assertEqual(self.recorded_holder(self.in_window("ploto-2-checks", "ploto", "ploto-2")), "ploto-2")

  def test_a_window_no_agent_in_session_names_leaves_the_run_with_no_holder(self):
    self.assertIsNone(self.recorded_holder(self.in_window("ellies-notes", "ellie")))
    self.assertIsNone(self.recorded_holder(self.in_window("bash", "ellie")))
    self.assertIsNone(self.recorded_holder({**self.in_window("ellie-checks", "ellie"), "TMUX_PANE": "%8"}))

  def test_agent_name_wins_over_the_window(self):
    self.assertEqual(self.recorded_holder({**self.in_window("ellie-checks", "ellie"), "AGENT_NAME": "tester"}), "tester")

  def test_a_free_slot_runs_the_command_at_once_and_passes_its_exit_code(self):
    result = self.heavy_run("--", "sh", "-c", "echo ran; exit 7")
    self.assertEqual((result.returncode, result.stdout, result.stderr), (7, "ran\n", ""))

  def test_the_command_takes_its_own_options_without_a_separator(self):
    result = self.heavy_run("sh", "-c", "echo $0 $1", "--status", "--reading")
    self.assertEqual((result.returncode, result.stdout), (0, "--status --reading\n"))

  def test_a_command_that_does_not_exist_exits_127_and_frees_its_slot(self):
    result = self.heavy_run("no-such-command-of-heavy-run")
    self.assertEqual(result.returncode, 127)
    self.assertIn("heavy-run: no-such-command-of-heavy-run:", result.stderr)
    self.assertIn("Slots: 2 now, 0 held", self.heavy_run("--status").stdout)

  def test_a_held_slot_makes_the_next_run_wait_and_say_why_in_one_line(self):
    self.holder("sleep 2; touch ended", cores=4)
    result = self.heavy_run("--poll", "0.1", "--", "sh", "-c", "test -e ended && echo after", cores=4)
    self.assertEqual((result.returncode, result.stdout), (0, "after\n"), "it ran before the holder ended")
    waiting, running = result.stderr.splitlines()
    self.assertRegex(
      waiting,
      r"^heavy-run: waiting: 1 of 1 slot held by pid \d+ \(env 'RUN=make deck-test' sh -c 'touch started; sleep 2; touch ended', \d+s\); "
      r"1 slot because cores 4 \(base 1\)$",
    )
    self.assertRegex(running, r"^heavy-run: running in slot 1 after \d+s$")

  def test_two_slots_let_two_runs_overlap(self):
    # With no settle time: the two tests below are its negative controls
    self.holder("sleep 5; touch ended")
    result = self.heavy_run("--", "sh", "-c", "test -e ended || echo during")
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "during\n", ""))

  def test_two_runs_started_together_the_second_waits_for_the_settle_time_and_says_why(self):
    # The negative control of the run above: the same holder and the same calm readings, and a settle time. The
    # second run waits though a slot is free, says why, and starts once the settle time has passed, the holder
    # still running.
    self.holder("sleep 8; touch ended")
    status = self.heavy_run("--status", settle=3).stdout
    self.assertEqual(status.splitlines()[0], "Slots: 2 now, 1 held")
    last_grant = self.row(status, "last grant")
    self.assertRegex(last_grant.pop(1), r"^[012]s ago$")
    self.assertEqual(last_grant, ["last grant", "under 3s ago, with a slot held: no new slot", "<- decides"])
    began = time.monotonic()
    result = self.heavy_run("--poll", "0.2", "--", "sh", "-c", "test -e ended || echo during", settle=3)
    self.assertEqual((result.returncode, result.stdout), (0, "during\n"), "it waited for the holder to end")
    self.assertGreater(time.monotonic() - began, 1.0, "it did not wait")
    waiting, running = result.stderr.splitlines()
    self.assertRegex(
      waiting,
      r"^heavy-run: waiting: 1 of 2 slots held by pid \d+ \(env 'RUN=make deck-test' sh -c 'touch started; sleep 8; touch ended', \d+s\); "
      r"no new slot because last grant [012]s ago \(under 3s ago, with a slot held: no new slot\)$",
    )
    self.assertRegex(running, r"^heavy-run: running in slot 2 after [123]s$")

  def test_a_run_on_an_idle_machine_never_waits_for_the_settle_time(self):
    first = self.heavy_run("--", "echo", "first", settle=None)
    began = time.monotonic()
    second = self.heavy_run("--", "echo", "second", settle=None)  # right after a grant, and no slot is held
    self.assertEqual((first.returncode, first.stdout, first.stderr), (0, "first\n", ""))
    self.assertEqual((second.returncode, second.stdout, second.stderr), (0, "second\n", ""))
    self.assertLess(time.monotonic() - began, 10)

  def last_grant(self):
    return self.state / "heavy-run" / "last-grant"

  def test_the_settle_time_counts_from_the_last_grant_kept_in_the_state_folder(self):
    self.holder("sleep 30", settle=None)
    self.assertLess(abs(float(self.last_grant().read_text()) - time.time()), 10, "the grant did not record its time")
    # 28 seconds after the last grant, the script's own 30 seconds leave a wait of about 2
    self.last_grant().write_text(f"{time.time() - 28}\n")
    began = time.monotonic()
    result = self.heavy_run("--poll", "0.2", "--", "echo", "settled", settle=None)
    self.assertEqual((result.returncode, result.stdout), (0, "settled\n"))
    self.assertGreater(time.monotonic() - began, 1.0, "it did not wait")
    self.assertRegex(result.stderr.splitlines()[0], r"no new slot because last grant 2[89]s ago \(under 30s ago, with a slot held: no new slot\)$")
    self.assertLess(abs(float(self.last_grant().read_text()) - time.time()), 10, "the new grant did not record its time")
    # 30 seconds after it, none: the next run starts at once
    self.last_grant().write_text(f"{time.time() - 30}\n")
    result = self.heavy_run("--", "echo", "at once", settle=None, cores=12)
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "at once\n", ""))

  def grant_of_the_holder(self, seconds_ago):
    slot = self.state / "heavy-run" / "slot-1.lock"
    slot.write_text(json.dumps({**json.loads(slot.read_text()), "since": time.time() - seconds_ago}))

  def test_a_run_that_has_ended_holds_no_one_back_and_the_newest_grant_still_held_counts(self):
    # The slot held was granted 100 seconds ago; a short run granted 5 seconds ago has ended. Nothing held is settling.
    self.holder("sleep 30", settle=None)
    self.grant_of_the_holder(100)
    self.last_grant().write_text(f"{time.time() - 5}\n")
    row = self.row(self.heavy_run("--status", settle=None).stdout, "last grant")
    self.assertRegex(row.pop(1), r"^1m4[01]s ago$")
    self.assertEqual(row, ["last grant", "30s ago or more: no limit"])
    result = self.heavy_run("--max-wait", "0", "--", "echo", "at once", settle=None)
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "at once\n", ""))
    # The negative control: the same last grant, of the run that still holds its slot
    self.grant_of_the_holder(5)
    self.last_grant().write_text(f"{time.time() - 5}\n")
    result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", settle=None)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertRegex(result.stderr.splitlines()[0], r"no new slot because last grant [56]s ago \(under 30s ago, with a slot held: no new slot\)$")
    # A held slot with no time on record: the last grant alone counts, as before
    self.grant_of_the_holder(100)
    slot = self.state / "heavy-run" / "slot-1.lock"
    slot.write_text(json.dumps({**json.loads(slot.read_text()), "since": "long ago"}))
    result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", settle=None)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertFalse((self.work / "ran").exists(), "the command ran")

  def test_an_unknown_last_grant_grants_no_new_slot_while_one_is_held(self):
    self.holder("sleep 30")
    self.last_grant().write_text("not a time\n")
    result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", settle=3)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertFalse((self.work / "ran").exists(), "the command ran")
    self.assertRegex(result.stderr.splitlines()[0], r"no new slot because last grant unknown \(unknown, with a slot held: no new slot\)$")
    self.assertEqual(self.row(self.heavy_run("--status", settle=3).stdout, "last grant"), ["last grant", "unknown", "unknown, with a slot held: no new slot", "<- decides"])

  def test_a_loaded_machine_lowers_the_two_slots_to_one(self):
    # The negative control of the two slots: the same holder, and a reading that lowers the number
    self.holder("sleep 2; touch ended")
    result = self.heavy_run("--poll", "0.1", "--", "sh", "-c", "test -e ended && echo after", cpu_pressure=59.8)
    self.assertEqual((result.returncode, result.stdout), (0, "after\n"))
    self.assertIn("1 slot because cpu pressure 59.8% (40% or more: at most 1)", result.stderr.splitlines()[0])

  def test_low_memory_pauses_and_max_wait_gives_up_without_running(self):
    result = self.heavy_run("--max-wait", "0.3", "--poll", "0.1", "--", "touch", "ran", memory_available=5.0)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertFalse((self.work / "ran").exists(), "the command ran")
    paused, gave_up = result.stderr.splitlines()
    self.assertEqual(paused, "heavy-run: paused: memory available 5.0% (under 10%: pause)")
    self.assertRegex(gave_up, r"^heavy-run: gave up after \d+s with no slot; the command did not run$")

  def test_max_wait_0_runs_now_or_not_at_all(self):
    self.holder("sleep 5", cores=4)
    result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", cores=4)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertFalse((self.work / "ran").exists())
    self.assertEqual(self.heavy_run("--max-wait", "0", "--", "sh", "-c", "exit 4").returncode, 4, "a free slot runs")

  def test_status_prints_the_slots_the_holder_and_each_reading_with_its_rule(self):
    holder = self.holder("sleep 5", environment={"AGENT_NAME": "tester"})
    result = self.heavy_run("--status", settle=None, cpu_pressure=59.8)
    self.assertEqual(result.returncode, 0)
    lines = result.stdout.splitlines()
    self.assertEqual(lines[0], "Slots: 1 now, 1 held")
    self.assertRegex(lines[1], rf"^  slot 1: tester, pid {holder.pid}, \d+s, env 'RUN=make deck-test' sh -c 'touch started; sleep 5' \({self.work}\), suite: 2\.0 GiB reserved for \d+m\d+s more$")
    self.assertEqual(lines[2:13], [
      "Readings:",
      "  cores                 8        base 2",
      "  memory available      60.0%    25% or more: no limit",
      "  cpu pressure          59.8%    40% or more: at most 1  <- decides",
      "  memory pressure       0.0%     under 10%: no limit",
      "  memory full pressure  0.0%     under 5%: no limit",
      "  io pressure           2.0%     under 40%: no limit",
      "  cluster ceiling       3        learned from the scenes' runs, 1 to 5",
      "  cluster limit         1        lowest of memory 3 (12.8 GiB over the floor at 4.0 GiB a cluster: 3 more than 0 running), cpu pressure 59.8% (40% or more: 0 running), ceiling 3, at least 1",
      "  clusters              0        not a scene: no limit",
      "  memory reserved       2.0 GiB  19.2 GiB available - 2.0 reserved - 0.5 for a small command = 16.7 GiB, the floor of 6.4 or more: no limit",
    ])
    # The one slot is held, so the readings decide the wait and the last grant's row has no mark
    self.assertRegex(lines[13], r"^  last grant            \ds ago   under 30s ago, with a slot held: no new slot$")
    self.assertEqual(len(lines), 14)

  def test_status_of_a_machine_that_never_ran_one_writes_nothing(self):
    result = self.heavy_run("--status", memory_pressure=45.0)
    self.assertEqual(result.stdout.splitlines()[0], "Slots: 0 now (paused), 0 held")
    self.assertFalse((self.state / "heavy-run").exists())

  # --- The events log: one JSON line per decision ---

  def events(self, pid=None):
    path = self.state / "heavy-run" / "events.jsonl"
    lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [line for line in lines if pid is None or line["pid"] == pid]

  def test_a_grant_and_a_release_are_recorded_with_the_decision_and_the_readings(self):
    result = self.heavy_run("--", "sh", "-c", "exit 3", environment={"AGENT_NAME": "tester"})
    self.assertEqual(result.returncode, 3)
    grant, released = self.events()
    expected = {"holder": "tester", "class": "suite", "command": "env 'RUN=make deck-test' sh -c 'exit 3'", "slots": 2,
                "rule": "cores 8 (base 2)", "readings": {**CALM, "scenes": 0}}
    for line, kind in ((grant, "grant"), (released, "release")):
      with self.subTest(event=kind):
        self.assertEqual(line["event"], kind)
        self.assertEqual({name: line[name] for name in expected}, expected)
        self.assertRegex(line["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertIsInstance(line["pid"], int)
        self.assertEqual(line["slot"], 1)
    self.assertEqual(grant["held"], 0)
    self.assertLess(grant["waited"], 1)
    self.assertEqual(released["exit"], 3)
    self.assertGreaterEqual(released["held_seconds"], 0)

  def test_a_wait_is_recorded_once_while_its_reason_holds_then_the_grant_says_how_long_it_waited(self):
    self.holder("sleep 2; touch ended", cores=4)
    result = self.heavy_run("--poll", "0.1", "--", "sh", "-c", "test -e ended", cores=4)
    self.assertEqual(result.returncode, 0)
    holder = self.events()[0]["pid"]
    waiter = [line for line in self.events() if line["pid"] != holder]
    self.assertEqual([line["event"] for line in waiter], ["wait", "grant", "release"], "a wait line per poll, or none")
    wait, grant, _ = waiter
    self.assertEqual((wait["slots"], wait["held"], wait["rule"]), (1, 1, "cores 4 (base 1)"))
    self.assertGreater(grant["waited"], 1.0)
    self.assertEqual(grant["slot"], 1)

  def test_a_wait_for_the_settle_time_names_the_last_grant_as_its_rule(self):
    self.holder("sleep 5")
    result = self.heavy_run("--max-wait", "0", "--", "true", settle=30)
    self.assertEqual(result.returncode, GAVE_UP)
    wait, gave_up = self.events()[-2:]
    self.assertEqual((wait["event"], wait["slots"], wait["held"]), ("wait", 2, 1))
    self.assertRegex(wait["rule"], r"^cores 8 \(base 2\); last grant [012]s ago \(under 30s ago, with a slot held: no new slot\)$")
    self.assertEqual(gave_up["event"], "timeout")

  def test_a_pause_and_a_timeout_are_recorded_and_nothing_ran(self):
    result = self.heavy_run("--max-wait", "0.3", "--poll", "0.1", "--", "touch", "ran", memory_available=5.0)
    self.assertEqual(result.returncode, GAVE_UP)
    paused, gave_up = self.events()
    self.assertEqual((paused["event"], paused["slots"], paused["rule"]), ("pause", 0, "memory available 5.0% (under 10%: pause)"))
    self.assertEqual((gave_up["event"], gave_up["slots"]), ("timeout", 0))
    self.assertGreaterEqual(gave_up["waited"], 0.3)

  def test_the_log_rotates_past_10_mib_keeping_one_generation(self):
    folder = self.state / "heavy-run"
    folder.mkdir()
    old = "x" * (10 * 1024 * 1024) + "\n"
    (folder / "events.jsonl").write_text(old)
    self.assertEqual(self.heavy_run("--", "true").returncode, 0)
    self.assertEqual((folder / "events.jsonl.1").read_text(), old)
    self.assertEqual([line["event"] for line in self.events()], ["grant", "release"])
    self.assertEqual(sorted(path.name for path in folder.glob("events*")), ["events.jsonl", "events.jsonl.1"])

  def test_history_prints_the_events_since_the_duration_given(self):
    self.heavy_run("--", "true", environment={"AGENT_NAME": "tester"})
    old = {**self.events()[0], "time": "2026-01-01T00:00:00+00:00", "holder": None, "pid": 4242, "slots": 1, "rule": "cpu pressure 59.8% (40% or more: at most 1)"}
    path = self.state / "heavy-run" / "events.jsonl"
    path.write_text(json.dumps(old) + "\n" + path.read_text() + "not json\n")
    every = self.heavy_run("--history").stdout.splitlines()
    self.assertEqual(re.split(r"\s{2,}", every[0]), ["TIME", "EVENT", "WHO", "CLASS", "SLOTS", "WAITED/HELD", "RULE"])
    self.assertEqual(len(every), 4, "the line that is not JSON is left out")
    self.assertEqual(re.split(r"\s{2,}", every[1])[1:], ["grant", "pid 4242", "suite", "1", "waited 0s", "cpu pressure 59.8% (40% or more: at most 1)"])
    recent = self.heavy_run("--history", "--since", "1h").stdout.splitlines()
    self.assertEqual(len(recent), 3)
    self.assertRegex(recent[1], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d  grant ")
    self.assertEqual(re.split(r"\s{2,}", recent[1])[1:6], ["grant", "tester", "suite", "2", "waited 0s"])
    self.assertEqual(re.split(r"\s{2,}", recent[2])[1:6], ["release", "tester", "suite", "2", "held 0s, exit 0"])

  def test_history_reads_the_rotated_generation_first(self):
    self.heavy_run("--", "true")
    folder = self.state / "heavy-run"
    (folder / "events.jsonl").rename(folder / "events.jsonl.1")
    self.heavy_run("--", "false")
    self.assertEqual([line.split()[2] for line in self.heavy_run("--history").stdout.splitlines()[1:]], ["grant", "release", "grant", "release"])

  def test_history_refuses_a_duration_it_cannot_read(self):
    result = self.heavy_run("--history", "--since", "soon")
    self.assertEqual(result.returncode, 2)
    self.assertIn("soon", result.stderr)

  def test_status_table_and_history_write_no_event(self):
    self.heavy_run("--", "true")
    path = self.state / "heavy-run" / "events.jsonl"
    before = path.read_bytes()
    for arguments in (("--status",), ("--table",), ("--history",), ("--status", "--", "make", "test")):
      with self.subTest(arguments=arguments):
        self.assertEqual(self.heavy_run(*arguments).returncode, 0)
        self.assertEqual(path.read_bytes(), before)

  def test_history_of_a_machine_that_never_ran_one_writes_nothing(self):
    result = self.heavy_run("--history")
    self.assertEqual((result.returncode, result.stdout.split()), (0, ["TIME", "EVENT", "WHO", "CLASS", "SLOTS", "WAITED/HELD", "RULE"]))
    self.assertFalse((self.state / "heavy-run").exists())

  def test_a_killed_holder_leaves_no_slot_taken(self):
    holder = self.holder("sleep 30")
    self.assertIn("Slots: 2 now, 1 held", self.heavy_run("--status").stdout)
    self.stop(holder)
    self.assertIn("Slots: 2 now, 0 held", self.heavy_run("--status").stdout)

  def test_a_signal_reaches_the_command_and_its_exit_code_comes_back(self):
    holder = self.holder("trap 'kill $!; echo stopped; exit 3' TERM; sleep 30 & touch trapped; wait")
    self.started(holder, "trapped")  # sent before the command's trap is in place, the signal would end the command
    os.kill(holder.pid, signal.SIGTERM)
    stdout, _ = holder.communicate(timeout=10)
    self.assertEqual((holder.returncode, stdout), (3, "stopped\n"))

  def grandchild(self, process):
    """The pid of the sleep the command left in the background, once it is written."""
    self.started(process, "grandchild")
    for _ in range(100):
      text = (self.work / "grandchild").read_text().strip()
      if text:
        return int(text)
      time.sleep(0.05)
    self.fail("the command did not write its grandchild's pid")

  def gone(self, pid, seconds=5):
    """Whether the process ends (or is only a zombie) within the seconds given."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
      try:
        state = pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
      except (OSError, IndexError):
        return True
      if state == "Z":
        return True
      time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)  # not left behind by the test
    return False

  def test_the_command_runs_in_a_process_group_of_its_own(self):
    holder = self.holder("sleep 30 & echo $! > grandchild; wait")
    grandchild = self.grandchild(holder)
    self.assertNotEqual(os.getpgid(grandchild), os.getpgid(holder.pid))
    self.assertEqual(os.getsid(grandchild), os.getpgid(grandchild), "the group leads a session of its own")

  def test_a_sigkill_of_heavy_run_leaves_no_grandchild_alive(self):
    holder = self.holder("sleep 300 & echo $! > grandchild; wait")
    grandchild = self.grandchild(holder)
    os.kill(holder.pid, signal.SIGKILL)  # heavy-run alone: no handler, no chance to pass anything on
    holder.communicate(timeout=10)
    self.assertTrue(self.gone(grandchild), "the grandchild outlived heavy-run's SIGKILL")

  def test_a_sigterm_of_heavy_run_reaches_the_whole_group(self):
    # The command's shell waits and does not pass the signal on: only a signal to the group reaches its sleep
    holder = self.holder("sleep 300 & echo $! > grandchild; wait")
    grandchild = self.grandchild(holder)
    os.kill(holder.pid, signal.SIGTERM)
    holder.communicate(timeout=10)
    self.assertEqual(holder.returncode, 128 + signal.SIGTERM)
    self.assertTrue(self.gone(grandchild), "the grandchild outlived heavy-run's SIGTERM")

  def test_the_group_s_leader_ends_its_group_when_heavy_run_dies(self):
    # The negative control of pdeathsig's reach: a command that ignores SIGTERM still ends, by the SIGKILL after the grace
    heavy_run = load()
    self.assertEqual(heavy_run.LEAD_GRACE, 30)
    holder = self.holder("trap '' TERM; sleep 300 & echo $! > grandchild; wait", environment={"HEAVY_RUN_LEAD_GRACE": "1"})
    grandchild = self.grandchild(holder)
    os.kill(holder.pid, signal.SIGKILL)
    holder.communicate(timeout=10)
    self.assertTrue(self.gone(grandchild, seconds=8), "a command that ignores SIGTERM outlived the grace")

  def test_with_no_user_manager_the_command_runs_and_the_release_says_why_it_had_no_scope(self):
    environment = {"HEAVY_RUN_SCOPE": "on", **self.fake_tool("systemctl", "echo 'Failed to connect to bus' >&2; exit 1")}
    result = self.heavy_run("--", "sh", "-c", "exit 3", environment=environment)
    self.assertEqual((result.returncode, result.stderr), (3, ""))
    release = json.loads((self.state / "heavy-run" / "events.jsonl").read_text().splitlines()[-1])
    self.assertEqual(release["event"], "release")
    self.assertTrue(release["scope"]["missing"])

  def test_inside_a_heavy_run_another_one_runs_at_once(self):
    # One slot, held by the outer run: without the mark the inner one would wait for its own parent
    result = self.heavy_run("--", str(SCRIPT), *self.readings(cores=4), "--max-wait", "0", "--", "echo", "inner", cores=4)
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "inner\n", ""))

  def test_a_script_that_runs_itself_through_heavy_run_is_refused_past_the_deepest_level(self):
    # 2026-12-30: 1857 processes and 24 GiB in 9 minutes. The script counts its own runs and stops at 15 by itself, so
    # this test never does that again when the refusal is missing.
    script = self.work / "again"
    for small in (True, False):
      with self.subTest(small=small):
        runs = self.work / f"runs-{small}"
        words = "" if small else "env 'RUN=make deck-test' "
        script.write_text(f'#!/bin/sh\necho run >> {runs}\n[ "$(wc -l < {runs})" -lt 15 ] || exit 0\nexec {SCRIPT} -- {words}{script}\n')
        script.chmod(0o755)
        result = self.heavy_run("--", str(script), small=small)
        self.assertEqual(result.returncode, TOO_DEEP, result.stderr)
        self.assertEqual(len(runs.read_text().splitlines()), 8)
        self.assertEqual(result.stderr.count("8 levels deep"), 1, result.stderr)

  def test_a_depth_that_is_no_number_never_stops_a_run(self):
    result = self.heavy_run("--", "echo", "ran", environment={"HEAVY_RUN_DEPTH": "x"})
    self.assertEqual((result.returncode, result.stdout), (0, "ran\n"))

  def test_an_unknown_reading_name_or_value_is_refused(self):
    for reading in ("cluster-banned=1", "cluster-ceiling=0", "cluster-ceiling=1.5", "cluster-memory=-1", "temperature=40", "cpu-pressure=high", "cpu-pressure=nan", "cpu-pressure=-1", "call=no", "load=1", "window-forecast=50", "cores=0", "cpu-pressure", "clusters=1.5", "clusters=-1"):
      with self.subTest(reading=reading):
        result = subprocess.run([SCRIPT, "--reading", reading, "--status"], capture_output=True, text=True, env=self.environment)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--reading", result.stderr)

  def test_no_command_is_refused(self):
    result = self.heavy_run()
    self.assertEqual(result.returncode, 2)
    self.assertIn("a command to run", result.stderr)

  # --- The readings it measures when they are not given ---

  def status_without(self, missing, environment=None):
    readings = [f"{name}={'yes' if value is True else 'no' if value is False else 'unknown' if value is None else value}" for name, value in CALM.items() if name != missing]
    arguments = [argument for reading in readings for argument in ("--reading", reading)]
    result = subprocess.run([SCRIPT, *arguments, "--status"], capture_output=True, text=True, env={**self.environment, **(environment or {})})
    self.assertEqual(result.returncode, 0)
    return result.stdout

  def fake_tool(self, name, script):
    bin_directory = self.work / "bin"
    bin_directory.mkdir(exist_ok=True)
    (bin_directory / name).write_text(f"#!/bin/sh\n{script}\n")
    (bin_directory / name).chmod(0o755)
    return {"PATH": f"{bin_directory}:{self.environment['PATH']}"}

  def fake_cgroups(self, usage):
    """A cgroup folder per container id, with memory.current and the inactive_file of memory.stat, in GiB."""
    root = self.work / "cgroup"
    for container, (current, inactive) in usage.items():
      scope = root / "system.slice" / f"docker-{container}.scope"
      scope.mkdir(parents=True)
      (scope / "memory.current").write_text(f"{int(current * 1024 ** 3)}\n")
      (scope / "memory.stat").write_text(f"anon 1\nfile 2\ninactive_file {int(inactive * 1024 ** 3)}\n")
    return {"HEAVY_RUN_CGROUP": str(root)}

  def test_the_clusters_are_the_running_k3d_scene_clusters_and_their_memory_is_their_containers(self):
    containers = "a1 nereus-scn-2855 server\na2 nereus-scn-2855 agent\na3 nereus-scn-2855 loadbalancer\nb1 nereus server\nc1 nereus-scn-2871 server\nr1  registry"
    environment = {**self.fake_tool("docker", f"printf '{containers}\\n'"),
                   **self.fake_cgroups({"a1": (2.5, 0.5), "a2": (1.5, 0.5), "a3": (0.25, 0.25), "b1": (9.0, 0.0), "c1": (3.0, 1.0)})}
    status = self.status_without_clusters(environment)
    self.assertEqual(self.row(status, "clusters")[:2], ["clusters", "2"])
    # (2.5 - 0.5) + (1.5 - 0.5) + 0 + (3.0 - 1.0) = 5 GiB over 2 clusters: 4 GiB a cluster counts
    self.assertIn("4.0 GiB a cluster: 3 more than 2 running", self.row(status, "cluster limit")[2])
    for script in ("exit 1", "exec sleep 30"):  # exec: the timeout ends the sleep itself
      with self.subTest(script=script):
        status = self.status_without_clusters(self.fake_tool("docker", script))
        self.assertEqual(self.row(status, "clusters")[:2], ["clusters", "unknown"])

  def fake_processes(self, processes):
    """A /proc with a stat file per pid, its start time the 22nd field (the command name holds a space and a parenthesis)."""
    root = self.work / "proc"
    for pid, start in processes.items():
      (root / str(pid)).mkdir(parents=True)
      (root / str(pid) / "stat").write_text(f"{pid} (sh (x) y) S 1 {' '.join(['0'] * 17)} {start} 0 0\n")
    return {"HEAVY_RUN_PROC": str(root)}

  def reserve(self, cluster, text):
    folder = self.work / "reservations"
    folder.mkdir(exist_ok=True)
    (folder / cluster).write_text(text)

  def orphans_environment(self):
    """Four scene clusters: 1 with no reservation, 2 of a live test, 3 of a pid gone, 4 of a pid the kernel gave to another process."""
    containers = "a1 nereus-scn-1 server\nb1 nereus-scn-2 server\nc1 nereus-scn-3 server\nd1 nereus-scn-4 server\nd2 nereus-scn-4 agent"
    self.reserve("nereus-scn-2", "200 777\n")
    self.reserve("nereus-scn-3", "300 888\n")
    self.reserve("nereus-scn-4", "400 999\n")
    return {**self.fake_tool("docker", f"printf '{containers}\\n'"), **self.fake_processes({200: 777, 400: 5}),
            **self.fake_cgroups({"a1": (2.0, 0.0), "b1": (2.0, 0.0), "c1": (9.0, 0.0), "d1": (9.0, 0.0), "d2": (9.0, 0.0)})}

  def test_a_cluster_whose_test_has_ended_is_an_orphan_and_never_counted(self):
    # getnereus/nereus#2640: a test killed with SIGKILL leaves its cluster; Nereus's next test deletes it, so heavy-run
    # never pauses a scene on it. Its reservation names the test's pid and start time.
    status = self.status_without_clusters(self.orphans_environment())
    self.assertEqual(self.row(status, "clusters")[:2], ["clusters", "2"])
    # (2.0 + 2.0) GiB over the 2 counted: the orphans' 27 GiB are left out of a cluster's average
    self.assertIn("4.0 GiB a cluster", self.row(status, "cluster limit")[2])

  def test_a_long_pause_on_clusters_names_them_and_the_orphans(self):
    environment = {**self.orphans_environment(), **self.fake_tool("make", "echo make $*"), "HEAVY_RUN_CLUSTER_NOTICE": "0"}
    self.reserve("nereus-scn-5", "200 777\n")
    containers = "a1 nereus-scn-1 server\nb1 nereus-scn-2 server\nc1 nereus-scn-3 server\ne1 nereus-scn-5 server"
    environment.update(self.fake_tool("docker", f"printf '{containers}\\n'"))
    environment.update(self.fake_cgroups({"e1": (2.0, 0.0)}))
    result = self.heavy_run("--max-wait", "0.5", "--poll", "0.1", "--", "make", "test-e2e-x", environment=environment,
                            clusters=OMIT, cluster_memory=OMIT, cluster_ceiling=3)
    self.assertEqual(result.returncode, GAVE_UP, result.stderr)
    self.assertIn(
      "heavy-run: paused on clusters for 0s: counting nereus-scn-1, nereus-scn-2, nereus-scn-5; not counted, their test has ended: "
      "nereus-scn-3 (the next end-to-end test deletes them); never delete a cluster you did not create: ask the owner",
      result.stderr.splitlines())

  def status_without_clusters(self, environment):
    readings = self.readings(clusters=OMIT, cluster_memory=OMIT)
    result = subprocess.run([SCRIPT, *readings, "--status", "--", "make", "test-e2e-x"], capture_output=True, text=True, env={**self.environment, **environment})
    self.assertEqual(result.returncode, 0, result.stderr)
    return result.stdout

  def test_a_large_cluster_memory_lowers_the_limit(self):
    containers = "a1 nereus-scn-1 server\nc1 nereus-scn-2 server"
    environment = {**self.fake_tool("docker", f"printf '{containers}\\n'"), **self.fake_cgroups({"a1": (7.0, 0.0), "c1": (5.0, 0.0)})}
    status = self.status_without_clusters(environment)
    # 6 GiB a cluster: 12.8 GiB over the floor fits 2 more, the ceiling 3 is lower
    self.assertIn("memory 4 (12.8 GiB over the floor at 6.0 GiB a cluster: 2 more than 2 running)", self.row(status, "cluster limit")[2])
    shutil.rmtree(self.work / "cgroup" / "system.slice" / "docker-c1.scope")
    status = self.status_without_clusters(environment)
    self.assertEqual(self.row(status, "clusters")[:2], ["clusters", "2"])
    self.assertEqual(self.row(status, "cluster limit")[1:3], ["2", "lowest of memory unknown with 2 running (2), ceiling 3"], "a cgroup it cannot read: no new cluster")

  def test_three_scene_clusters_refuse_a_scene_and_grant_make_checks(self):
    environment = self.fake_tool("make", "echo make $*")
    result = self.heavy_run("--max-wait", "0", "--", "make", "test-e2e-presentations", environment=environment, clusters=3)
    self.assertEqual((result.returncode, result.stdout), (GAVE_UP, ""))
    self.assertEqual(result.stderr.splitlines()[0], (
      "heavy-run: paused: cluster ceiling 3 (learned from the scenes' runs, 1 to 5), cluster limit 3 (lowest of memory 6 "
      "(12.8 GiB over the floor at 4.0 GiB a cluster: 3 more than 3 running), ceiling 3), clusters 3 (3 or more, a scene: pause)"
    ))
    result = self.heavy_run("--max-wait", "0", "--", "make", "checks", environment=environment, clusters=3)
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "make checks\n", ""))
    result = self.heavy_run("--max-wait", "0", "--", "make", "test-e2e-presentations", environment=environment, clusters=2)
    self.assertEqual((result.returncode, result.stdout), (0, "make test-e2e-presentations\n"), "two clusters let a scene run")

  def test_a_scene_granted_minutes_ago_holds_its_memory_for_the_next_scene_and_not_for_a_suite(self):
    environment = self.fake_tool("make", "echo make $*")
    self.holder("sleep 30", name=["test/e2e/first"])
    record = json.loads((self.state / "heavy-run" / "slot-1.lock").read_text())
    self.assertEqual((record["class"], record["reserve"]), ("scene", 4.0))
    # 40% of 32 GiB is 12.8: with the scene's 4.0 reserved, another scene leaves 4.8 GiB, under the floor of 6.4
    result = self.heavy_run("--max-wait", "0", "--", "make", "test-e2e-second", environment=environment, memory_available=40.0)
    self.assertEqual((result.returncode, result.stdout), (GAVE_UP, ""))
    self.assertRegex(result.stderr.splitlines()[0], (
      r"^heavy-run: waiting: 1 of 2 slots held by pid \d+ \(sh -c 'touch started; sleep 30' test/e2e/first, \d+s\); "
      r"no new slot because memory reserved 4\.0 GiB \(12\.8 GiB available - 4\.0 reserved - 4\.0 for a scene = 4\.8 GiB, "
      r"under the floor of 6\.4: no new slot\)$"
    ))
    result = self.heavy_run("--max-wait", "0", "--", "make", "deck-test", environment=environment, memory_available=40.0)
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "make deck-test\n", ""), "a suite leaves 6.8 GiB")
    # Ten minutes after its grant the scene's use shows in MemAvailable: its reservation no longer counts
    (self.state / "heavy-run" / "slot-1.lock").write_text(json.dumps({**record, "since": time.time() - 601}))
    result = self.heavy_run("--max-wait", "0", "--", "make", "test-e2e-second", environment=environment, memory_available=40.0)
    self.assertEqual((result.returncode, result.stdout), (0, "make test-e2e-second\n"))

  def test_status_shows_each_slot_s_reservation_and_the_rule_for_the_command_given(self):
    self.holder("sleep 30", name=["test/e2e/first"])
    status = self.heavy_run("--status", "--", "make", "test-e2e-second", memory_available=40.0).stdout
    self.assertRegex(status.splitlines()[1], r", scene: 4\.0 GiB reserved for 9m5\ds more$")
    self.assertEqual(self.row(status, "memory reserved"), [
      "memory reserved", "4.0 GiB", "12.8 GiB available - 4.0 reserved - 4.0 for a scene = 4.8 GiB, under the floor of 6.4: no new slot", "<- decides",
    ])
    status = self.heavy_run("--status", memory_available=40.0).stdout
    self.assertEqual(self.row(status, "memory reserved")[2], "12.8 GiB available - 4.0 reserved - 0.5 for a small command = 8.3 GiB, the floor of 6.4 or more: no limit")

  # --- The cluster ceiling, learned from the scenes' runs ---

  def ceiling_file(self):
    return self.state / "heavy-run" / "cluster-ceiling.json"

  def fake_proc(self, oom_kills=0, journal="", ooms=0):
    """A /proc with a vmstat (None: none), a journalctl that prints these lines for systemd-oomd and a cgroup tree whose
    system.slice counts these memory.max OOMs in its memory.events (None: no memory.events)."""
    proc = self.work / "proc"
    proc.mkdir(exist_ok=True)
    if oom_kills is not None:
      (proc / "vmstat").write_text(f"pgfault 1\noom_kill {oom_kills}\n")
    (self.work / "journal").write_text(journal)
    cgroup = self.work / "cgroup"
    for name in ("system.slice", "user.slice"):
      (cgroup / name).mkdir(parents=True, exist_ok=True)
    (cgroup / "user.slice" / "memory.events").write_text(self.memory_events(0))
    if ooms is not None:
      (cgroup / "system.slice" / "memory.events").write_text(self.memory_events(ooms))
    return {"HEAVY_RUN_PROC": str(proc), "HEAVY_RUN_CGROUP": str(cgroup), **self.fake_tool("journalctl", f"cat {self.work}/journal")}

  @staticmethod
  def memory_events(ooms):
    return f"low 0\nhigh 0\nmax 8200\noom {ooms}\noom_kill {ooms}\noom_group_kill 0\n"

  def test_a_container_s_own_memory_limit_oom_does_not_lower_the_ceiling(self):
    environment = self.fake_proc()
    # A pod at its memory.max inside the scene's cluster: the kernel's counter and the cgroup's oom move together
    events = self.memory_events(1).replace("\n", "\\n")
    result = self.scene(f"echo 'oom_kill 1' > {self.work}/proc/vmstat; printf '{events}' > {self.work}/cgroup/system.slice/memory.events; exit 1",
                        environment, clusters=2)
    self.assertEqual(result.returncode, 1)
    self.assertFalse(self.ceiling_file().exists())
    self.assertEqual(self.events()[-1]["outcome"], {
      "kind": "failed", "clusters": 3,
      "cause": "exit 1 with 1 container OOM kill (a cgroup at its own memory.max) and no machine OOM kill nor memory pause: an ordinary failure",
    })

  def test_an_oom_kill_with_no_cgroup_at_its_limit_is_the_machine_s_and_lowers_the_ceiling(self):
    environment = self.fake_proc()
    result = self.scene(f"echo 'oom_kill 2' > {self.work}/proc/vmstat; printf '{self.memory_events(1)}' > {self.work}/cgroup/system.slice/memory.events; exit 1",
                        environment, clusters=2)
    self.assertEqual(result.returncode, 1)
    self.assertEqual(self.events()[-2]["outcome"]["cause"], "1 OOM kill (the kernel's or systemd-oomd's) while 3 clusters ran")
    self.assertEqual(json.loads(self.ceiling_file().read_text())["ceiling"], 2)

  def test_cgroups_it_cannot_read_count_every_oom_kill_as_the_machine_s(self):
    result = self.scene(f"echo 'oom_kill 1' > {self.work}/proc/vmstat; exit 1", self.fake_proc(ooms=None), clusters=2)
    self.assertEqual(result.returncode, 1)
    self.assertEqual(json.loads(self.ceiling_file().read_text())["ceiling"], 2)

  def scene(self, script, environment=None, **changes):
    return self.heavy_run("--", "sh", "-c", script, "test/e2e/x", environment=environment, cluster_ceiling=OMIT, **changes)

  def test_a_scene_with_an_oom_kill_lowers_the_ceiling_records_why_and_the_next_scene_sees_it(self):
    environment = {**self.fake_proc(), "AGENT_NAME": "tester"}
    # The command itself moves the kernel's counter, as the OOM killer would while it runs
    result = self.scene(f"echo 'oom_kill 1' > {self.work}/proc/vmstat; exit 1", environment, clusters=2)
    self.assertEqual(result.returncode, 1)
    self.assertEqual(json.loads(self.ceiling_file().read_text())["ceiling"], 2)
    grant, released, ceiling = self.events()
    self.assertEqual((grant["event"], released["event"], ceiling["event"]), ("grant", "release", "ceiling"))
    cause = "1 OOM kill (the kernel's or systemd-oomd's) while 3 clusters ran"
    self.assertEqual(released["outcome"], {"kind": "overload", "cause": cause, "clusters": 3})
    self.assertEqual({name: ceiling[name] for name in ("from", "to", "cause", "exit", "class", "holder")},
                     {"from": 3, "to": 2, "cause": cause, "exit": 1, "class": "scene", "holder": "tester"})
    history = subprocess.run([SCRIPT, "--history"], capture_output=True, text=True, env=self.environment).stdout
    self.assertRegex(history.splitlines()[-1], r"ceiling\s+tester\s+scene\s+2\s+ceiling 3 -> 2\s+1 OOM kill \(the kernel's or systemd-oomd's\) while 3 clusters ran$")
    status = self.heavy_run("--status", "--", "make", "test-e2e-y", clusters=2, cluster_ceiling=OMIT).stdout
    self.assertEqual(self.row(status, "cluster ceiling")[:2], ["cluster ceiling", "2"])
    self.assertEqual(self.row(status, "clusters"), ["clusters", "2", "2 or more, a scene: pause", "<- decides"])

  def test_a_systemd_oomd_kill_is_an_overload(self):
    journal = "Killed /user.slice/user-1000.slice/app.slice/app-x.scope due to memory pressure for /user.slice being 72.10% > 60.00% for > 20s with reclaim activity\n"
    result = self.scene("exit 137", self.fake_proc(journal=journal), clusters=2)
    self.assertEqual(result.returncode, 137)
    self.assertEqual(self.events()[-2]["outcome"]["kind"], "overload")
    self.assertEqual((self.events()[-1]["event"], self.events()[-1]["to"]), ("ceiling", 2))

  def test_a_kill_count_it_cannot_read_teaches_nothing_and_the_release_says_so(self):
    result = self.scene("exit 0", self.fake_proc(oom_kills=None), clusters=2)
    self.assertEqual(result.returncode, 0)
    self.assertFalse(self.ceiling_file().exists())
    self.assertEqual(self.events()[-1]["outcome"], {"kind": "unknown", "cause": "the OOM kills could not be counted: nothing learned", "clusters": 3})

  def test_a_scene_granted_counts_as_a_cluster_before_its_cluster_shows(self):
    self.holder("sleep 30", name=["test/e2e/first"])
    # docker ps shows no cluster yet, the ceiling is 1: the scene in its slot is the one cluster allowed
    result = self.heavy_run("--max-wait", "0", "--", "sh", "-c", "touch ran", "test/e2e/second", clusters=0, cluster_ceiling=1)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertFalse((self.work / "ran").exists())
    self.assertRegex(result.stderr.splitlines()[0], r"clusters 0, 1 scenes held \(1 or more, a scene: pause\)$")
    status = self.heavy_run("--status", "--", "make", "test-e2e-third", clusters=0, cluster_ceiling=1).stdout
    self.assertEqual(self.row(status, "clusters")[:3], ["clusters", "0, 1 scenes held", "1 or more, a scene: pause"])

  def test_an_ordinary_failure_changes_nothing_and_its_release_says_why(self):
    result = self.scene("exit 1", self.fake_proc(), clusters=2)
    self.assertEqual(result.returncode, 1)
    self.assertFalse(self.ceiling_file().exists())
    self.assertEqual([line["event"] for line in self.events()], ["grant", "release"])
    self.assertEqual(self.events()[-1]["outcome"]["kind"], "failed")

  def test_clean_scenes_at_the_ceiling_climb_it_after_the_wait(self):
    self.ceiling_file().parent.mkdir()
    self.ceiling_file().write_text(json.dumps({"ceiling": 2, "clean": 2, "lowered_at": time.time() - 7 * 3600}))  # an older file: no changed_at
    self.assertEqual(self.scene("exit 0", self.fake_proc(), clusters=1).returncode, 0)
    self.assertEqual(json.loads(self.ceiling_file().read_text())["ceiling"], 3)
    ceiling = self.events()[-1]
    self.assertEqual((ceiling["event"], ceiling["from"], ceiling["to"]), ("ceiling", 2, 3))
    self.assertEqual(ceiling["cause"], "3 clean runs at the ceiling of 2, 6h or more after its last change")

  def test_a_scene_twice_as_slow_as_its_runs_alone_is_slow_and_history_shows_why(self):
    self.ceiling_file().parent.mkdir()
    self.ceiling_file().write_text(json.dumps({"ceiling": 1, "clean": 1, "lowered_at": None, "changed_at": None}))
    command = "sh -c 'sleep 0.3' test/e2e/x"
    alone = {"event": "release", "time": "2026-12-11T10:00:00-03:00", "class": "scene", "command": command, "exit": 0,
             "held_seconds": 0.01, "outcome": {"kind": "clean", "cause": "-", "clusters": 1}}
    others = [{**alone, "command": "make test-e2e-y"}, {**alone, "outcome": {**alone["outcome"], "clusters": 2}}, {**alone, "exit": 1}]
    events = self.ceiling_file().with_name("events.jsonl")
    events.write_text("".join(json.dumps(line) + "\n" for line in [alone] * 4 + others))
    environment = {**self.fake_proc(), "AGENT_NAME": "tester"}
    self.assertEqual(self.scene("sleep 0.3", environment, clusters=0).returncode, 0)
    self.assertEqual(self.events()[-1]["outcome"]["kind"], "clean", "4 runs alone are not enough to judge a duration")
    events.write_text("".join(json.dumps(line) + "\n" for line in [alone] * 5))
    self.assertEqual(self.scene("sleep 0.3", environment, clusters=0).returncode, 0)
    released = self.events()[-1]
    self.assertEqual(released["outcome"]["kind"], "slow")
    self.assertEqual(json.loads(self.ceiling_file().read_text())["clean"], 2, "the first run counted, the slow one waits")
    history = subprocess.run([SCRIPT, "--history"], capture_output=True, text=True, env=self.environment).stdout
    self.assertRegex(history.splitlines()[-1], r"release\s+tester\s+scene\s+\d+\s+held 0s, exit 0\s+slow: exit 0 with 1 clusters in 0s, 2x or more the 0s of its runs alone: the climb waits$")

  def test_a_suite_never_teaches_the_ceiling(self):
    environment = {**self.fake_proc(), **self.fake_tool("make", "echo 'oom_kill 1' > $HEAVY_RUN_PROC/vmstat; exit 1")}
    self.assertEqual(self.heavy_run("--", "make", "checks", environment=environment, cluster_ceiling=OMIT).returncode, 1)
    self.assertFalse(self.ceiling_file().exists())
    self.assertNotIn("outcome", self.events()[-1])

  def test_a_third_overload_in_a_row_bans_the_value_warns_in_status_and_unban_lifts_it(self):
    self.ceiling_file().parent.mkdir()
    self.ceiling_file().write_text(json.dumps({"ceiling": 4, "clean": 0, "lowered_at": None, "failures": {"4": 2}, "banned": {}}))
    environment = {**self.fake_proc(), "AGENT_NAME": "tester"}
    self.scene(f"echo 'oom_kill 1' > {self.work}/proc/vmstat; exit 1", environment, clusters=3)
    saved = json.loads(self.ceiling_file().read_text())
    self.assertEqual((saved["ceiling"], list(saved["banned"]), saved["failures"]), (3, ["4"], {}))
    ceiling, banned = self.events()[-2:]
    self.assertEqual((ceiling["event"], ceiling["from"], ceiling["to"]), ("ceiling", 4, 3))
    self.assertEqual((banned["event"], banned["banned"], banned["cause"]),
                     ("ban", 4, "3 overloads in a row with 4 clusters, the last: 1 OOM kill (the kernel's or systemd-oomd's) while 4 clusters ran"))
    history = subprocess.run([SCRIPT, "--history"], capture_output=True, text=True, env=self.environment).stdout
    self.assertRegex(history.splitlines()[-1], r"ban\s+tester\s+scene\s+\d\s+banned 4\s+3 overloads in a row with 4 clusters")
    status = self.heavy_run("--status", cluster_ceiling=OMIT, cluster_banned=OMIT).stdout.splitlines()
    self.assertRegex(status[1], r"^Warning: 4 scene clusters banned since \d{4}-\d\d-\d\d \d\d:\d\d after 3 overloads in a row: "
                                r"the cluster limit stays under 4 \(heavy-run --unban 4 to try it again\)$")
    self.assertEqual(self.row("\n".join(status), "cluster ceiling")[2], "learned from the scenes' runs, 1 to 5; 4 or more banned")
    result = self.heavy_run("--unban", "4", environment={"AGENT_NAME": "tester"})
    self.assertEqual((result.returncode, result.stderr), (0, "heavy-run: 4 scene clusters no longer banned\n"))
    self.assertEqual(json.loads(self.ceiling_file().read_text())["banned"], {})
    self.assertEqual((self.events()[-1]["event"], self.events()[-1]["banned"], self.events()[-1]["holder"]), ("unban", 4, "tester"))
    history = subprocess.run([SCRIPT, "--history"], capture_output=True, text=True, env=self.environment).stdout
    self.assertRegex(history.splitlines()[-1], r"unban\s+tester\s+-\s+-\s+unbanned 4\s+heavy-run --unban$")
    status = self.heavy_run("--status", cluster_ceiling=OMIT, cluster_banned=OMIT).stdout
    self.assertNotIn("Warning", status)
    result = self.heavy_run("--unban", "4")
    self.assertEqual((result.returncode, result.stderr), (1, "heavy-run: 4 scene clusters are not banned\n"))

  def test_status_reads_the_learned_ceiling_and_an_unreadable_one_is_unknown(self):
    self.ceiling_file().parent.mkdir()
    self.ceiling_file().write_text(json.dumps({"ceiling": 4, "clean": 0, "lowered_at": None}))
    status = self.heavy_run("--status", cluster_ceiling=OMIT).stdout
    self.assertEqual(self.row(status, "cluster ceiling")[:2], ["cluster ceiling", "4"])
    self.ceiling_file().write_text("{")
    status = self.heavy_run("--status", cluster_ceiling=OMIT).stdout
    self.assertEqual(self.row(status, "cluster ceiling")[:3], ["cluster ceiling", "unknown", "unknown: 1"])
    self.ceiling_file().unlink()
    status = self.heavy_run("--status", cluster_ceiling=OMIT).stdout
    self.assertEqual(self.row(status, "cluster ceiling")[:2], ["cluster ceiling", "3"], "never learned: it starts at 3")

  # --- The switch from a lock taken with flock ---

  @unittest.skipUnless(shutil.which("flock"), "flock is not installed")
  def test_a_slot_file_linked_to_a_lock_held_with_flock_counts_as_held(self):
    old_lock = self.work / "old.lock"
    old_lock.touch()
    (self.state / "heavy-run").mkdir()
    (self.state / "heavy-run" / "slot-1.lock").symlink_to(old_lock)
    flock = subprocess.Popen(["flock", str(old_lock), "sh", "-c", "touch started; sleep 2; touch ended"], cwd=self.work)
    self.addCleanup(flock.wait)
    self.started(flock)
    self.assertIn("  slot 1: held outside heavy-run (a plain flock on its file)", self.heavy_run("--status", cores=4).stdout)
    result = self.heavy_run("--poll", "0.1", "--", "sh", "-c", "test -e ended && echo after", cores=4)
    self.assertEqual((result.returncode, result.stdout), (0, "after\n"), "it ran while flock held the old lock")
    self.assertIn("waiting: 1 of 1 slot held by a lock taken outside heavy-run;", result.stderr.splitlines()[0])

  @unittest.skipUnless(shutil.which("flock"), "flock is not installed")
  def test_a_lock_held_with_flock_records_no_time_so_no_new_slot_is_granted_next_to_it(self):
    old_lock = self.work / "old.lock"
    old_lock.touch()
    (self.state / "heavy-run").mkdir()
    (self.state / "heavy-run" / "slot-1.lock").symlink_to(old_lock)
    self.last_grant().write_text(f"{time.time() - 3600}\n")  # the last grant heavy-run made is long settled
    flock = subprocess.Popen(["flock", str(old_lock), "sh", "-c", "touch started; sleep 3"], cwd=self.work)
    self.addCleanup(flock.wait)
    self.started(flock)
    # Two slots and one free, and when flock took the other is on no record: unknown, which never raises
    result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", settle=None)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertFalse((self.work / "ran").exists(), "the command ran")
    self.assertEqual(
      result.stderr.splitlines()[0],
      "heavy-run: waiting: 1 of 2 slots held by a lock taken outside heavy-run; "
      "no new slot because last grant unknown (unknown, with a slot held: no new slot)",
    )
    # The negative control: with no settle time the free slot is taken at once
    result = self.heavy_run("--", "sh", "-c", "echo $HEAVY_RUN_SLOT")
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "2\n", ""))

  @unittest.skipUnless(shutil.which("flock"), "flock is not installed")
  def test_a_run_in_the_linked_slot_holds_the_old_lock(self):
    old_lock = self.work / "old.lock"
    old_lock.touch()
    (self.state / "heavy-run").mkdir()
    (self.state / "heavy-run" / "slot-1.lock").symlink_to(old_lock)
    probe = ["flock", "--nonblock", str(old_lock), "true"]
    self.assertEqual(subprocess.run(probe).returncode, 0, "the old lock is free before the run")
    holder = self.holder("sleep 30", cores=4)
    self.assertEqual(subprocess.run(probe).returncode, 1, "the old lock was free during the run")
    self.stop(holder)
    self.assertEqual(subprocess.run(probe).returncode, 0, "the old lock stayed held after the run")

  # --- The doc ---

  # --- The queue: a run that waits is never overtaken by one that asked later and could wait ---

  def queue(self):
    return sorted(path.name for path in (self.state / "heavy-run").glob("queue-*.lock"))

  def waiter(self, script, *arguments, settle=0, name=(), environment=None, small=False, **changes):
    """A heavy-run in the background that has said why it waits (its wait is in the events log)."""
    process = subprocess.Popen(
      [SCRIPT, *self.readings(**changes), *self.settle(settle), "--poll", "0.1", *arguments, "--", *(() if small or name else AS_SUITE), "sh", "-c", script, *name],
      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.work,
      env={**self.environment, **(environment or {})}, start_new_session=True,
    )
    self.addCleanup(self.stop, process)
    for _ in range(100):
      if any(event["event"] in ("wait", "pause") for event in self.events(process.pid)):
        return process
      time.sleep(0.05)
    self.fail("the run did not get to wait")

  def order(self):
    return (self.work / "order").read_text().split()

  def test_a_run_that_counts_as_two_waits_for_two_slots_and_the_status_says_so(self):
    self.holder("until test -e end; do sleep 0.05; done", name=["make test"], cores=12)
    second = self.waiter("echo second >> order", name=["make checks"], cores=12)
    self.assertRegex(self.heavy_run("--status", cores=12).stdout, r"(?s)^Slots: 3 now, 2 held\n  slot 1: .*, counts as 2 slots\nWaiting: 1\n")
    one = self.heavy_run("--max-wait", "0", "--", *AS_SUITE, "sh", "-c", "echo one >> order", cores=12)
    self.assertEqual((one.returncode, one.stderr), (0, ""), "a run that counts as one was held")
    self.assertIsNone(second.poll(), "it ran with one slot free")
    (self.work / "end").touch()
    self.assertEqual(second.wait(timeout=15), 0)
    self.assertIn("no new slot because weight 2 slots (this run counts as 2, 1 slot free: no new slot)", second.stderr.read())
    self.assertEqual(self.order(), ["one", "second"])

  def test_a_waiting_run_is_not_overtaken_by_runs_that_asked_later(self):
    # The starvation of 2026-12-22: a slot held, a run waiting for the settle time, and later runs that took the free
    # slot first, each grant starting the settle time again. Here the later runs have a shorter settle time, so
    # without the queue they always win.
    self.holder("sleep 30")
    waiter = self.waiter("echo waiter >> order", settle=3)
    began = time.monotonic()
    later = [self.heavy_run("--poll", "0.1", "--", "sh", "-c", f"echo later-{number} >> order", settle=0.5) for number in (1, 2)]
    self.assertEqual(waiter.wait(timeout=10), 0)
    self.assertEqual([result.returncode for result in later], [0, 0])
    self.assertEqual(self.order(), ["waiter", "later-1", "later-2"])
    self.assertLess(time.monotonic() - began, 10)
    self.assertRegex(
      later[0].stderr,
      rf"; no new slot because earlier run pid {waiter.pid} \(env 'RUN=make deck-test' sh -c 'echo waiter >> order', waiting \ds\) "
      r"\(asked first and a slot is free for it: no new slot\); place 2 in line\n",
    )
    self.assertEqual(self.queue(), [], "a run that got its slot left its place in line behind")
    grant = [event for event in self.events(waiter.pid) if event["event"] == "grant"][0]
    self.assertEqual(grant["place"], 1)

  def test_a_scene_over_the_cluster_limit_lets_the_runs_behind_it_go(self):
    self.holder("sleep 30")
    scene = self.waiter("echo scene >> order", name=["test/e2e/first"], clusters=3)
    result = self.heavy_run("--max-wait", "0", "--", "sh", "-c", "echo small >> order", clusters=3)
    self.assertEqual((result.returncode, result.stderr), (0, ""))
    self.assertEqual(self.order(), ["small"])
    self.assertIsNone(scene.poll(), "the scene ran over the cluster limit")

  def test_a_run_whose_reservation_does_not_fit_lets_a_smaller_one_behind_it_go(self):
    # 34% of 32 GiB is 10.9, less the holder's 2.0: a scene's 4.0 leave 4.9, under the floor of 6.4, a suite's 2.0 leave 6.9
    self.holder("sleep 30")
    scene = self.waiter("echo scene >> order", name=["test/e2e/first"], memory_available=34.0)
    result = self.heavy_run("--max-wait", "0", "--", "sh", "-c", "echo suite >> order", memory_available=34.0)
    self.assertEqual((result.returncode, result.stderr), (0, ""))
    self.assertIsNone(scene.poll(), "the scene ran with no room for its reservation")

  def linked_worktree(self):
    """The folder the runs start in, as a linked worktree."""
    (self.work / ".git").write_text("gitdir: /somewhere/.git/worktrees/one\n")

  def test_a_second_run_of_a_worktree_takes_no_slot_and_one_of_another_worktree_goes_first(self):
    self.linked_worktree()
    other = self.work / "other"
    other.mkdir()
    (other / ".git").write_text("gitdir: /somewhere/.git/worktrees/other\n")
    self.holder("until test -e end; do sleep 0.05; done", name=["test/e2e/first"], cores=16)
    second = self.waiter("echo second >> order", name=["test/e2e/second"], cores=16)
    status = self.heavy_run("--status", cores=16).stdout
    self.assertIn("Slots: 4 now, 1 held", status)
    self.assertRegex(status, r"(?m)^  place 1, entry 1: .*, scene, waits for its worktree \(slot 1\)$")
    result = self.heavy_run("--max-wait", "0", "--", "env", "-C", str(other), "sh", "-c", "echo other >> ../order", "make test", cores=16)
    self.assertEqual((result.returncode, result.stderr), (0, ""), "a run of another worktree behind it waited")
    self.assertIsNone(second.poll(), "it ran beside the first run of its worktree")
    small = self.heavy_run("--max-wait", "0", "--", "sh", "-c", "echo small >> order", cores=16, small=True)
    self.assertEqual((small.returncode, small.stderr), (0, ""), "a small command was held")
    (self.work / "end").touch()
    self.assertEqual(second.wait(timeout=15), 0)
    self.assertEqual(self.order(), ["other", "small", "second"])
    self.assertRegex(second.communicate()[1].splitlines()[0], r"no new slot because worktree \S+ \(taken by slot 1: no slot until that run ends\)$")

  def test_a_killed_waiter_leaves_no_place_taken(self):
    self.holder("sleep 30")
    waiter = self.waiter("echo waiter >> order", settle=30)
    self.assertEqual(self.queue(), ["queue-1.lock"])
    self.stop(waiter)
    self.assertEqual(self.queue(), ["queue-1.lock"], "SIGKILL leaves its file, with no lock on it")
    result = self.heavy_run("--max-wait", "0", "--", "echo", "next")
    self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "next\n", ""))
    self.assertEqual(self.queue(), [])

  def test_a_run_that_gives_up_leaves_the_line(self):
    self.holder("sleep 30", cores=4)
    result = self.heavy_run("--max-wait", "0.3", "--poll", "0.1", "--", "touch", "ran", cores=4)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertEqual(self.queue(), [])

  def test_inside_a_heavy_run_another_one_never_joins_the_line(self):
    # One slot, held by the outer run, and a run waiting for it: the inner one runs at once, ahead of the line
    inner = shlex.join([str(SCRIPT), *self.readings(cores=4), "--", "sh", "-c", "echo inner >> order"])
    self.holder(f"while ! test -e go; do sleep 0.05; done; {inner}", cores=4)
    waiter = self.waiter("echo waiter >> order", cores=4)
    (self.work / "go").touch()
    self.assertEqual(waiter.wait(timeout=10), 0)
    self.assertEqual(self.order(), ["inner", "waiter"])

  def test_status_output_table_prints_the_slots_and_the_line_as_two_tables(self):
    holder = self.holder("sleep 30", cores=4, environment={"AGENT_NAME": "tester"})
    waiter = self.waiter("true", cores=4)
    for option in ("--output", "-o"):
      lines = self.heavy_run("--status", option, "table", cores=4).stdout.splitlines()
      self.assertEqual(lines[0], "Slots: 1 now, 1 held")
      rows = [re.split(r"  +", line) for line in lines]
      self.assertEqual(rows[2], ["SLOT", "AGENT", "RUNS", "FOLDER", "CLASS", "FOR"])
      self.assertEqual(rows[3][:5], ["1", "tester", "env 'RUN=make deck-test' sh -c 'touch started; sleep 30'", self.work.name, "suite"])
      self.assertRegex(rows[3][5], r"^\d+s$")
      self.assertEqual(rows[5], ["PLACE", "ENTRY", "AGENT", "WAITS TO RUN", "FOLDER", "CLASS", "FOR"])
      self.assertEqual(rows[6][:6], ["1", "1", f"pid {waiter.pid}", "env 'RUN=make deck-test' sh -c true", self.work.name, "suite"])
      self.assertEqual(len(lines), 7, "the readings stay out of the tables")
      self.assertEqual(lines[2].index("RUNS"), lines[3].index("env "), "each column starts under its heading")
    self.assertIsNone(holder.poll())

  def test_status_output_table_with_no_run_says_so(self):
    result = self.heavy_run("--status", "--output", "table")
    self.assertEqual(result.stdout, "Slots: 2 now, 0 held\nWaiting: 0\n")

  def test_status_output_json_gives_the_slots_and_the_line_to_a_program(self):
    holder = self.holder("sleep 30", cores=4, environment={"AGENT_NAME": "tester"})
    waiter = self.waiter("true", cores=4)
    before = time.time()
    told = json.loads(self.heavy_run("--status", "--output", "json", cores=4).stdout)
    self.assertEqual((told["slots"], told["held"]), (1, 1))
    (running,), (waiting,) = told["running"], told["waiting"]
    self.assertAlmostEqual(running.pop("since"), before, delta=20)
    self.assertAlmostEqual(waiting.pop("asked"), before, delta=20)
    self.assertEqual(running, {"slot": 1, "holder": "tester", "pid": holder.pid, "command": "env 'RUN=make deck-test' sh -c 'touch started; sleep 30'", "cwd": str(self.work), "class": "suite"})
    self.assertEqual(waiting, {"place": 1, "entry": 1, "holder": None, "pid": waiter.pid, "command": "env 'RUN=make deck-test' sh -c true", "cwd": str(self.work), "class": "suite", "waits": {"runs": 0, "median": None, "longest": None}})

  def test_status_output_json_says_how_long_that_command_waited_before(self):
    self.holder("sleep 30", cores=4)
    self.waiter("true", cores=4)
    command = "env 'RUN=make deck-test' sh -c true"
    events = [{"event": "grant", "command": command, "waited": seconds} for seconds in (10, 600, 60)]
    events += [{"event": "pause", "command": command, "waited": 9000}, {"event": "grant", "command": "make other", "waited": 9000}]
    with (self.state / "heavy-run" / "events.jsonl").open("a") as log:
      log.write("".join(json.dumps(event) + "\n" for event in events) + "not json\n")
    (waiting,) = json.loads(self.heavy_run("--status", "--output", "json", cores=4).stdout)["waiting"]
    self.assertEqual(waiting["waits"], {"runs": 3, "median": 60, "longest": 600})

  def test_status_output_json_with_no_run_is_two_empty_lists(self):
    told = json.loads(self.heavy_run("--status", "--output", "json").stdout)
    self.assertEqual(told, {"slots": 2, "held": 0, "running": [], "waiting": []})

  def test_output_goes_with_status_alone(self):
    result = self.heavy_run("--output", "table", "--", "touch", "ran")
    self.assertEqual(result.returncode, 2)
    self.assertIn("--output goes with --status", result.stderr)
    self.assertFalse((self.work / "ran").exists())

  def test_status_and_the_waiting_line_show_the_place_in_line(self):
    self.holder("sleep 30", cores=4)
    first = self.waiter("true", cores=4)
    second = self.waiter("true", cores=4)
    lines = self.heavy_run("--status", cores=4).stdout.splitlines()
    self.assertEqual(lines[0], "Slots: 1 now, 1 held")
    self.assertEqual(lines[2], "Waiting: 2")
    self.assertRegex(lines[3], rf"^  place 1, entry 1: pid {first.pid}, \d+s, env 'RUN=make deck-test' sh -c true \({self.work}\), suite$")
    self.assertRegex(lines[4], rf"^  place 2, entry 2: pid {second.pid}, \d+s, env 'RUN=make deck-test' sh -c true \({self.work}\), suite$")
    self.assertEqual(lines[5], "Readings:")
    os.killpg(second.pid, signal.SIGKILL)
    self.assertRegex(second.communicate()[1], r"; 1 slot because cores 4 \(base 1\); place 2 in line\n$")
    os.killpg(first.pid, signal.SIGKILL)
    self.assertNotIn("in line", first.communicate()[1], "the first in line has nobody ahead to name")

  # --- Small commands: no slot, two at a time (smsilva/linux#391) ---

  def test_a_small_command_starts_at_once_with_every_slot_held_and_a_third_waits(self):
    self.holder("sleep 30", settle=None, cores=4)
    (self.work / "started").unlink()
    waiting = self.waiter("true", cores=4)  # a suite in line, which a small command does not wait for
    self.holder("until test -e end; do sleep 0.05; done", small=True, settle=None, cores=4)
    second = self.heavy_run("--max-wait", "0", "--", "echo", "at once", small=True, settle=None, cores=4)
    self.assertEqual((second.returncode, second.stdout, second.stderr), (0, "at once\n", ""))
    (self.work / "started").unlink()
    self.holder("sleep 30", small=True, cores=4)
    third = self.waiter("echo third", small=True, cores=4)
    status = self.heavy_run("--status", cores=4).stdout.splitlines()
    self.assertEqual((status[0], status[2]), ("Slots: 1 now, 1 held", "Small: 2 running in no slot, at most 2"))
    self.assertRegex(status[3], r"^  small: pid \d+, \d+s, sh -c 'touch started; until .*, small: 0\.5 GiB reserved for ")
    self.assertEqual(status[5], "Waiting: 2")
    table = self.heavy_run("--status", "--output", "table", cores=4).stdout
    self.assertEqual(len(re.findall(r"(?m)^none  .*  small ", table)), 2)
    self.assertIsNone(third.poll())
    (self.work / "end").touch()
    self.assertEqual(third.wait(timeout=10), 0)
    output, errors = third.communicate()
    self.assertEqual(output, "third\n")
    said = errors.splitlines()
    self.assertRegex(said[0], r"^heavy-run: waiting: 2 of 2 small commands running: pid .*; at most 2 because small commands 2 \(in no slot, at most this many at a time\)$")
    self.assertRegex(said[-1], r"^heavy-run: running in no slot after \d+s$")
    self.assertIsNone(waiting.poll(), "the suite took a slot that was held")

  def test_a_small_command_waits_for_the_memory_rules_and_the_cpu_pressure(self):
    for changes, reason in (
      ({"memory_available": 5.0}, r"at most 0 because memory available 5\.0% \(under 10%: pause\)|paused: memory available 5\.0%"),
      ({"memory_pressure": 30.0}, r"paused: memory pressure 30\.0%"),
      ({"memory_full_pressure": 5.0}, r"paused: memory full pressure 5\.0%"),
      ({"memory_available": 21.0}, r"held because memory reserved 0\.0 GiB"),
      ({"cpu_pressure": 40.0}, r"cpu pressure 40\.0%"),
    ):
      with self.subTest(changes=changes):
        result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", small=True, **changes)
        self.assertEqual(result.returncode, GAVE_UP)
        self.assertRegex(result.stderr.splitlines()[0], reason)
        self.assertFalse((self.work / "ran").exists(), "the command ran")
    result = self.heavy_run("--max-wait", "0", "--", "echo", "ran", small=True, cpu_pressure=39.9, io_pressure=100.0)
    self.assertEqual((result.returncode, result.stdout), (0, "ran\n"), "the disk does not hold it, nor a cpu pressure under 40% with no other running")

  def test_a_small_command_s_memory_counts_for_a_suite_and_its_grant_settles_nothing(self):
    self.holder("sleep 30", small=True, settle=None)
    self.assertFalse(self.last_grant().exists(), "a small command left a last grant")
    result = self.heavy_run("--max-wait", "0", "--", "echo", "at once", settle=None)
    self.assertEqual((result.returncode, result.stdout), (0, "at once\n"))
    # 27% of 32 GiB is 8.6: less 0.5 of the small one and 2.0 of a suite leave 6.1, under the floor of 6.4
    result = self.heavy_run("--max-wait", "0", "--", "touch", "ran", settle=None, memory_available=27.0)
    self.assertEqual(result.returncode, GAVE_UP)
    self.assertIn("memory reserved 0.5 GiB", result.stderr)

  def test_a_suite_started_inside_a_small_command_takes_a_slot_of_its_own(self):
    self.holder("sleep 30", cores=4)
    inner = shlex.join([str(SCRIPT), *self.readings(cores=4), "--max-wait", "0", "--"])
    script = self.work / "script"
    script.write_text(f"#!/bin/sh\n{inner} echo inner-small\n{inner} env 'RUN=make deck-test' echo inner-suite\n")
    script.chmod(0o755)
    result = self.heavy_run("--", str(script), small=True, cores=4)
    self.assertEqual((result.returncode, result.stdout), (GAVE_UP, "inner-small\n"), "the suite ran with no slot")

  def test_the_events_of_a_small_command_name_no_slot_and_history_tells_them_apart(self):
    self.heavy_run("--", "true", small=True)
    grant, released = self.events()
    for event in (grant, released):
      self.assertEqual((event["class"], event["lane"], event["slots"]), ("small", "small", 2))
      self.assertNotIn("slot", event)
    rows = self.heavy_run("--history").stdout.splitlines()
    self.assertEqual(re.split(r"\s{2,}", rows[1])[3:5], ["small", "2 small"])

  def test_a_long_small_command_counts_as_a_slot_says_so_and_leaves_its_place(self):
    quick = {"HEAVY_RUN_SMALL_SECONDS": "0.5"}
    holders = []
    for _ in range(2):
      holders.append(self.holder("sleep 30", small=True, environment=quick, cores=8))
      (self.work / "started").unlink()
    for _ in range(100):
      if sum(event["event"] == "long" for event in self.events()) == 2:
        break
      time.sleep(0.05)
    status = self.heavy_run("--status", environment=quick, cores=8).stdout.splitlines()
    self.assertEqual(status[0], "Slots: 2 now, 2 held")
    self.assertRegex(status[1], r"^  counts as a slot: pid \d+, ")
    self.assertEqual(self.heavy_run("--max-wait", "0", "--", "touch", "ran", environment=quick, cores=8).returncode, GAVE_UP, "a suite took a third slot")
    short = self.heavy_run("--max-wait", "0", "--", "echo", "short", small=True, environment=quick, cores=8)
    self.assertEqual((short.returncode, short.stdout), (0, "short\n"), "the long ones kept the places of the short ones")
    for holder in holders:
      os.killpg(holder.pid, signal.SIGTERM)
    said = holders[0].communicate(timeout=10)[1]
    self.assertEqual(said, "heavy-run: still running after 0s, so it counts as a slot from now on; start each suite inside it with heavy-run, and it takes a slot of its own\n")

  def test_a_script_whose_suite_goes_through_heavy_run_never_counts_as_a_slot(self):
    # On one slot, two such scripts would wait for each other for ever if they counted
    quick = {"HEAVY_RUN_SMALL_SECONDS": "0.2"}
    inner = shlex.join([str(SCRIPT), *self.readings(cores=4), "--settle", "0", "--poll", "0.1", "--"])
    script = f"sleep 0.5; {inner} env 'RUN=make deck-test' sh -c 'sleep 0.5; echo suite'"
    path = self.work / "script"
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)
    runs = [subprocess.Popen([SCRIPT, *self.readings(cores=4), "--settle", "0", "--", str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, cwd=self.work, env={**self.environment, **quick}, start_new_session=True) for _ in range(2)]
    for run in runs:
      self.addCleanup(self.stop, run)
    self.assertEqual([run.communicate(timeout=20)[0] for run in runs], ["suite\n", "suite\n"])

  # --- Cancel: the agent that queued a run takes it out of the line ---

  def cancel(self, entry, agent=None, **changes):
    return self.heavy_run("--cancel", str(entry), environment={"AGENT_NAME": agent} if agent else None, **changes)

  def test_the_agent_that_queued_a_run_cancels_it_and_the_line_moves_up_at_once(self):
    self.holder("sleep 30", cores=4)
    first = self.waiter("touch ran-first", "--poll", "3", environment={"AGENT_NAME": "tester"}, cores=4)
    second = self.waiter("true", cores=4)
    lines = self.heavy_run("--status", cores=4).stdout.splitlines()
    self.assertRegex(lines[3], rf"^  place 1, entry 1: tester, pid {first.pid}, \d+s, env 'RUN=make deck-test' sh -c 'touch ran-first' \({self.work}\), suite$")
    self.assertRegex(lines[4], rf"^  place 2, entry 2: pid {second.pid}, \d+s, env 'RUN=make deck-test' sh -c true \({self.work}\), suite$")
    result = self.cancel(1, agent="tester")
    self.assertEqual((result.returncode, result.stderr), (0, ""))
    self.assertRegex(result.stdout, rf"^Cancelled entry 1: tester, pid {first.pid}, env 'RUN=make deck-test' sh -c 'touch ran-first' \({self.work}\), waited \d+s; it ends at its next reading, within 3s\n$")
    # At once: the cancelled run has not read yet, and the line no longer has it
    lines = self.heavy_run("--status", cores=4).stdout.splitlines()
    self.assertEqual(lines[2], "Waiting: 1")
    self.assertRegex(lines[3], rf"^  place 1, entry 2: pid {second.pid}, ")
    again = self.cancel(1, agent="tester")
    self.assertEqual((again.returncode, again.stdout), (0, "Entry 1 is already cancelled: it ends at its next reading, within 3s\n"))
    self.assertEqual(first.wait(timeout=10), CANCELLED)
    self.assertRegex(first.stderr.read().splitlines()[-1], r"^heavy-run: cancelled by tester after waiting \d+s \(entry 1\); the command did not run$")
    self.assertFalse((self.work / "ran-first").exists(), "the cancelled command ran")
    cancelled = [event for event in self.events(first.pid) if event["event"] == "cancel"]
    self.assertEqual([(event["entry"], event["by"]) for event in cancelled], [(1, "tester")])
    self.assertEqual(self.queue(), ["queue-2.lock"])
    gone = self.cancel(1, agent="tester")
    self.assertEqual((gone.returncode, gone.stdout), (1, ""))
    self.assertEqual(gone.stderr, "heavy-run: no entry 1 in line: heavy-run --status lists the entries (a run of a heavy-run older than the queue has none, and ends only with its process)\n")

  def test_another_agent_s_entry_is_refused_and_says_whose_it_is(self):
    self.holder("sleep 30", cores=4)
    named = self.waiter("touch ran", environment={"AGENT_NAME": "tester"}, cores=4)
    unnamed = self.waiter("touch ran", cores=4)
    for entry, agent, message in (
      (1, "other", "entry 1 is tester's (env 'RUN=make deck-test' sh -c 'touch ran'), not yours (other): only the agent that queued a run cancels it"),
      (1, None, "entry 1 is tester's (env 'RUN=make deck-test' sh -c 'touch ran'), not yours (no agent name): only the agent that queued a run cancels it"),
      (2, "other", "entry 2 was queued with no agent name (env 'RUN=make deck-test' sh -c 'touch ran'), not by you (other): only the agent that queued a run cancels it"),
    ):
      with self.subTest(entry=entry, agent=agent):
        result = self.cancel(entry, agent=agent)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (1, "", f"heavy-run: {message}\n"))
    self.assertEqual(self.queue(), ["queue-1.lock", "queue-2.lock"])
    self.assertEqual((named.poll(), unnamed.poll()), (None, None), "a refused cancel ended a run")
    self.assertEqual([event for event in self.events() if event["event"] == "cancel"], [])
    # With no agent name on either side (the owner's own terminal), the entry is the caller's
    self.assertEqual(self.cancel(2).returncode, 0)
    self.assertEqual(unnamed.wait(timeout=10), CANCELLED)
    self.assertRegex(unnamed.stderr.read().splitlines()[-1], r"^heavy-run: cancelled from a terminal with no agent name after waiting \d+s \(entry 2\); the command did not run$")

  def test_a_run_that_already_holds_a_slot_is_refused_and_keeps_running(self):
    self.holder("sleep 1", cores=4)
    waiter = self.waiter("touch got-slot; sleep 30", environment={"AGENT_NAME": "tester"}, cores=4)
    self.started(waiter, "got-slot")
    result = self.cancel(1, agent="tester")
    self.assertEqual((result.returncode, result.stdout), (1, ""))
    self.assertEqual(result.stderr, "heavy-run: entry 1 already holds slot 1 (env 'RUN=make deck-test' sh -c 'touch got-slot; sleep 30'): it keeps running\n")
    self.assertIsNone(waiter.poll(), "the run ended")

  def test_cancel_of_a_machine_that_never_ran_one_writes_nothing(self):
    result = self.cancel(3)
    self.assertEqual(result.returncode, 1)
    self.assertRegex(result.stderr, r"^heavy-run: no entry 3 in line: ")
    self.assertFalse((self.state / "heavy-run").exists())

  def test_the_doc_shows_the_table_the_script_prints(self):
    table = subprocess.run([SCRIPT, "--table"], capture_output=True, text=True, env=self.environment)
    self.assertEqual(table.returncode, 0)
    self.assertIn("| cpu pressure |", table.stdout)
    self.assertIn(table.stdout, README.read_text(), "claude/heavy-run/README.md is not showing `heavy-run --table`")


def user_manager():
  """Whether this session has a systemd to ask for a scope: a CI runner or a container may have none."""
  try:
    return subprocess.run(["busctl", "--user", "status"], capture_output=True, timeout=5).returncode == 0
  except (OSError, subprocess.TimeoutExpired):
    return False


def limited_here():
  """Whether these tests run under a memory limit already, where heavy-run rightly asks for no scope."""
  module = load()
  folder = module.own_cgroup()
  return folder is None or module.limited_outside(folder)


class Scopes(Runs):
  """The real user manager, in a slice of this run's own and with few tasks; the inherited tests run in a scope too."""

  SLICE = f"heavyruntest{os.getpid()}.slice"
  SMALL_SLICE = f"heavyruntestoom{os.getpid()}.slice"

  @classmethod
  def setUpClass(cls):
    super().setUpClass()
    cls.addClassCleanup(cls.remove_slices)

  @classmethod
  def remove_slices(cls):
    for action in ("stop", "revert"):  # revert takes the limits' files away
      with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(["systemctl", "--user", action, cls.SLICE, cls.SMALL_SLICE], capture_output=True, timeout=20)

  def setUp(self):
    if not user_manager() or limited_here():
      self.skipTest("no user manager, or a memory limit around these tests")
    super().setUp()
    self.environment.update(HEAVY_RUN_SCOPE="on", HEAVY_RUN_SLICE=self.SLICE, HEAVY_RUN_TASKS_MAX="200")

  def released(self):
    lines = (self.state / "heavy-run" / "events.jsonl").read_text().splitlines()
    return [event for event in map(json.loads, lines) if event["event"] == "release"][-1]

  def test_the_command_runs_in_a_scope_of_its_own_under_the_slice(self):
    for small in (False, True):
      with self.subTest(small=small):
        result = self.heavy_run("--", "sh", "-c", "cat /proc/self/cgroup /proc/self/oom_score_adj", small=small)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertRegex(result.stdout, "/" + re.escape(self.SLICE) + r"/heavyrun-\d+-\d+\.scope\n500\n$")

  def test_the_slice_has_a_memory_limit_and_the_scope_a_limit_of_tasks(self):
    show = "cd /sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup); cat pids.max ../memory.max ../memory.swap.max"
    tasks, memory, swap = self.heavy_run("--", "sh", "-c", show).stdout.split()
    total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    self.assertEqual((tasks, swap), ("200", str(1024 ** 3)))
    self.assertAlmostEqual(int(memory) / total, 0.6, places=2)

  def test_the_release_records_what_the_command_took(self):
    self.heavy_run("--", sys.executable, "-c", "import time; held = bytearray(b'x' * 60_000_000); time.sleep(2.5)")
    scope = self.released()["scope"]
    self.assertRegex(scope["unit"], r"^heavyrun-.*\.scope$")
    self.assertGreater(scope["anon_peak"], 55_000_000)
    self.assertGreaterEqual(scope["memory_peak"], scope["anon_peak"])
    self.assertGreaterEqual(scope["tasks_peak"], 2)
    self.assertEqual((scope["oom_kills"], scope["tasks_refused"]), (0, 0))

  def test_a_run_inside_another_stays_in_its_scope(self):
    inner = [str(SCRIPT), *self.readings(), "--", "cat", "/proc/self/cgroup"]
    result = self.heavy_run("--", "sh", "-c", f"cat /proc/self/cgroup; {shlex.join(inner)}")
    outer, nested = result.stdout.splitlines()
    self.assertEqual(outer, nested)

  def test_too_many_processes_are_refused_and_said(self):
    script = "import os, time\nfor _ in range(40):\n  try:\n    pid = os.fork()\n  except OSError:\n    break\n  if not pid:\n    time.sleep(1); os._exit(0)\n"
    result = self.heavy_run("--", sys.executable, "-c", script, environment={"HEAVY_RUN_TASKS_MAX": "20"})
    self.assertIn("reached its 20 tasks", result.stderr)

  def test_a_process_that_left_the_group_dies_with_heavy_run_after_the_grace(self):
    # The group's SIGKILL never reached a process with a session of its own
    holder = self.holder("trap '' TERM; setsid sleep 300 & echo $! > grandchild; wait", environment={"HEAVY_RUN_LEAD_GRACE": "1"})
    grandchild = self.grandchild(holder)
    os.kill(holder.pid, signal.SIGKILL)
    holder.communicate(timeout=10)
    self.assertTrue(self.gone(grandchild, seconds=8), "a process in a session of its own outlived heavy-run")

  def test_what_the_command_leaves_dies_after_the_grace_when_the_command_dies_at_the_sigterm(self):
    # The leader left its loop with the command, before the scope's SIGKILL
    holder = self.holder("setsid sleep 300 & echo $! > grandchild; wait", environment={"HEAVY_RUN_LEAD_GRACE": "1"})
    grandchild = self.grandchild(holder)
    os.kill(holder.pid, signal.SIGKILL)
    holder.communicate(timeout=10)
    self.assertTrue(self.gone(grandchild, seconds=8), "a process the command left behind outlived heavy-run")

  def under(self, *options):
    """A run started in a scope of the caller's with these options: its cgroup, its oom_score_adj and its release."""
    command = [str(SCRIPT), *self.readings(), "--settle", "0", "--", *AS_SUITE, "cat", "/proc/self/cgroup", "/proc/self/oom_score_adj"]
    result = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect", *options, *command],
                            capture_output=True, text=True, cwd=self.work, env={**os.environ, **self.environment}, timeout=30)
    self.assertEqual(result.returncode, 0, result.stderr)
    cgroup, score = result.stdout.splitlines()
    return cgroup, score, self.released()["scope"]

  def test_a_memory_limit_of_the_caller_is_kept(self):
    own = pathlib.Path("/proc/self/oom_score_adj").read_text().strip()
    for options in (["-p", "MemoryMax=1G"], ["-p", "MemoryHigh=1G"], ["--slice", self.SLICE, "-p", "MemoryMax=1G"]):
      with self.subTest(options=options):
        cgroup, score, scope = self.under(*options)
        self.assertNotIn("/heavyrun-", cgroup)
        self.assertIn("limit of the caller", scope["missing"])
        self.assertEqual(score, own)

  def test_a_scope_of_the_caller_with_no_limit_is_left_for_one_of_heavy_runs(self):
    for options in ([], ["--slice", self.SLICE]):
      with self.subTest(options=options):
        self.assertIn(f"/{self.SLICE}/heavyrun-", self.under(*options)[0])

  def test_out_of_memory_ends_the_command_and_says_why(self):
    # 200 MiB for the slice of this test alone: the kernel ends the command in it, and nothing else of the machine
    source = self.work / "heavy-run"
    source.write_text(SCRIPT.read_text().replace('"MemoryMax=60%", "MemorySwapMax=1G"', '"MemoryMax=200M", "MemorySwapMax=0"'))
    source.chmod(0o755)
    self.assertIn("MemoryMax=200M", source.read_text())
    hog = "held = []\nfor _ in range(100):\n  held.append(bytearray(b'x' * 10_000_000))"
    result = subprocess.run([source, *self.readings(), "--settle", "0", "--", *AS_SUITE, sys.executable, "-c", hog],
                            capture_output=True, text=True, cwd=self.work, timeout=60,
                            env={**self.environment, "HEAVY_RUN_SLICE": self.SMALL_SLICE})
    self.assertIn(result.returncode, (128 + signal.SIGKILL, 128 + signal.SIGTERM), result.stderr)
    self.assertIn("out of memory", result.stderr)
    self.assertGreaterEqual(self.released()["scope"]["oom_kills"], 1)


if __name__ == "__main__":
  unittest.main()

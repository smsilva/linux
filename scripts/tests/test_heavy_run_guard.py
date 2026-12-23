"""The heavy-run guard refuses a heavy command started outside heavy-run, and lets it run inside.

The refused commands are the forms sessions ran on 2026-12-03 and the ones claude-guard-foreground's tests took from
transcripts; only their paths are made generic.

Run: python3 -m unittest scripts/tests/test_heavy_run_guard.py
"""

import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

GUARD = pathlib.Path(__file__).resolve().parents[1] / "bin" / "claude-guard-heavy-run"
COMMANDS = pathlib.Path(__file__).resolve().parents[2] / "claude" / "heavy-run" / "commands"

REFUSED = (
  ("make test", "make test"),
  ("make lint test deck-test docs-build shellcheck", "make lint"),
  ("cd /home/u/work/api && make lint test deck-test docs-build shellcheck > /tmp/s/checks.log 2>&1; echo exit=$?", "make lint"),
  ("cd /home/u/git/nereus-1554 && make checks > /tmp/s/checks.log 2>&1; echo \"exit $?\"", "make checks"),
  ("cd /home/u/git/nereus-2303 && make checks CHECKS=deck-test > /tmp/s/checks.log 2>&1", "make checks"),
  ("timeout 590 make deck-test > /tmp/a-deck-test.log 2>&1", "make deck-test"),
  ("make -C /home/u/git/nereus-2181 test-contract > /tmp/s/contract.log 2>&1", "make -C /home/u/git/nereus-2181 test-contract"),
  ("cd /home/u/git/nereus-2889 && make test-e2e-platform > /tmp/s/e2e.log 2>&1", "make test-e2e-platform"),
  # Nereus's end-to-end and contract tests run directly bring up a cluster as well (getnereus/nereus#3465)
  ("cd /home/u/git/nereus-3465 && test/core --level e2e > /tmp/s/core.log 2>&1", "test/core"),
  ("./test/e2e/platform --keep-cluster", "./test/e2e/platform"),
  ("/home/u/git/nereus/test/e2e/idp", "/home/u/git/nereus/test/e2e/idp"),
  ("L=/tmp/s/checks.log; { echo \"== make decks\"; make decks; echo \"== make checks\"; make checks; } > $L 2>&1", "make checks"),
  ("(cd /home/u/work/api && make test)", "make test"),
  ("if make test; then echo ok; fi", "make test"),
  # A test-<name> target is a suite too: make test-crossplane was one of the heavy runs of 2026-12-03
  ("make test-crossplane", "make test-crossplane"),
  ("cd /home/u/work/api && make test-e2e > /tmp/s/e2e.log 2>&1; echo exit=$?", "make test-e2e"),
  ("make -C /home/u/work/api test-crossplane-controller", "make -C /home/u/work/api test-crossplane-controller"),
  ("timeout 590 make decks test-e2e", "make decks test-e2e"),
  ("flock /tmp/work-api-heavy-run.lock make test-crossplane", "make test-crossplane"),
  ("pytest -q", "pytest"),
  ("PYTHONPATH=src pytest -q tests", "pytest"),
  ("uv run pytest -q 2>&1 | tail -3", "run pytest"),
  ("cd /home/u/git/nereus-2395 && uv run --project cli pytest cli/tests -q -p no:cacheprovider > /tmp/u-cli.log 2>&1", "run --project cli pytest"),
  ("timeout 590 uv run --project cli pytest -q cli > /tmp/task3-cli.log 2>&1", "run --project cli pytest"),
  ("timeout 300 pytest -q", "timeout 300 pytest"),
  ("python3 -m pytest", "-m pytest"),
  ("python3 -m unittest discover -s cli/tests -p 'test_*.py' 2>&1 | tail -3", "-m unittest discover"),
  ("python3 -m unittest discover", "-m unittest discover"),
  ("python3 -m unittest discover -s scripts/tests-e2e", "-m unittest discover"),
  ("k3d cluster create local --agents 2", "k3d cluster create"),
  ("docker build --tag api:dev .", "docker build"),
  # The lock the sessions agreed on by message is not heavy-run
  ("flock /tmp/work-api-heavy-run.lock make lint test deck-test docs-build shellcheck", "make lint"),
  ("flock /tmp/work-api-heavy-run.lock uv run --project cli pytest -q cli", "run --project cli pytest"),
  # Only the simple command that names heavy-run is inside it
  ("heavy-run --status; make test", "make test"),
  ("heavy-run make lint && make test", "make test"),
)

INSIDE = (
  "heavy-run make test",
  "heavy-run make test-crossplane",
  "cd /home/u/work/api && heavy-run make test-e2e > /tmp/s/e2e.log 2>&1",
  "cd /home/u/work/api && heavy-run make lint test deck-test docs-build shellcheck > /tmp/s/checks.log 2>&1",
  "heavy-run --max-wait 600 -- make checks",
  "timeout 590 heavy-run make deck-test",
  "/home/u/.scripts/heavy-run uv run --project cli pytest cli/tests -q",
  "heavy-run timeout 300 pytest -q",
  "heavy-run python3 -m unittest discover -s scripts/tests",
  "flock /tmp/work-api-heavy-run.lock heavy-run make lint test",
  "heavy-run k3d cluster create local",
)

ALLOWED = (
  "git status --short",
  "make decks",
  "make help",
  "cmake --build build",
  "git checkout -b fix/make-test",
  # test and test-<name> are suites; a target or a value that only has "test" in it is not on the list
  "make testbed",
  "make latest",
  "make attest-release",
  "make build TARGET=test-e2e",
  # Nereus's old scene targets only print a hint now (getnereus/nereus#3465); reading a test script runs nothing
  "make scene",
  "make -C /home/u/git/nereus scene-core",
  "cat test/core",
  "sed -n 1,20p test/e2e/platform",
  "test/core-phases-test",
  "less test/e2e/presentations-deck.yaml",
  "git checkout -b fix/make-test-crossplane",
  "grep -n 'make test-crossplane' Makefile",
  "git commit -m 'fix: make test pass again'",
  "grep -n \"make checks\" docs/agent/rules.md; echo \"run pytest cli later\"",
  "cat > /tmp/pr.txt <<'EOF'\nRan make test and pytest -q over the tree.\nEOF",
  "heavy-run --status",
  # One test file is not heavy
  "pytest -q cli/tests/test_rooms.py::test_claim -p no:cacheprovider",
  "uv run --project cli pytest cli/tests/test_auth.py -q",
  "uv run --with pyyaml --with pytest pytest -q tests/test_portal.py 2>&1 | tail -5",
  "cd cli && uv run pytest tests/test_auth.py -q",
  "python3 -m unittest scripts/tests/test_stdin_guard.py",
  # smsilva/linux's own suite is light
  "python3 -m unittest discover -s scripts/tests -p 'test_*.py' > /tmp/enid-suite.log 2>&1",
  "cd /home/u/git/linux && python3 -m unittest discover -s /home/u/git/linux/scripts/tests/",
  # A command that only names one
  "grep -c pytest pyproject.toml",
  "which pytest",
  "uv add --dev pytest",
  "pip install pytest-xdist",
  "cat pytest.ini",
  "ls .venv/bin/pytest",
  "docker ps --all",
  "k3d cluster list",
)


def run(command, tool="Bash", environment=None, **tool_input):
  payload = json.dumps({"tool_name": tool, "tool_input": {"command": command, **tool_input}})
  return subprocess.run([str(GUARD)], input=payload, capture_output=True, text=True, env={**os.environ, **(environment or {})})


class HeavyRunGuard(unittest.TestCase):
  def test_a_heavy_command_outside_heavy_run_is_refused_and_named(self):
    for command, matched in REFUSED:
      with self.subTest(command=command):
        result = run(command)
        self.assertEqual(result.returncode, 2)
        self.assertIn(f"A heavy command starts through heavy-run, which takes one of the machine's slots or waits and says why: {matched}\n", result.stderr)

  def test_it_is_refused_in_the_background_too(self):
    self.assertEqual(run("make test", run_in_background=True).returncode, 2)

  def test_inside_heavy_run_it_runs(self):
    for command in INSIDE:
      with self.subTest(command=command):
        result = run(command)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

  def test_every_other_command_runs(self):
    for command in ALLOWED:
      with self.subTest(command=command):
        result = run(command)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

  def test_other_tools_and_bad_input_run(self):
    self.assertEqual(run("make test", tool="Write").returncode, 0)
    result = subprocess.run([str(GUARD)], input="not json", capture_output=True, text=True)
    self.assertEqual(result.returncode, 0)

  def test_every_line_of_the_list_is_a_regular_expression(self):
    lines = [line for line in COMMANDS.read_text().splitlines() if line.strip() and not line.startswith("#")]
    self.assertGreaterEqual(len(lines), 5)
    for line in lines:
      with self.subTest(line=line):
        re.compile(line)

  def test_the_list_is_the_one_place_that_says_what_is_heavy(self):
    with tempfile.TemporaryDirectory() as directory:
      commands = pathlib.Path(directory) / "commands"
      environment = {"HEAVY_RUN_COMMANDS_FILE": str(commands)}
      commands.write_text("# the owner's list\n\n\\bcargo\\s+build\\b\n")
      refused = run("cargo build --release", environment=environment)
      self.assertEqual(refused.returncode, 2)
      self.assertIn(f"The heavy commands are listed in {commands};", refused.stderr)
      self.assertEqual(run("make test", environment=environment).returncode, 0, "make test is not in this list")
      commands.write_text("(unclosed\n\\bcargo\\s+build\\b\n")
      self.assertEqual(run("cargo build", environment=environment).returncode, 2, "a broken line took the others with it")
      commands.unlink()
      self.assertEqual(run("cargo build", environment=environment).returncode, 0, "no list lets every command run")


if __name__ == "__main__":
  unittest.main()

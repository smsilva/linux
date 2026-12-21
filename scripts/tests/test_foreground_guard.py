"""The foreground guard refuses wait loops and long checks run in the foreground, and lets them run in the background.

The refused commands are real ones from Claude Code transcripts (2026-11-19 to 2026-12-01) that did not complete
within their Bash timeout, most with a timeout of 500 to 600 s; only their paths are made generic.
"""

import json
import pathlib
import subprocess
import unittest

GUARD = pathlib.Path(__file__).resolve().parents[1] / "bin" / "claude-guard-foreground"

WAIT_LOOPS = (
  'until grep -q "^exit" /tmp/s/b6xiqwl7y.output 2>/dev/null; do sleep 10; done; cat /tmp/s/b6xiqwl7y.output',
  'until grep -q "^exit " /tmp/u-2395-pr2-checks.log; do sleep 20; done; tail -25 /tmp/u-2395-pr2-checks.log',
  "timeout 500 bash -c 'until grep -qE \"[0-9]+ (passed|failed)\" /tmp/a-cli-all.log 2>/dev/null; do sleep 10; done'; "
  'grep -E "[0-9]+ (passed|failed)|^FAILED" /tmp/a-cli-all.log',
  'until ! pgrep -f "pytest -q cli/tests/test_auth.py --durations=3" >/dev/null; do sleep 2; done; tail -6 /tmp/s/out',
  'f=/tmp/a-t4-cli.log; until grep -qE "(passed|failed).* in [0-9.]+s" "$f" 2>/dev/null; do sleep 5; done; tail -3 "$f"',
  'until grep -q "^exit " /tmp/g-scene.log && grep -q "^exit " /tmp/g-checks.log; do sleep 20; done; echo done',
  "while ! curl -sf -o /dev/null https://example.com/healthz; do\n  sleep 3\ndone",
)

LONG_CHECKS = (
  'cd /home/u/git/nereus-1554 && make checks > /tmp/s/checks.log 2>&1; echo "exit $?"; grep "^checks:" /tmp/s/checks.log',
  "cd /home/u/git/nereus-speak-off && make checks 2>&1 | tail -15; git status --short | head",
  'cd /home/u/git/nereus-2303 && make checks CHECKS=deck-test > /tmp/s/checks.log 2>&1; echo exit=$?',
  'cd /home/u/git/nereus-1137 && timeout 590 make checks > /tmp/g-checks.log 2>&1; echo exit $?; tail -15 /tmp/g-checks.log',
  'L=/tmp/s/checks.log; { echo "== make decks"; make decks; echo "== make checks"; make checks; } > $L 2>&1',
  "cd /home/u/git/nereus-2413 && timeout 590 make deck-test > /tmp/a-deck-test.log 2>&1; echo \"exit $?\"",
  "make -C /home/u/git/nereus-2181 test-contract > /tmp/s/contract.log 2>&1; echo exit $?",
  "cd /home/u/git/nereus-3465 && make test-e2e-platform > /tmp/s/e2e.log 2>&1",
  "make test-e2e > /tmp/s/e2e.log 2>&1",
  "cd /home/u/git/nereus-2395 && uv run --project cli pytest cli/tests -q -p no:cacheprovider > /tmp/u-cli.log 2>&1",
  "cd /home/u/git/nereus-2478 && uv run --project cli pytest cli -q -p no:cacheprovider > /tmp/s/cli.log 2>&1",
  "cd /home/u/git/nereus-machines && timeout 590 uv run --project cli pytest -q cli > /tmp/task3-cli.log 2>&1",
)

ALLOWED = (
  "git status --short",
  "make lint",
  "make decks",
  "uv run --project cli pytest cli/tests/test_auth.py -q",
  "pytest -q cli/tests/test_rooms.py::test_claim -p no:cacheprovider",
  "uv run pytest $F -q",
  "for i in 1 2 3; do curl -sf https://example.com && break; sleep 2; done",
  'grep -n "make checks" docs/agent/rules.md; echo "run pytest cli later"',
  "cat > /tmp/pr.txt <<'EOF'\nRan make checks and pytest cli; until it passes, sleep on it.\nEOF",
  "python3 -m unittest scripts/tests/test_stdin_guard.py",
  # Run in the foreground in the transcripts, and almost always completed within the timeout.
  "uv run pytest -q 2>&1 | tail -3",
  "uv run --project controllers/nats pytest -q controllers/nats 2>&1 | tail -3",
  "uv run --with pyyaml --with pytest pytest -q tests/test_portal.py 2>&1 | tail -5",
  "cd cli && uv run pytest tests/test_auth.py -q",
  "python3 -m unittest discover -s scripts/tests 2>&1 | tail -3",
  "uv run --project cli pytest -q cli/tests/test_rooms.py",
  "uv run --project cli pytest cli/tests -q -k status -p no:cacheprovider",
  "make test-e2e-metrics > /tmp/s/e2e-metrics.log 2>&1 &\necho started",
  "timeout 20 bash -c \"until grep -qiE 'http|code' /tmp/s/login.log; do sleep 1; done\"; cat /tmp/s/login.log",
  "tmux new-window -d -n checks \"bash -c 'until grep -q ^exit= /tmp/a.log; do sleep 10; done; make checks > /tmp/b.log'\"",
)


def run(command, tool="Bash", **tool_input):
  payload = json.dumps({"tool_name": tool, "tool_input": {"command": command, **tool_input}})
  return subprocess.run([str(GUARD)], input=payload, capture_output=True, text=True)


class ForegroundGuard(unittest.TestCase):
  def test_a_wait_loop_in_the_foreground_is_refused(self):
    for command in WAIT_LOOPS:
      with self.subTest(command=command):
        result = run(command, timeout=600000)
        self.assertEqual(result.returncode, 2)
        self.assertIn("A wait loop blocks the session", result.stderr)

  def test_a_long_check_in_the_foreground_is_refused(self):
    for command in LONG_CHECKS:
      with self.subTest(command=command):
        result = run(command, timeout=600000)
        self.assertEqual(result.returncode, 2)
        self.assertIn("A long check blocks the session", result.stderr)

  def test_both_run_in_the_background(self):
    for command in WAIT_LOOPS + LONG_CHECKS:
      with self.subTest(command=command):
        self.assertEqual(run(command, run_in_background=True).returncode, 0)

  def test_every_other_command_runs(self):
    for command in ALLOWED:
      with self.subTest(command=command):
        self.assertEqual(run(command).returncode, 0)

  def test_other_tools_and_bad_input_run(self):
    self.assertEqual(run(LONG_CHECKS[0], tool="Write").returncode, 0)
    result = subprocess.run([str(GUARD)], input="not json", capture_output=True, text=True)
    self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
  unittest.main()

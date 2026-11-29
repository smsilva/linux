"""claude-anchored-session: --agent starts the session under that agent name (agent --name), and refuses a name
another live session holds before opening any window."""

import os
import pathlib
import subprocess
import tempfile
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
SCRIPT = BIN / "claude-anchored-session"


class ClaudeAnchoredSession(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    root = pathlib.Path(folder.name)
    self.calls = root / "calls"
    fake = root / "fake-bin"
    fake.mkdir()
    # A fake tmux: new-window records its arguments, one per line, and capture-pane shows Remote Control on.
    (fake / "tmux").write_text(
      "#!/bin/sh\n"
      'case "$1" in\n'
      f'  new-window) printf "%s\\n" "$@" > "{self.calls}"; echo "main:7 %70" ;;\n'
      '  capture-pane) echo "/remote-control is active https://claude.ai/code/session_abc123" ;;\n'
      "esac\n")
    (fake / "tmux").chmod(0o755)
    # agent-name is the real one (the script puts its own folder first on the PATH), with a state of its own.
    self.environment = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "TMUX": "fake",
                        "AGENT_NAME_STATE_DIR": str(root / "agent-names")}
    self.directory = root

  def run_script(self, *arguments):
    return subprocess.run([str(SCRIPT), "--directory", str(self.directory), *arguments], env=self.environment,
                          capture_output=True, text=True, timeout=30)

  def test_agent_passes_the_name_to_agent(self):
    result = self.run_script("--agent", "ishtar")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("url: https://claude.ai/code/session_abc123", result.stdout)
    arguments = self.calls.read_text().splitlines()
    self.assertIn("AGENT_REQUESTED_NAME=ishtar", arguments)
    self.assertIn("${AGENT_REQUESTED_NAME:+--name", arguments[-1])

  def test_without_agent_no_name_is_requested(self):
    result = self.run_script()
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("AGENT_REQUESTED_NAME=", self.calls.read_text())

  def test_a_name_held_by_a_live_session_is_refused(self):
    subprocess.run([str(BIN / "agent-name"), "acquire", "--session-id", "held-session", "--pid", str(os.getpid()),
                    "--name", "ishtar", "--exact"], env=self.environment, check=True, capture_output=True)
    result = self.run_script("--agent", "ishtar")
    self.assertEqual(result.returncode, 1)
    self.assertIn("The agent name ishtar is held by another session", result.stderr)
    self.assertFalse(self.calls.exists())


if __name__ == "__main__":
  unittest.main()

"""claude-anchored-session: --agent starts the session under that agent name (agent --name), and refuses a name
another live session holds before opening any window; --title travels to agent --title, and a title longer than a line
of two or three words opens no window; the first prompt is --prompt's text, even when it names a file, or
the content of the file --prompt-file gives."""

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

  def test_title_passes_to_agent(self):
    result = self.run_script("--title", "user onboarding")
    self.assertEqual(result.returncode, 0, result.stderr)
    arguments = self.calls.read_text().splitlines()
    self.assertIn("AGENT_TITLE=user onboarding", arguments)
    self.assertIn("${AGENT_TITLE:+--title", arguments[-1])

  def test_a_long_title_opens_no_window(self):
    result = self.run_script("--title", "a title far longer than two or three words can be")
    self.assertEqual(result.returncode, 1)
    self.assertIn("at most 40 characters", result.stderr)
    self.assertFalse(self.calls.exists())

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

  def first_prompt(self):
    """The AGENT_FIRST_PROMPT the window got: tmux's -e value, which may span several lines."""
    text = self.calls.read_text()
    start = text.index("AGENT_FIRST_PROMPT=") + len("AGENT_FIRST_PROMPT=")
    end = text.index("\n-c\n", start)
    return text[start:end]

  def test_a_prompt_that_is_not_a_file_is_its_text(self):
    result = self.run_script("--prompt", "Continue issue #123")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.first_prompt(), "Continue issue #123")

  def test_a_prompt_that_names_a_file_stays_its_text(self):
    prompt = self.directory / "handover.md"
    prompt.write_text("a secret the prompt must not carry\n")
    result = self.run_script("--prompt", str(prompt))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.first_prompt(), str(prompt))

  def test_prompt_file_is_its_content(self):
    prompt = self.directory / "handover.md"
    prompt.write_text("Follow your session prompt.\n")
    result = self.run_script("--prompt-file", str(prompt))
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.first_prompt(), "Follow your session prompt.")

  def test_prompt_file_that_does_not_exist_is_refused(self):
    result = self.run_script("--prompt-file", str(self.directory / "missing.md"))
    self.assertEqual(result.returncode, 1)
    self.assertIn("No such readable file", result.stderr)
    self.assertFalse(self.calls.exists())

  def test_prompt_and_prompt_file_together_are_refused(self):
    result = self.run_script("--prompt", "text", "--prompt-file", "/dev/null")
    self.assertEqual(result.returncode, 1)
    self.assertIn("Give the first prompt once", result.stderr)


if __name__ == "__main__":
  unittest.main()

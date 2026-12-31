"""claude-anchored-session: --agent starts the session under that agent name (agent --name), and refuses a name
another live session holds before opening any window; --title travels to agent --title, and a title longer than a line
of two or three words opens no window; the first prompt is --prompt's text, even when it names a file, or
the content of the file --prompt-file gives. The session starts in a Nereus room, the one named or the first with agents in it,
and without one when there is none to join."""

import json
import os
import pathlib
import shutil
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
      f'  display-message) cat "{root}/state" ;;\n'
      "esac\n")
    (fake / "tmux").chmod(0o755)
    # A fake nereus answers for the rooms and records what it was asked.
    (fake / "nereus").write_text(
      "#!/bin/sh\n"
      f'echo "$*" >> "{root}/asked"\n'
      '[ -z "$FAKE_NO_API" ] || exit 1\n'
      'case "$*" in\n'
      '  "mcp local name") echo nereus-local ;;\n'
      f'  "rooms list --output json") cat "{root}/rooms" ;;\n'
      f'  "rooms peer list --output json") cat "{root}/peers" ;;\n'
      "esac\n")
    (fake / "nereus").chmod(0o755)
    (root / "home").mkdir()
    # agent-name is the real one (the script puts its own folder first on the PATH), with a state of its own.
    self.environment = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "TMUX": "fake",
                        "AGENT_NAME_STATE_DIR": str(root / "agent-names")}
    self.environment["HOME"] = str(root / "home")
    self.directory = root
    self.write("home/.claude.json", json.dumps({"mcpServers": {"nereus-local": {}}}))
    self.write("rooms", json.dumps([{"metadata": {"name": name}} for name in ("ops", "nereus", "billing")]))
    self.peers(("wendy", "nereus", "Ready"))
    self.write("state", "wakes")

  def write(self, name, text):
    (self.directory / name).write_text(text)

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

  def test_a_last_semicolon_does_not_end_the_command_of_tmux(self):
    result = self.run_script("--prompt", "run a; then b;")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.first_prompt(), "run a; then b\\;")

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

  # The room

  def peers(self, *peers):
    """The peers "nereus rooms peer list" gives: (agent, room, phase) each."""
    self.write("peers", json.dumps([{"spec": {"agent": agent, "rooms": [room]}, "status": {"phase": phase}}
                                    for agent, room, phase in peers]))

  def room_asked(self):
    """The room the window got, None for none."""
    found = [line for line in self.calls.read_text().splitlines() if line.startswith("AGENT_ROOM=")]
    return found[0].removeprefix("AGENT_ROOM=") if found else None

  def test_the_first_room_with_agents_is_the_default(self):
    self.peers(("wendy", "nereus", "Ready"), ("ellie", "ops", "Ready"), ("gone", "billing", "Lost"))
    result = self.run_script("--model", "opus", "--prompt", "Continue issue #123")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.room_asked(), "nereus")
    self.assertIn("room: nereus", result.stdout)
    arguments = self.calls.read_text().splitlines()
    self.assertIn('${AGENT_ROOM:+--room "${AGENT_ROOM}" "${AGENT_ROOM_WAKE}" --room-optional}', arguments[-1])
    self.assertIn("AGENT_ROOM_WAKE=--from-room", arguments)
    self.assertIn("AGENT_MODEL=opus", arguments)
    self.assertEqual(self.first_prompt(), "Continue issue #123")

  def test_the_session_itself_does_not_make_a_room_one_with_agents(self):
    self.peers(("ishtar", "billing", "Ready"), ("wendy", "nereus", "Ready"))
    result = self.run_script("--agent", "ishtar")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.room_asked(), "nereus")

  def test_a_room_named_is_joined_even_empty(self):
    for form in (["--room", "ops"], ["-j", "ops"]):
      with self.subTest(form=form):
        result = self.run_script(*form)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.room_asked(), "ops")

  def test_a_room_named_that_does_not_exist_opens_no_window(self):
    for room, words in (("missing", "No such room: missing"), ("$(touch x)", "Not a room's name")):
      with self.subTest(room=room):
        result = self.run_script("--room", room)
        self.assertEqual(result.returncode, 1)
        self.assertIn(words, result.stderr)
        self.assertFalse(self.calls.exists())

  def test_from_travels_to_agent(self):
    self.write("state", "waits")
    result = self.run_script("--from", "ana")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("AGENT_ROOM_WAKE=--from=ana", self.calls.read_text().splitlines())
    self.assertIn("nereus rooms wait --from ana", result.stdout)

  def test_the_window_gives_agent_every_value_as_text(self):
    """The window's command, run with a fake agent that records its arguments."""
    values = {"AGENT_REQUESTED_NAME": "ishtar", "AGENT_TITLE": "--from-room", "AGENT_ROOM": "nereus",
              "AGENT_ROOM_WAKE": "--from=ana", "AGENT_MODEL": "opus", "AGENT_FIRST_PROMPT": "--from-room"}
    self.assertEqual(self.run_script().returncode, 0)
    command = self.calls.read_text().splitlines()[-1].replace("bash -lc", "bash -c").replace("; exec bash", "")
    agent = self.directory / "fake-bin" / "agent"
    agent.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.directory}/agent-calls"\n')
    agent.chmod(0o755)
    subprocess.run(["bash", "-c", command], env=self.environment | values, check=True, timeout=30)
    self.assertEqual((self.directory / "agent-calls").read_text().splitlines(),
                     ["--name", "ishtar", "--title", "--from-room", "--room", "nereus", "--from=ana", "--room-optional",
                      "--model=opus", "--", "--from-room"])

  def test_an_empty_or_repeated_option_of_the_room_opens_no_window(self):
    for arguments in (["--room", ""], ["--room", "ops", "--room", "nereus"], ["--from", "ana", "--from", "bia"],
                      ["--model", "--from-room"]):
      with self.subTest(arguments=arguments):
        result = self.run_script(*arguments)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.calls.exists())

  def test_from_out_of_shape_or_with_no_room_opens_no_window(self):
    for arguments in (["--from", "a;b"], ["--from", ""], ["--from", "ana", "--no-room"]):
      with self.subTest(arguments=arguments):
        result = self.run_script(*arguments)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--from", result.stderr)
        self.assertFalse(self.calls.exists())

  def test_no_room_asks_nereus_nothing(self):
    result = self.run_script("--no-room")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIsNone(self.room_asked())
    self.assertEqual(result.stderr, "")
    self.assertFalse((self.directory / "asked").exists())

  def test_room_and_no_room_together_are_refused(self):
    result = self.run_script("--room", "ops", "--no-room")
    self.assertEqual(result.returncode, 1)
    self.assertIn("--room or --no-room", result.stderr)
    self.assertFalse(self.calls.exists())

  def assert_starts_without_a_room(self, why, *arguments):
    result = self.run_script(*arguments)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIsNone(self.room_asked())
    self.assertEqual(result.stderr, f"Starting without a room: {why}.\n")
    self.assertNotIn("room:", result.stdout)

  def test_no_room_with_agents_starts_without_one(self):
    self.peers(("gone", "nereus", "Lost"))
    self.assert_starts_without_a_room("no room has agents in it")
    self.write("rooms", "[]")
    self.assert_starts_without_a_room("no room has agents in it")

  def test_an_api_that_fails_starts_without_a_room(self):
    self.environment["FAKE_NO_API"] = "1"
    for arguments in ([], ["--room", "ops"]):
      with self.subTest(arguments=arguments):
        self.assert_starts_without_a_room("nereus did not list the rooms (its login or the API)", *arguments)

  def test_no_nereus_starts_without_a_room(self):
    # A PATH with what the scripts call, and no nereus
    tools = self.directory / "tools"
    tools.mkdir()
    for name in ("bash", "sh", "cat", "awk", "grep", "tail", "sleep", "realpath", "python3", "jq", "env", "tr", "sed", "timeout"):
      (tools / name).symlink_to(shutil.which(name))
    (tools / "tmux").symlink_to(self.directory / "fake-bin" / "tmux")
    self.environment["PATH"] = str(tools)
    self.assert_starts_without_a_room("nereus is not on the PATH")

  def test_the_local_server_is_registered_when_missing(self):
    self.write("home/.claude.json", "{}")
    result = self.run_script()
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("mcp local add", (self.directory / "asked").read_text())
    self.assertEqual(self.room_asked(), "nereus")

  def test_a_room_name_out_of_shape_is_never_picked(self):
    for name in ("a$(touch x)", "--file=/etc/passwd", "-v", "a b"):
      with self.subTest(name=name):
        self.write("rooms", json.dumps([{"metadata": {"name": name}}]))
        self.peers(("wendy", name, "Ready"))
        self.assert_starts_without_a_room("no room has agents in it")

  def test_a_room_the_window_did_not_join_is_said(self):
    for state, words in (("none", "The session started without the room nereus"),
                         ("untyped", "was not typed")):
      with self.subTest(state=state):
        self.write("state", state)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(words, result.stderr)
        self.assertIn("url: https://claude.ai/code/session_abc123", result.stdout)


if __name__ == "__main__":
  unittest.main()

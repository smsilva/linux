"""agent: --title shows the session as "<agent name>: <title>" in the Claude app (the --remote-control name), while
--name, the address other sessions use, stays the agent name alone; without --title the app shows the name."""

import os
import pathlib
import subprocess
import tempfile
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
SCRIPT = BIN / "agent"


class Agent(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    root = pathlib.Path(folder.name)
    self.calls = root / "calls"
    fake = root / "fake-bin"
    fake.mkdir()
    # A fake claude records its arguments, one per line.
    (fake / "claude").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.calls}"\n')
    (fake / "claude").chmod(0o755)
    # A fake nereus records its own, apart from claude's.
    self.joins = root / "joins"
    (fake / "nereus").write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{self.joins}"\n')
    (fake / "nereus").chmod(0o755)
    environment = {key: value for key, value in os.environ.items() if key not in ("TMUX", "TMUX_PANE", "AGENT_REMOTE")}
    self.environment = {**environment, "PATH": f"{fake}:{os.environ['PATH']}", "AGENT_TIP_CHANCE": "0",
                        "AGENT_NAME_STATE_DIR": str(root / "agent-names")}

  def run_agent(self, *arguments):
    return subprocess.run([str(SCRIPT), *arguments], env=self.environment, capture_output=True, text=True, timeout=30)

  def arguments(self):
    return self.calls.read_text().splitlines()

  def test_title_goes_to_the_remote_name_and_not_to_the_agent_name(self):
    result = self.run_agent("--name", "ishtar", "--title", "user onboarding")
    self.assertEqual(result.returncode, 0, result.stderr)
    arguments = self.arguments()
    self.assertEqual(arguments[arguments.index("--name") + 1], "ishtar")
    self.assertEqual(arguments[-2:], ["--remote-control", "ishtar: user onboarding"])
    self.assertNotIn("--title", arguments)

  def test_title_with_equals_sign(self):
    result = self.run_agent("--name", "ishtar", "--title=nereids install")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.arguments()[-1], "ishtar: nereids install")

  def test_short_option_is_the_title(self):
    result = self.run_agent("--name", "ishtar", "-t", "user onboarding")
    self.assertEqual(result.returncode, 0, result.stderr)
    arguments = self.arguments()
    self.assertEqual(arguments[-2:], ["--remote-control", "ishtar: user onboarding"])
    self.assertNotIn("-t", arguments)

  def test_short_option_without_value_fails(self):
    result = self.run_agent("--name", "ishtar", "-t")
    self.assertEqual(result.returncode, 1)
    self.assertIn("--title needs a few words", result.stderr)
    self.assertFalse(self.calls.exists())

  def test_without_title_the_remote_name_is_the_agent_name(self):
    result = self.run_agent("--name", "ishtar")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.arguments()[-2:], ["--remote-control", "ishtar"])

  def test_title_without_value_fails(self):
    result = self.run_agent("--name", "ishtar", "--title")
    self.assertEqual(result.returncode, 1)
    self.assertIn("--title needs a few words", result.stderr)
    self.assertFalse(self.calls.exists())

  def test_long_title_fails_before_claude(self):
    result = self.run_agent("--name", "ishtar", "--title", "a title far longer than two or three words can be")
    self.assertEqual(result.returncode, 1)
    self.assertIn("at most 40 characters", result.stderr)
    self.assertFalse(self.calls.exists())

  def test_local_run_ignores_the_title(self):
    result = self.run_agent("--name", "ishtar", "--title", "user onboarding", "--local")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("--remote-control", self.arguments())

  def test_room_opens_the_session_through_nereus(self):
    for form in (["-j", "billing"], ["--room", "billing"], ["--room=billing"]):
      with self.subTest(form=form):
        result = self.run_agent(*form, "--name", "ishtar", "--title", "user onboarding")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.joins.read_text().splitlines(),
                         ["rooms", "join", "billing", "--permission-mode", "bypassPermissions", "--name", "ishtar",
                          "--title", "user onboarding"])
        self.assertFalse(self.calls.exists())

  def test_room_without_a_name_leaves_the_choice_to_nereus(self):
    result = self.run_agent("--room", "--name", "ishtar")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.joins.read_text().splitlines(),
                     ["rooms", "join", "--permission-mode", "bypassPermissions", "--name", "ishtar", "--title", "room"])

  def test_room_without_a_title_keeps_remote_control_on(self):
    room = "a-room-with-a-name-longer-than-a-title-can-be"
    result = self.run_agent("--name", "ishtar", "--room", room)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.joins.read_text().splitlines()[-2:], ["--title", f"room {room}"[:40]])

  def test_local_room_has_no_title(self):
    result = self.run_agent("--room", "billing", "--local", "--title", "user onboarding")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("--title", self.joins.read_text().splitlines())

  def test_room_refuses_what_nereus_does_not_pass_on(self):
    for extra in (["--print", "hi"], ["billing", "fix the bug"], ["--continue", "fix the bug"], ["--resume", "abc", "fix the bug"]):
      with self.subTest(extra=extra):
        result = self.run_agent("--room", *extra)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--room takes only", result.stderr)
        self.assertFalse(self.joins.exists() or self.calls.exists())

  def test_room_goes_on_with_a_previous_session(self):
    for form, passed in ((["-r", "abc", "-j", "billing"], ["--resume", "abc"]), (["-j", "billing", "--resume", "abc"], ["--resume", "abc"]),
                         (["--resume=abc", "-j", "billing"], ["--resume", "abc"]), (["-c", "-j", "billing"], ["--continue"]),
                         (["--room", "billing", "--continue"], ["--continue"])):
      with self.subTest(form=form):
        result = self.run_agent("--name", "ishtar", *form)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.joins.read_text().splitlines(),
                         ["rooms", "join", "billing", "--permission-mode", "bypassPermissions", "--name", "ishtar",
                          "--title", "room billing", *passed])
        self.assertFalse(self.calls.exists())

  def test_room_needs_the_name_of_the_session_it_resumes(self):
    for form in (["-r", "abc", "-j", "billing"], ["-j", "billing", "--continue"]):
      with self.subTest(form=form):
        result = self.run_agent(*form)
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs --name", result.stderr)
        self.assertFalse(self.joins.exists() or self.calls.exists())

  def test_room_needs_the_session_to_resume(self):
    for form in (["-r", "-j", "billing"], ["-j", "billing", "--resume"], ["-j", "billing", "--resume="]):
      with self.subTest(form=form):
        result = self.run_agent(*form)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--resume with --room needs a session", result.stderr)
        self.assertFalse(self.joins.exists() or self.calls.exists())

  def test_help_shows_both_forms_of_every_option(self):
    for option in ("-h", "--help"):
      result = self.run_agent(option)
      self.assertEqual(result.returncode, 0, result.stderr)
      for forms in ("-c, --continue", "-r, --resume", "-n, --name", "-t, --title", "-j, --room", "-l, --local", "-p, --print",
                    "-h, --help"):
        self.assertIn(f"agent {forms}", result.stderr)
      self.assertFalse(self.calls.exists())

  def test_short_and_long_forms_do_the_same(self):
    pairs = ((["-c"], ["--continue"]), (["-r", "abc"], ["--resume", "abc"]), (["-l"], ["--local"]),
             (["-p", "hi"], ["--print", "hi"]))
    long_form = {"-c": "--continue", "-r": "--resume", "-p": "--print"}
    for short, long in pairs:
      with self.subTest(option=long[0]):
        calls = []
        for name_option, form in (("-n", short), ("--name", long)):
          result = self.run_agent(name_option, "ishtar", *form)
          self.assertEqual(result.returncode, 0, result.stderr)
          calls.append([long_form.get(argument, argument) for argument in self.arguments()])
        self.assertIn("ishtar", calls[0])
        self.assertEqual(calls[0], calls[1])


if __name__ == "__main__":
  unittest.main()

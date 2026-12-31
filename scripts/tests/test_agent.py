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

  def test_what_follows_two_dashes_is_the_prompt(self):
    for prompt in ("--from-room", "-n", "help", "- a list"):
      with self.subTest(prompt=prompt):
        result = self.run_agent("--name", "ishtar", "--model=opus", "--", prompt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.arguments(), ["--permission-mode", "bypassPermissions", "--name", "ishtar", "--model=opus",
                                            "--remote-control", "ishtar", "--", prompt])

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
    for extra in (["--print", "hi"], ["billing", "fix the bug", "and more"], ["billing", "--verbose"]):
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
      for forms in ("-c, --continue", "-r, --resume", "-n, --name", "-t, --title", "-j, --room", "-F, --from-room", "-f, --from", "-o, --room-optional", "-l, --local", "-p, --print",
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


# The screens of Claude Code, as tmux capture-pane gives them
FOOTER = "  ⏵⏵ bypass permissions on (shift+tab to cycle)\n"
CHANNELS = """  WARNING: Loading development channels
  Channels: server:nereus-local
  ❯ 1. I am using this for local development
    2. Exit
  enter to confirm · esc to cancel
"""
TRUST = """ Trust this folder?
 ❯ No, exit
   Yes, I trust this folder
 enter to confirm · esc to cancel
"""

ROOM_TMUX = r"""#!/bin/sh
case "$1" in
  capture-pane) cat "$FAKE/screen" ;;
  set-option) [ "$5" != @agent_room ] || echo "$6" > "$FAKE/state" ;;
  send-keys)
    if [ "$4" = -l ]; then
      echo "$5" >> "$FAKE/typed"
      echo "❯ $5" >> "$FAKE/screen"
    else
      echo Enter >> "$FAKE/typed"
      ! grep -q 'Loading development' "$FAKE/screen" || cp "$FAKE/footer" "$FAKE/screen"
    fi ;;
esac
"""

# The join becomes Claude Code, as the real one does, which lives until the helper beside it has said how it went
ROOM_NEREUS = r"""#!/bin/sh
case "$*" in
  "mcp local name") echo nereus-local ;;
  "rooms peer list --output json") echo "[{\"spec\": {\"agent\": \"ishtar\"}, \"status\": {\"phase\": \"Ready\", \"wakes\": \"$FAKE_WAKES\"}}]" ;;
  "rooms join "*)
    printf "%s\n" "$@" > "$FAKE/joins"
    echo "$ANTHROPIC_MODEL" > "$FAKE/model"
    [ -z "$FAKE_JOIN_FAILS" ] || exit 7
    while [ -n "$FAKE_JOIN_HANGS" ]; do /bin/sleep 0.02; done
    exec "$FAKE/session/claude" ;;
esac
"""

ROOM_SESSION = r"""#!/bin/sh
tries=0
while [ ! -s "$FAKE/state" ] && [ "$tries" -lt 500 ]; do /bin/sleep 0.02; tries=$((tries + 1)); done
"""


class AgentInRoom(unittest.TestCase):
  """agent --room in a tmux pane: the model goes in the environment, and the first prompt and the wait of --from-room are
  typed once Claude Code's prompt takes them, since "nereus rooms join" has no option for any of them."""

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = pathlib.Path(folder.name)
    fake = self.root / "fake-bin"
    for each in (fake, self.root / "session"):
      each.mkdir()
    for path, text in ((fake / "tmux", ROOM_TMUX), (fake / "nereus", ROOM_NEREUS), (self.root / "session" / "claude", ROOM_SESSION),
                       (fake / "sleep", "#!/bin/sh\n/bin/sleep 0.02\n"),
                       (fake / "claude", '#!/bin/sh\nprintf "%s\\n" "$@" > "$FAKE/calls"\n')):
      path.write_text(text)
      path.chmod(0o755)
    (self.root / "screen").write_text(CHANNELS)
    (self.root / "footer").write_text(FOOTER + "  /remote-control is active\n")
    environment = {key: value for key, value in os.environ.items() if key not in ("AGENT_REMOTE", "ANTHROPIC_MODEL", "AGENT_NAME")}
    self.environment = {**environment, "PATH": f"{fake}:{os.environ['PATH']}", "FAKE": str(self.root), "FAKE_WAKES": "no",
                        "TMUX": "fake", "TMUX_PANE": "%70", "AGENT_TIP_CHANCE": "0", "TMPDIR": str(self.root),
                        "AGENT_NAME_STATE_DIR": str(self.root / "agent-names")}

  def run_agent(self, *arguments, **environment):
    return subprocess.run([str(SCRIPT), "--name", "ishtar", *arguments], env=self.environment | environment,
                          capture_output=True, text=True, timeout=60)

  def read(self, name):
    path = self.root / name
    return path.read_text() if path.exists() else ""

  def lines_typed(self):
    """What was typed, without the key that accepts the channels warning and the Enter after each line."""
    keys = self.read("typed").splitlines()
    self.assertEqual(keys[0], "Enter")
    self.assertEqual(keys[2::2], ["Enter"] * len(keys[1::2]))
    return keys[1::2]

  def test_the_model_goes_in_the_environment(self):
    for form in (["--model", "opus"], ["--model=opus"]):
      with self.subTest(form=form):
        (self.root / "state").write_text("over\n")
        result = self.run_agent("--room", "nereus", *form)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read("model").strip(), "opus")
        self.assertNotIn("--model", self.read("joins"))

  def test_the_first_prompt_is_typed_after_the_warning(self):
    for prompt in ("Continue issue #123", "/next 123"):
      with self.subTest(prompt=prompt):
        self.setUp()
        result = self.run_agent("--room", "nereus", prompt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.lines_typed(), [prompt])
        self.assertNotIn(prompt, self.read("joins"))

  def test_a_prompt_the_keyboard_would_change_goes_in_a_file(self):
    for prompt in ("first line\nsecond line", "!rm x", "read @README.md", "? what", "x" * 400, "ends in \\"):
      with self.subTest(prompt=prompt):
        self.setUp()
        # The prompt's file goes with the session, so it is read as the line that names it is typed
        (self.root / "fake-bin" / "tmux").write_text(ROOM_TMUX.replace(
          'echo "$5" >> "$FAKE/typed"', 'echo "$5" >> "$FAKE/typed"; cat "$FAKE"/agent-prompt.* > "$FAKE/prompt"'))
        result = self.run_agent("--room", "nereus", prompt)
        self.assertEqual(result.returncode, 0, result.stderr)
        line, = self.lines_typed()
        self.assertRegex(line, r"^Your first prompt is in the file \S+/agent-prompt\.\w+: ")
        self.assertEqual(self.read("prompt"), prompt + "\n")
        self.assertEqual(list(self.root.glob("agent-prompt.*")), [])

  def test_from_room_asks_for_the_wait_after_the_prompt(self):
    result = self.run_agent("--room", "nereus", "--from-room", "Continue issue #123")
    self.assertEqual(result.returncode, 0, result.stderr)
    prompt, wait = self.lines_typed()
    self.assertEqual(prompt, "Continue issue #123")
    self.assertIn("nereus rooms wait --from-room", wait)
    self.assertEqual(self.read("state").strip(), "waits")

  def test_from_room_types_nothing_when_the_join_wakes_the_session(self):
    result = self.run_agent("--room", "nereus", "--from-room", FAKE_WAKES="ask")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.lines_typed(), [])
    self.assertEqual(self.read("state").strip(), "wakes")

  def test_from_leaves_the_wait_of_that_login_as_the_one_wake(self):
    for form in (["--from", "ana"], ["-f", "ana"], ["--from=ana"]):
      with self.subTest(form=form):
        self.setUp()
        result = self.run_agent("--room", "nereus", *form, FAKE_WAKES="ask")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--no-wake", self.read("joins").splitlines())
        line, = self.lines_typed()
        self.assertIn("`nereus rooms wait --from ana`", line)
        self.assertNotIn("--from-room", line)

  def test_a_prompt_that_looks_like_an_option_changes_nothing(self):
    # The prompt's file goes with the session, so it is read as the line that names it is typed
    (self.root / "fake-bin" / "tmux").write_text(ROOM_TMUX.replace(
      'echo "$5" >> "$FAKE/typed"', 'echo "$5" >> "$FAKE/typed"; cat "$FAKE"/agent-prompt.* > "$FAKE/prompt"'))
    for prompt in ("--from-room", "--room=other", "-n"):
      with self.subTest(prompt=prompt):
        for name, text in (("screen", CHANNELS), ("typed", ""), ("state", "")):
          (self.root / name).write_text(text)
        result = self.run_agent("--room", "nereus", "--from", "ana", "--", prompt)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--no-wake", self.read("joins").splitlines())
        self.assertEqual(self.read("joins").splitlines()[2], "nereus")
        file_line, wait = self.lines_typed()
        self.assertIn("Your first prompt is in the file", file_line)
        self.assertEqual(self.read("prompt"), prompt + "\n")
        self.assertIn("`nereus rooms wait --from ana`", wait)

  def test_the_fallback_keeps_the_prompt_as_text(self):
    result = self.run_agent("--room", "nereus", "--from", "ana", "--room-optional", "--", "--from-room", FAKE_JOIN_FAILS="1")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.read("calls").splitlines()[-2:], ["--", "--from-room"])

  def test_an_option_of_the_room_given_twice_joins_nothing(self):
    for form in (["--room", "ops"], ["--room=ops"], ["--from", "ana", "--from", "bia"], ["--from=ana", "-f", "bia"],
                 ["--from-room", "-F"], ["--from-room", "--from", "ana"]):
      with self.subTest(form=form):
        result = self.run_agent("--room", "nereus", *form)
        self.assertEqual(result.returncode, 1)
        self.assertIn("give one", result.stderr)
        self.assertEqual(self.read("joins"), "")

  def test_an_empty_value_joins_nothing(self):
    for form in (["--room", ""], ["--room="], ["--room", "nereus", ""], ["--room", "nereus", "--from-room", ""],
                 ["--room", "nereus", "--", ""]):
      with self.subTest(form=form):
        result = self.run_agent(*form)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.read("joins") + self.read("calls"), "")

  def test_the_wake_of_the_join_stays_on_without_from(self):
    result = self.run_agent("--room", "nereus", "--from-room", FAKE_WAKES="ask")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertNotIn("--no-wake", self.read("joins"))

  def test_from_takes_one_login_and_not_with_from_room(self):
    for form, words in ((["--from"], "needs a login"), (["--from="], "needs a login"), (["--from", ""], "needs a login"),
                        (["--from=", "--from-room"], "needs a login"), (["--from", "a`id`"], "needs a login"),
                        (["--from", "ana", "--from-room"], "one of the two")):
      with self.subTest(form=form):
        result = self.run_agent("--room", "nereus", *form)
        self.assertEqual(result.returncode, 1)
        self.assertIn(words, result.stderr)
        self.assertEqual(self.read("joins"), "")

  def test_another_dialog_gets_no_key(self):
    (self.root / "screen").write_text(TRUST)
    result = self.run_agent("--room", "nereus", "--from-room", "Continue issue #123")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.read("typed"), "")
    self.assertEqual(self.read("state").strip(), "untyped")

  def test_a_room_not_joined_ends_the_run(self):
    result = self.run_agent("--room", "nereus", "Continue issue #123", FAKE_JOIN_FAILS="1")
    self.assertEqual(result.returncode, 7)
    self.assertEqual(self.read("calls"), "")

  def test_an_optional_room_not_joined_starts_the_session_without_it(self):
    for broken in ("FAKE_JOIN_FAILS", "FAKE_JOIN_HANGS"):
      with self.subTest(broken=broken):
        self.setUp()
        result = self.run_agent("--room", "nereus", "--from-room", "--room-optional", "--model", "opus", "Continue issue #123",
                                **{broken: "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("the room nereus was not joined; starting without a room", result.stderr)
        self.assertEqual(self.read("calls").splitlines(),
                         ["--permission-mode", "bypassPermissions", "--name", "ishtar", "--model", "opus", "Continue issue #123",
                          "--remote-control", "ishtar"])
        self.assertEqual(self.read("typed"), "")
        self.assertEqual(self.read("state").strip(), "none")

  def test_what_is_typed_needs_a_tmux_pane(self):
    del self.environment["TMUX_PANE"]
    for extra in (["Continue issue #123"], ["--from-room"]):
      with self.subTest(extra=extra):
        result = self.run_agent("--room", "nereus", *extra)
        self.assertEqual(result.returncode, 1)
        self.assertIn("needs a tmux pane", result.stderr)
        self.assertEqual(self.read("joins"), "")

  def test_a_name_no_room_has_joins_nothing(self):
    result = self.run_agent("--room", "fix the bug")
    self.assertEqual(result.returncode, 1)
    self.assertIn("not a room's name", result.stderr)
    self.assertEqual(self.read("joins"), "")

  def test_the_options_of_a_room_need_one(self):
    for option, *value in (["--from-room"], ["--from", "ana"], ["--room-optional"]):
      with self.subTest(option=option):
        result = self.run_agent(option, *value)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{option} needs --room", result.stderr)
        self.assertEqual(self.read("calls"), "")


if __name__ == "__main__":
  unittest.main()

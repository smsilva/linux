"""claude-room-rejoin: outside, it checks the room and opens one window that runs itself with --inside; it changes nothing
on --dry-run, on a value it refuses or on a room it cannot read. Inside, it ends the agent's session only with
--end-session and only while idle, joins under the same name, accepts the development channels warning and no other
dialog, hands over the prompt that very session left, and starts agent in its place when the join gets nowhere. The title
the ended session showed in the Claude app, "<agent>: <title>", is kept in the new one's environment, never typed in it."""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
SCRIPT = BIN / "claude-room-rejoin"

# The screens of Claude Code 2.1.357, as tmux capture-pane gives them
FOOTER = "  ⏵⏵ bypass permissions on (shift+tab to cycle)\n"
BUSY = "  ⏵⏵ bypass permissions on · esc to interrupt\n"
CHANNELS = """  WARNING: Loading development channels
  Channels: server:nereus-local
  ❯ 1. I am using this for local development
    2. Exit
  enter to confirm · esc to cancel
"""
BYPASS = """  WARNING: Claude Code running in Bypass Permissions mode
  ❯ No, exit
    Yes, I accept
  enter to confirm · esc to cancel
"""
TRUST = """ Trust this folder?
 ❯ No, exit
   Yes, I trust this folder
 enter to confirm · esc to cancel
"""

# %70 is the script's window, %5 the one of the session to end
TMUX = r"""#!/bin/sh
echo "tmux $*" >> "$FAKE/calls"
case "$1" in
  new-window) echo "window: main:7 pane: %70" ;;
  display-message) echo "${FAKE_WIDTH:-184}" ;;
  list-panes) cat "$FAKE/panes" ;;
  capture-pane) case "$*" in *%5) cat "$FAKE/old-screen" ;; *) cat "$FAKE/screen" ;; esac ;;
  send-keys)
    if [ "$4" = -l ]; then
      echo "$5" > "$FAKE/typed"
      [ -n "$FAKE_DIALOG" ] && cp "$FAKE/dialog" "$FAKE/screen" || echo "❯ $5" >> "$FAKE/screen"
    elif grep -q 'Loading development' "$FAKE/screen"; then
      cp "$FAKE/footer" "$FAKE/screen"
    elif grep -q '^/remote-control' "$FAKE/typed" && [ -z "$FAKE_NO_REMOTE" ]; then
      echo "  /remote-control is active" >> "$FAKE/screen"
    fi ;;
esac
"""

# The join lives until the script's helper beside it is done, as a session outlives the keys typed at its start
NEREUS = r"""#!/bin/sh
case "$*" in *--help) [ -z "$FAKE_JOIN_TITLES" ] || echo "  -t, --title <str>  what it is about"; exit 0 ;; esac
if [ "$*" = "mcp local name" ]; then [ -n "$FAKE_SERVER_NAME" ] || exit 2; echo "$FAKE_SERVER_NAME"; exit 0; fi
echo "nereus $*" >> "$FAKE/calls"
case "$2" in
  get|list) [ -z "$FAKE_NO_ROOM" ] || { echo "no room" >&2; exit 1; } ;;
  join)
    [ -z "$AGENT_TITLE" ] || echo "the join's AGENT_TITLE: $AGENT_TITLE" >> "$FAKE/calls"
    [ -z "$FAKE_JOIN_FAILS" ] || exit 7
    [ -z "$FAKE_BRIDGE" ] || { mkdir -p "$HOME/.claude/sessions"; echo '{"bridgeSessionId": "session_1"}' > "$HOME/.claude/sessions/$PPID.json"; }
    while [ "$(pgrep -P "$PPID" | wc -l)" -gt 1 ]; do /bin/sleep 0.02; done
    [ -z "$FAKE_EDITED" ] || echo 'echo leftover >> "$FAKE/calls"' >> "$FAKE_EDITED" ;;
esac
"""

# No waiting, but for the session's slower hook
SLEEP = """#!/bin/sh
[ ! -e "$PROMPTS/late" ] || /bin/sleep 0.05
"""

# A session: on SIGTERM one SessionEnd hook frees the name, and a slower one records the prompt it archived
SESSION = r"""
trap 'touch "$PROMPTS/late"; agent-name release --session-id held-session; [ -z "$FAKE_TAKER" ] || agent-name acquire --session-id taker --pid "$FAKE_TAKER" --name enid --exact; /bin/sleep 0.2; [ -n "$FAKE_NO_RECORD" ] || printf "session_id=held-session\narchive=%s\nstarted=1\n" "$ARCHIVE" > "$PROMPTS/enid.ended"; rm "$PROMPTS/late"; exit 0' TERM
echo ready
while :; do /bin/sleep 0.02; done
"""


class ClaudeRoomRejoin(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = pathlib.Path(folder.name).resolve()
    self.home = self.root / "home"
    self.home.mkdir()
    self.register(True)
    self.directory = self.root / "reef"
    subprocess.run(["git", "init", "--quiet", str(self.directory)], check=True, capture_output=True)
    self.prompts = self.directory / ".git" / "session-prompts"
    self.prompts.mkdir()
    (self.prompts / "enid.md").write_text("prompt\n")
    self.archive = self.root / "enid-2026-12-23.md"
    self.archive.write_text("prompt\n")
    fake = self.root / "fake-bin"
    fake.mkdir()
    self.write("panes", "")
    self.write("typed", "")
    self.write("footer", FOOTER)
    self.write("screen", CHANNELS)
    self.write("old-screen", FOOTER)
    for name, body in (("tmux", TMUX), ("nereus", NEREUS), ("sleep", SLEEP),
                       ("claude", '#!/bin/sh\necho "claude $*" >> "$FAKE/calls"\n')):
      (fake / name).write_text(body)
      (fake / name).chmod(0o755)
    # agent and agent-name are the real ones (the script puts its own folder first on the PATH), with a state of their own.
    self.environment = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(self.home), "FAKE": str(self.root),
                        "TMUX": "fake", "TMUX_PANE": "%70", "AGENT_NAME_STATE_DIR": str(self.root / "agent-names"),
                        "AGENT_TIP_CHANCE": "0", "ARCHIVE": str(self.archive), "PROMPTS": str(self.prompts)}
    for name in ("AGENT_NAME", "AGENT_REMOTE", "AGENT_TITLE"):
      self.environment.pop(name, None)

  def write(self, name, text):
    (self.root / name).write_text(text)

  def register(self, registered, name="nereus-local"):
    servers = {name: {}} if registered else {}
    (self.home / ".claude.json").write_text(json.dumps({"mcpServers": servers}))

  def hold_session(self, *arguments, opened_with=None, named=None):
    """A live session of enid in the pane %5: started with these arguments, opened with that title in its environment,
    and named so in Claude Code's own file of the session."""
    environment = self.environment | ({"AGENT_TITLE": opened_with} if opened_with else {})
    session = subprocess.Popen(["bash", "-c", SESSION, "claude", *arguments], env=environment, stdout=subprocess.PIPE, text=True)
    session.stdout.readline()
    self.addCleanup(session.stdout.close)
    # Waited for at once: a zombie would still count as alive
    waiter = threading.Thread(target=session.wait)
    waiter.start()
    self.addCleanup(waiter.join)
    self.addCleanup(lambda: session.poll() is None and session.kill())
    subprocess.run([str(BIN / "agent-name"), "acquire", "--session-id", "held-session", "--pid", str(session.pid), "--name",
                    "enid", "--exact"], env=self.environment, check=True, capture_output=True)
    self.write("panes", f"1 %1\n{session.pid} %5\n")
    if named is not None:
      sessions = self.home / ".claude" / "sessions"
      sessions.mkdir(parents=True, exist_ok=True)
      (sessions / f"{session.pid}.json").write_text(json.dumps({"pid": session.pid, "sessionId": "held-session", "name": named}))
    return session

  def run_script(self, *arguments, agent="enid"):
    return subprocess.run([str(SCRIPT), "--agent", agent, "--room", "nereus", "--directory", str(self.directory), *arguments],
                          env=self.environment, capture_output=True, text=True, timeout=60)

  def starting(self, prefix):
    calls = self.root / "calls"
    return [call for call in calls.read_text().splitlines() if call.startswith(prefix)] if calls.exists() else []

  def typed(self):
    return [call.split(" -l ", 1)[1] for call in self.starting("tmux send-keys") if " -l " in call]

  def changes(self):
    """What was called apart from reading a screen, the panes or a room."""
    reads = ("tmux capture-pane", "tmux list-sessions", "tmux display-message", "tmux list-panes", "nereus rooms get")
    return [call for call in self.starting("") if not call.startswith(reads)]

  # Outside

  def test_dry_run_changes_nothing(self):
    self.register(False)
    self.hold_session()
    result = self.run_script("--dry-run")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("would run: nereus mcp local add", result.stdout)
    self.assertIn("would wait: up to 7200s for the session of enid to end", result.stdout)
    self.assertIn("nereus rooms join nereus --name enid --permission-mode bypassPermissions --tmux", result.stdout)
    self.assertEqual(self.starting(""), [])

  def test_a_value_out_of_shape_opens_no_window(self):
    for arguments, message in (({"agent": "enid;id"}, "give the agent's name"), ({}, "not a permission mode: none")):
      with self.subTest(message=message):
        result = self.run_script(*([] if arguments else ["--permission-mode", "none"]), **arguments)
        self.assertEqual(result.returncode, 1)
        self.assertIn(message, result.stderr)
        self.assertEqual(self.starting(""), [])

  def test_a_room_that_is_not_read_changes_nothing(self):
    self.environment["FAKE_NO_ROOM"] = "1"
    session = self.hold_session()
    result = self.run_script("--end-session")
    self.assertEqual(result.returncode, 1)
    self.assertIn("nothing changed", result.stderr)
    self.assertEqual(self.changes(), [])
    self.assertIsNone(session.poll())

  def test_the_window_runs_the_script_inside_and_asks_for_the_exit(self):
    self.hold_session()
    result = self.run_script()
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("type /exit in the session of enid", result.stdout)
    windows = self.starting("tmux new-window")
    self.assertEqual(len(windows), 1)
    self.assertIn("-n enid-rejoin ", windows[0])
    self.assertIn(f"--inside --agent enid --directory {self.directory} --permission-mode bypassPermissions --wait 7200 "
                  "--room nereus ;", windows[0])

  def test_the_options_travel_to_the_window(self):
    result = self.run_script("--permission-mode", "auto", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("--permission-mode auto --wait 7200 --room nereus --end-session ;", self.starting("tmux new-window")[0])

  def test_the_local_server_is_registered_when_missing(self):
    self.register(False)
    result = self.run_script()
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.starting("nereus mcp local add"), ["nereus mcp local add"])

  def test_the_server_is_looked_for_under_its_chosen_name(self):
    self.environment["FAKE_SERVER_NAME"] = "triton-agent"
    result = self.run_script()
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.starting("nereus mcp local add"), ["nereus mcp local add"])
    (self.root / "calls").unlink()
    self.register(True, "triton-agent")
    self.assertEqual(self.run_script().returncode, 0)
    self.assertEqual(self.starting("nereus mcp local add"), [])

  def test_the_warning_of_the_chosen_name_gets_its_key(self):
    self.environment["FAKE_SERVER_NAME"] = "triton-agent"
    self.write("screen", CHANNELS.replace("nereus-local", "triton-agent"))
    result = self.run_script("--inside")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("tmux send-keys -t %70 Enter", self.starting("tmux send-keys"))

  # Inside: the end of the old session

  def test_without_end_session_a_live_session_is_left_alone(self):
    session = self.hold_session()
    result = self.run_script("--inside", "--wait", "0")
    self.assertEqual(result.returncode, 1)
    self.assertIn("did not end in 0s: nothing started", result.stderr)
    self.assertEqual(self.changes(), [])
    self.assertIsNone(session.poll())

  def test_a_busy_session_or_one_with_a_dialog_open_is_not_ended(self):
    session = self.hold_session()
    for screen in ("  esc to interrupt\n" + BUSY, BYPASS):
      with self.subTest(screen=screen):
        self.write("old-screen", screen)
        result = self.run_script("--inside", "--end-session", "--wait", "1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("nothing started", result.stderr)
        self.assertEqual(self.changes(), [])
        self.assertIsNone(session.poll())

  def test_words_of_the_conversation_do_not_make_it_busy(self):
    self.hold_session()
    self.write("old-screen", "● it says esc to interrupt\n" + FOOTER)
    result = self.run_script("--inside", "--end-session", "--wait", "20")
    self.assertEqual(result.returncode, 0, result.stderr)

  def test_a_session_in_a_narrow_pane_is_not_ended(self):
    self.environment["FAKE_WIDTH"] = "60"
    session = self.hold_session()
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 1)
    self.assertIn("too narrow", result.stderr)
    self.assertIsNone(session.poll())

  def test_a_session_in_no_pane_is_not_ended(self):
    session = self.hold_session()
    self.write("panes", "999999999 %5\n")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 1)
    self.assertIn("in no tmux pane", result.stderr)
    self.assertIsNone(session.poll())

  def test_another_session_that_takes_the_name_is_not_ended(self):
    self.hold_session()
    self.write("old-screen", BUSY)
    # An agent-name whose second answer gives the name to another process
    (self.root / "fake-bin" / "agent-name").write_text(
      '#!/bin/sh\n[ -e "$FAKE/seen" ] && pid=102 || pid=101\ntouch "$FAKE/seen"\necho "enid s $pid alive now"\n')
    (self.root / "fake-bin" / "agent-name").chmod(0o755)
    copy = self.root / "claude-room-rejoin"
    shutil.copy(SCRIPT, copy)
    self.environment["PATH"] += f":{BIN}"
    self.write("panes", "101 %5\n")
    result = subprocess.run([str(copy), "--inside", "--end-session", "--agent", "enid", "--directory", str(self.directory)],
                            env=self.environment, capture_output=True, text=True, timeout=60)
    self.assertEqual(result.returncode, 1)
    self.assertIn("another session took the name enid", result.stderr)
    self.assertEqual(self.changes(), [])

  # Inside: the whole way

  def test_an_idle_session_ends_and_the_new_one_gets_its_prompt(self):
    self.hold_session()
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.changes(), [
      "tmux rename-window -t %70 enid",
      "nereus rooms join nereus --name enid --permission-mode bypassPermissions --tmux",
      "tmux send-keys -t %70 Enter",
      "tmux send-keys -t %70 -l /remote-control",
      "tmux send-keys -t %70 Enter",
      f"tmux send-keys -t %70 -l Follow the session prompt your last session left: {self.archive}",
      "tmux send-keys -t %70 Enter"])

  def test_a_prompt_the_session_did_not_rewrite_is_said_stale(self):
    self.hold_session()
    (self.prompts / "enid.md").write_text("old\n")
    (self.prompts / "enid.session").write_text(f"{int(time.time()) + 60}\n")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn(f"{self.archive} (STALE: ", self.typed()[-1])

  def test_with_no_live_session_the_archive_is_named_and_not_followed(self):
    """The session ended before the script looked: which one left that prompt is not proved, so the owner is asked."""
    (self.prompts / "enid.md").unlink()
    (self.prompts / "enid.ended").write_text(f"session_id=older\narchive={self.archive}\nstarted=1\n")
    result = self.run_script("--inside")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("no live session of enid was found", self.typed()[-1])
    self.assertIn(str(self.archive), self.typed()[-1])
    self.assertNotIn("left no session prompt", self.typed()[-1])
    self.assertNotIn("Follow the session prompt", self.typed()[-1])

  def test_with_no_live_session_a_prompt_not_archived_is_named(self):
    result = self.run_script("--inside")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("no live session of enid was found", self.typed()[-1])
    self.assertIn(str(self.prompts / "enid.md"), self.typed()[-1])

  def test_with_no_live_session_and_no_prompt_it_says_there_is_none(self):
    (self.prompts / "enid.md").unlink()
    result = self.run_script("--inside")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("left no session prompt", self.typed()[-1])

  def test_a_name_that_cannot_be_taken_says_who_holds_it(self):
    """The script's own agent-name is the real one: a lock folder that cannot be made is a failure that is no other session."""
    self.environment["AGENT_NAME_STATE_DIR"] = "/dev/null/names"
    result = self.run_script("--inside")
    started = self.starting("claude")
    self.assertEqual(len(started), 1, result.stderr)
    self.assertIn("agent-name: ", started[0])
    self.assertNotIn("taken by another session", started[0])

  def test_a_name_taken_as_the_session_ends_still_hands_over_its_prompt(self):
    taker = subprocess.Popen(["/bin/sleep", "60"])
    self.addCleanup(taker.wait)
    self.addCleanup(taker.kill)
    self.environment["FAKE_TAKER"] = str(taker.pid)
    self.hold_session()
    result = self.run_script("--inside", "--end-session")
    started = self.starting("claude")
    self.assertEqual(len(started), 1, result.stderr)
    self.assertIn(f"the name enid was taken by another session (taker, pid {taker.pid})", started[0])
    self.assertIn(f"Follow the session prompt your last session left: {self.archive}", started[0])
    self.assertNotIn("left no session prompt", started[0])
    self.assertEqual(self.starting("nereus rooms join"), [])

  def test_a_prompt_whose_record_never_comes_is_said(self):
    self.environment["FAKE_NO_RECORD"] = "1"
    self.hold_session()
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("was not found: tell the owner", self.typed()[-1])

  def test_every_permission_mode_joins_with_it_and_hands_over(self):
    footers = {"auto": "  ⏵⏵ auto mode on (shift+tab to cycle)\n", "acceptEdits": "  ⏵⏵ accept edits on (shift+tab to cycle)\n",
               "manual": "  ⏸ manual mode on · ? for shortcuts\n", "plan": "  ⏸ plan mode on (shift+tab to cycle)\n"}
    for mode, footer in footers.items():
      with self.subTest(mode=mode):
        (self.root / "calls").unlink(missing_ok=True)
        self.write("screen", CHANNELS)
        self.write("footer", footer)
        result = self.run_script("--inside", "--permission-mode", mode)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.starting("nereus"),
                         [f"nereus rooms join nereus --name enid --permission-mode {mode} --tmux"])
        self.assertEqual(len(self.typed()), 2)

  def test_remote_control_that_stays_off_is_said_in_the_prompt(self):
    self.environment["FAKE_NO_REMOTE"] = "1"
    result = self.run_script("--inside")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("Remote Control did not turn on", self.typed()[-1])

  # The title

  def remote_control(self):
    return [line for line in self.typed() if line.startswith("/remote-control")]

  def test_the_title_the_session_was_started_with_goes_to_the_new_one(self):
    for arguments in (("--name", "enid", "--remote-control", "enid: release notes"), ("--remote-control=enid: release notes",)):
      with self.subTest(arguments=arguments):
        (self.root / "calls").unlink(missing_ok=True)
        self.write("screen", CHANNELS)
        self.hold_session(*arguments)
        result = self.run_script("--inside", "--end-session")
        self.assertEqual(result.returncode, 0, result.stderr)
        # Claude Code takes words after /remote-control for a prompt: the agent would act on the title
        self.assertEqual(self.remote_control(), ["/remote-control"])
        # The name, the address in the room and for the other sessions, stays one word
        self.assertEqual(self.starting("nereus"), ["nereus rooms join nereus --name enid --permission-mode bypassPermissions --tmux"])
        # The next restart, and whoever asks the session what it is about, find it in the environment
        self.assertEqual(self.starting("the join's"), ["the join's AGENT_TITLE: release notes"])

  def test_the_title_of_the_environment_goes_to_the_new_one(self):
    self.hold_session("--name", "enid", opened_with="release notes")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.remote_control(), ["/remote-control"])
    self.assertEqual(self.starting("the join's"), ["the join's AGENT_TITLE: release notes"])

  def test_the_title_the_session_has_now_wins_over_the_one_it_started_with(self):
    self.hold_session("--remote-control", "enid: release notes", opened_with="older words", named="enid: billing reef")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.remote_control(), ["/remote-control"])
    self.assertEqual(self.starting("the join's"), ["the join's AGENT_TITLE: billing reef"])

  def test_a_session_with_no_title_keeps_the_name_alone(self):
    for arguments, named in ((("--name", "enid", "--remote-control", "enid"), "enid"), (("--remote-control",), None),
                             (("--remote-control", "ellie: release notes"), "ellie: release notes"),
                             (("--remote-control", "enid:  "), "enid: ")):
      with self.subTest(arguments=arguments):
        (self.root / "calls").unlink(missing_ok=True)
        self.write("screen", CHANNELS)
        self.hold_session(*arguments, named=named)
        result = self.run_script("--inside", "--end-session")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.remote_control(), ["/remote-control"])
        self.assertEqual(self.starting("the join's"), [])

  def test_the_file_of_another_session_gives_no_title(self):
    session = self.hold_session(named="enid: billing reef")
    path = self.home / ".claude" / "sessions" / f"{session.pid}.json"
    path.write_text(path.read_text().replace("held-session", "an-older-one"))
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.remote_control(), ["/remote-control"])

  def test_a_title_is_kept_as_it_is_on_one_line(self):
    title = "it's \"here\" $(id) `id` #{pane_id} \\ %s; a & b;"
    self.hold_session(named=f"enid: {title[:20]}\n\t{title[20:]}")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.remote_control(), ["/remote-control"])
    self.assertEqual(self.starting("the join's"), [f"the join's AGENT_TITLE: {title[:20]} {title[20:]}"])

  def test_the_title_given_wins_and_travels_to_the_window(self):
    self.hold_session("--remote-control", "enid: release notes")
    result = self.run_script("--title", "it's the billing reef")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("--title it\\'s\\ the\\ billing\\ reef ", self.starting("tmux new-window")[0])
    result = self.run_script("--inside", "--end-session", "--title", "it's the billing reef")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.remote_control(), ["/remote-control"])
    self.assertEqual(self.starting("the join's"), ["the join's AGENT_TITLE: it's the billing reef"])

  def test_a_title_out_of_shape_opens_no_window(self):
    for title in ("  ", "two\nlines", "x" * 41):
      with self.subTest(title=title):
        result = self.run_script("--title", title)
        self.assertEqual(result.returncode, 1)
        self.assertIn("--title takes one line", result.stderr)
        self.assertEqual(self.starting(""), [])

  def test_dry_run_says_the_title(self):
    self.hold_session("--remote-control", "enid: release notes")
    result = self.run_script("--dry-run")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("title kept for a later restart: release notes", result.stdout)
    self.assertEqual(self.starting(""), [])

  def test_a_join_that_takes_a_title_gets_it_and_remote_control_is_not_typed(self):
    """With a title the join turns Remote Control on: typed again, the command would open its dialog."""
    self.environment |= {"FAKE_JOIN_TITLES": "1", "FAKE_BRIDGE": "1"}
    for title, given in (("it's $(id); a", "it's $(id); a"), ("x" * 39 + " yz", "x" * 39)):
      with self.subTest(title=title):
        (self.root / "calls").unlink(missing_ok=True)
        self.write("screen", CHANNELS)
        self.hold_session(named=f"enid: {title}")
        result = self.run_script("--inside", "--end-session")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.starting("nereus"), [f"nereus rooms join nereus --name enid --permission-mode bypassPermissions --tmux --title {given}"])
        self.assertEqual(self.remote_control(), [])
        self.assertEqual(self.typed(), [f"Follow the session prompt your last session left: {self.archive}"])

  def test_a_titled_join_whose_remote_control_stays_off_is_told(self):
    self.environment["FAKE_JOIN_TITLES"] = "1"
    self.hold_session(named="enid: release notes")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(len(self.typed()), 1)
    self.assertTrue(self.typed()[0].startswith("Remote Control did not turn on in this session: tell the owner."))

  def test_a_join_that_takes_a_title_gets_none_from_a_session_without_one(self):
    self.environment["FAKE_JOIN_TITLES"] = "1"
    self.hold_session(named="enid")
    result = self.run_script("--inside", "--end-session")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.starting("nereus"), ["nereus rooms join nereus --name enid --permission-mode bypassPermissions --tmux"])
    self.assertEqual(self.remote_control(), ["/remote-control"])

  def test_dry_run_says_the_title_the_app_will_show(self):
    self.environment["FAKE_JOIN_TITLES"] = "1"
    self.hold_session("--remote-control", "enid: release notes")
    result = self.run_script("--dry-run")
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertIn("would show in the Claude app: enid: release notes", result.stdout)
    self.assertIn("--tmux --title release\\ notes", result.stdout)

  def test_the_fallback_keeps_the_title(self):
    self.environment["FAKE_JOIN_FAILS"] = "1"
    for title, shown in (("release notes", "release notes"), ("x" * 39 + " yz", "x" * 39)):
      with self.subTest(title=title):
        (self.root / "calls").unlink(missing_ok=True)
        self.hold_session(named=f"enid: {title}")
        result = self.run_script("--inside", "--end-session")
        self.assertEqual(result.returncode, 0, result.stderr)
        sessions = self.starting("claude")
        self.assertEqual(len(sessions), 1, result.stderr)
        self.assertIn("--name enid ", sessions[0])
        self.assertTrue(sessions[0].endswith(f"--remote-control enid: {shown}"), sessions[0])

  # Inside: what fails

  def assert_fell_back(self, result, reason):
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(self.starting("tmux send-keys"), [])
    sessions = self.starting("claude")
    self.assertEqual(len(sessions), 1)
    self.assertIn("--name enid", sessions[0])
    self.assertIn("--remote-control enid", sessions[0])
    self.assertIn(reason, sessions[0])

  def test_a_join_that_fails_types_nothing_and_starts_agent(self):
    self.environment["FAKE_JOIN_FAILS"] = "1"
    self.hold_session()
    result = self.run_script("--inside", "--end-session")
    self.assert_fell_back(result, "nereus rooms join ended with code 7")
    self.assertIn(str(self.archive), self.starting("claude")[0])

  def test_another_dialog_gets_no_key_and_starts_agent(self):
    for screen in (BYPASS, TRUST, CHANNELS.replace("nereus-local", "other"), CHANNELS.replace("❯ 1.", "  1.")):
      with self.subTest(screen=screen):
        (self.root / "calls").unlink(missing_ok=True)
        self.write("screen", screen)
        self.assert_fell_back(self.run_script("--inside"), "did not reach its prompt")

  def test_a_dialog_that_opens_while_typing_gets_no_enter(self):
    self.environment["FAKE_DIALOG"] = "1"
    self.write("dialog", TRUST)
    result = self.run_script("--inside")
    self.assertEqual(result.returncode, 0, result.stderr)
    # The one Enter is the channels warning's
    self.assertEqual(self.starting("tmux send-keys"),
                     ["tmux send-keys -t %70 Enter", "tmux send-keys -t %70 -l /remote-control"])
    self.assertEqual(len(self.starting("claude")), 1)

  def test_the_fallback_keeps_the_permission_mode(self):
    self.environment["FAKE_JOIN_FAILS"] = "1"
    result = self.run_script("--inside", "--permission-mode", "manual")
    self.assert_fell_back(result, "code 7")
    modes = [word for before, word in zip(self.starting("claude")[0].split(), self.starting("claude")[0].split()[1:])
             if before == "--permission-mode"]
    self.assertEqual(modes[-1], "manual")

  def test_an_edit_of_the_script_while_the_session_lives_runs_nothing(self):
    copy = self.root / "claude-room-rejoin"
    shutil.copy(SCRIPT, copy)
    self.environment |= {"FAKE_EDITED": str(copy), "PATH": f"{self.environment['PATH']}:{BIN}"}
    result = subprocess.run([str(copy), "--inside", "--agent", "enid", "--directory", str(self.directory)],
                            env=self.environment, capture_output=True, text=True, timeout=60)
    self.assertEqual(result.returncode, 0, result.stderr)
    self.assertEqual(len(self.typed()), 2)
    self.assertIn("leftover", copy.read_text().splitlines()[-1])
    self.assertEqual(self.starting("leftover"), [])


if __name__ == "__main__":
  unittest.main()

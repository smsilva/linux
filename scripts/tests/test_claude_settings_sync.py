"""claude-settings-sync: the live file gets what the repository's file has and lacks, and keeps what only it holds, or is a link
to it; and the versioned file holds nothing private."""

import json
import os
import pathlib
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "bin" / "claude-settings-sync"

GUARD = {"type": "command", "command": "guard-a", "timeout": 5}
NEW_GUARD = {"type": "command", "command": "guard-b"}

SOURCE = {
  "permissions": {"allow": ["Bash(ls:*)", "Bash(cat:*)"]},
  "statusLine": {"type": "command", "command": "status"},
  "hooks": {
    "PreToolUse": [{"matcher": "Bash", "hooks": [GUARD, NEW_GUARD]}],
    "SessionStart": [{"hooks": [{"type": "command", "command": "session-hook"}]}],
  },
}

LIVE = {
  "env": {"MACHINE_ONLY": "kept"},
  "permissions": {"allow": ["Bash(ls:*)"]},
  "statusLine": {"type": "command", "command": "status-changed-by-hand"},
  "hooks": {
    "PreToolUse": [{"matcher": "Bash", "hooks": [GUARD]}],
    "PostToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "live-only"}]}],
  },
}


class ClaudeSettingsSync(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = pathlib.Path(folder.name)
    self.source = self.folder / "repository-settings.json"
    self.target = self.folder / ".claude" / "settings.json"
    self.target.parent.mkdir()
    self.source.write_text(json.dumps(SOURCE))
    self.target.write_text(json.dumps(LIVE))
    self.target.chmod(0o600)

  def run_script(self, *arguments, check=True):
    environment = {**os.environ, "HOME": str(self.folder), "CLAUDE_SETTINGS_SYNC_SOURCE": str(self.source), "CLAUDE_SETTINGS_SYNC_TARGET": str(self.target), "XDG_STATE_HOME": str(self.folder / "state")}
    return subprocess.run([SCRIPT, *arguments], capture_output=True, text=True, env=environment, input="{}", check=check)

  def live(self):
    return json.loads(self.target.read_text())

  def test_check_names_the_missing_and_the_different_entries_and_fails(self):
    result = self.run_script("check", check=False)
    self.assertEqual(result.returncode, 1)
    self.assertIn("missing  hooks.PreToolUse[Bash] guard-b", result.stdout)
    self.assertIn("missing  hooks.SessionStart", result.stdout)
    self.assertIn('missing  permissions.allow[] "Bash(cat:*)"', result.stdout)
    self.assertIn("differs  statusLine.command", result.stdout)
    self.assertEqual(self.live(), LIVE)

  def test_sync_adds_the_hook_to_its_existing_group_and_keeps_what_only_the_live_file_holds(self):
    self.run_script("sync")
    live = self.live()
    self.assertEqual(live["hooks"]["PreToolUse"], [{"matcher": "Bash", "hooks": [GUARD, NEW_GUARD]}])
    self.assertEqual(live["hooks"]["SessionStart"], SOURCE["hooks"]["SessionStart"])
    self.assertEqual(live["hooks"]["PostToolUse"], LIVE["hooks"]["PostToolUse"])
    self.assertEqual(live["env"], {"MACHINE_ONLY": "kept"})
    self.assertEqual(live["permissions"]["allow"], ["Bash(ls:*)", "Bash(cat:*)"])
    self.assertEqual(live["statusLine"]["command"], "status-changed-by-hand")

  def test_sync_backs_the_live_file_up_and_keeps_it_private(self):
    result = self.run_script("sync")
    backups = list(self.target.parent.glob("settings.json.bak-*"))
    self.assertEqual(len(backups), 1)
    self.assertEqual(json.loads(backups[0].read_text()), LIVE)
    self.assertIn(f"backup: {backups[0]}", result.stdout)
    self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
    self.assertFalse(self.target.is_symlink())

  def test_after_a_sync_check_passes_and_a_second_sync_writes_nothing(self):
    self.run_script("sync")
    self.assertEqual(self.run_script("check").returncode, 0)
    result = self.run_script("sync")
    self.assertIn("nothing to add", result.stdout)
    self.assertEqual(len(list(self.target.parent.glob("settings.json.bak-*"))), 1)

  def test_overwrite_takes_the_repository_value(self):
    self.run_script("sync", "--overwrite")
    self.assertEqual(self.live()["statusLine"]["command"], "status")
    self.assertEqual(self.live()["env"], {"MACHINE_ONLY": "kept"})

  def test_the_hook_warns_in_one_line_when_an_entry_is_missing(self):
    output = json.loads(self.run_script("hook").stdout)
    self.assertIn("3 entries of claude/settings.json missing", output["systemMessage"])
    self.assertEqual(output["hookSpecificOutput"]["additionalContext"], output["systemMessage"])

  def test_the_hook_is_silent_when_nothing_is_missing(self):
    self.run_script("sync")
    self.assertEqual(self.run_script("hook").stdout, "")

  def test_the_hook_is_silent_for_a_value_changed_by_hand(self):
    self.run_script("sync")
    live = self.live()
    live["statusLine"]["command"] = "another"
    self.target.write_text(json.dumps(live))
    self.assertEqual(self.run_script("hook").stdout, "")


  def linked(self):
    self.target.write_text(json.dumps(SOURCE))
    self.run_script("link")

  def test_link_makes_the_live_file_a_link_after_a_backup(self):
    self.linked()
    self.assertEqual(os.readlink(self.target), str(self.source.resolve()))
    [backup] = self.target.parent.glob("settings.json.bak-*")
    self.assertEqual(json.loads(backup.read_text()), SOURCE)
    self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
    self.assertEqual(self.run_script("hook").stdout, "")

  def test_link_is_refused_while_only_the_live_file_holds_something(self):
    result = self.run_script("link", check=False)
    self.assertEqual(result.returncode, 1)
    for entry in ("env", "hooks.PostToolUse", "statusLine.command"):
      self.assertIn(f"only live  {entry}", result.stderr)
    self.assertFalse(self.target.is_symlink())
    self.assertEqual(self.live(), LIVE)

  def test_the_hook_puts_back_a_link_claude_code_replaced_with_the_same_content(self):
    self.linked()
    self.target.unlink()
    self.target.write_text(json.dumps(SOURCE))
    self.assertEqual(self.run_script("hook").stdout, "")
    self.assertTrue(self.target.is_symlink())

  def test_the_hook_keeps_a_file_that_holds_a_new_setting_and_names_it(self):
    self.linked()
    self.target.unlink()
    self.target.write_text(json.dumps({**SOURCE, "env": {"TOOL": "do-not-print"}}))
    said = json.loads(self.run_script("hook").stdout)["systemMessage"]
    self.assertIn("no longer a link and holds what the repository lacks (env)", said)
    self.assertNotIn("do-not-print", said)
    self.assertFalse(self.target.is_symlink())

  def test_on_a_machine_never_linked_the_hook_makes_no_link(self):
    self.target.write_text(json.dumps(SOURCE))
    self.run_script("hook")
    self.assertFalse(self.target.is_symlink())

  def test_the_hook_says_a_change_made_through_the_link_is_not_committed(self):
    git = ["git", "-C", str(self.folder), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git, "init", "--quiet"], check=True)
    subprocess.run([*git, "add", self.source.name], check=True)
    subprocess.run([*git, "commit", "--quiet", "--message", "settings"], check=True)
    self.linked()
    self.assertEqual(self.run_script("hook").stdout, "")
    self.target.write_text(json.dumps({**SOURCE, "theme": "dark"}))
    self.assertIn("a change nobody committed", self.run_script("hook").stdout)

  def test_unlink_leaves_a_private_file_with_the_same_content_and_the_hook_no_longer_links(self):
    self.linked()
    self.run_script("unlink")
    self.run_script("hook")
    self.assertFalse(self.target.is_symlink())
    self.assertEqual(self.live(), SOURCE)
    self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

  def test_guard_refuses_private_data_by_its_place_and_never_prints_it(self):
    random = "a1b2c3d4" * 5
    for name, settings, place in (
      ("env", {"env": {"OTEL_ENDPOINT": "do-not-print"}}, "env.OTEL_ENDPOINT"),
      ("e-mail", {"note": "do-not-print@example.com"}, "note: an e-mail"),
      ("token", {"list": ["ghp_" + "donotprint12"]}, "list[0]: a token"),
      ("name", {"apiKeyHelper": "do-not-print"}, "apiKeyHelper"),
      ("random", {"id": random}, "id: a long random text"),
      ("url", {"endpoint": "https://do-not-print.example.com"}, "endpoint: a URL"),
    ):
      with self.subTest(name):
        self.source.write_text(json.dumps({**SOURCE, **settings}))
        for command in ("guard", "link"):
          result = self.run_script(command, check=False)
          self.assertEqual(result.returncode, 1)
          self.assertIn(place, result.stderr)
          for private in ("do-not-print", "donotprint", random):
            self.assertNotIn(private, result.stdout + result.stderr)
        self.assertIn("must not be public", self.run_script("hook").stdout)

  def test_the_versioned_file_holds_nothing_private(self):
    result = subprocess.run([SCRIPT, "guard", "--source", SCRIPT.parents[2] / "claude" / "settings.json"], capture_output=True, text=True)
    self.assertEqual((result.returncode, result.stderr), (0, ""))


if __name__ == "__main__":
  unittest.main()

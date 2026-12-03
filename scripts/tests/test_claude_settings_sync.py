"""claude-settings-sync: the live file gets what the repository's file has and lacks, and keeps what only it holds."""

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
    environment = {**os.environ, "HOME": str(self.folder), "CLAUDE_SETTINGS_SYNC_SOURCE": str(self.source), "CLAUDE_SETTINGS_SYNC_TARGET": str(self.target)}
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


if __name__ == "__main__":
  unittest.main()

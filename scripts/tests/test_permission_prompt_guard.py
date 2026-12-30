"""The permission prompt guard refuses the removals Claude Code stops to ask about, and lets every other command run."""

import json
import pathlib
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "bin" / "claude-guard-permission-prompt"

# The shape that stopped at a prompt on 2026-12-27, with its inline function.
ASKED = """cd /tmp/scratch/cd; rm -f custom/*
gen(){ printf '%s{\\n  bind 127.0.0.1\\n}\\n' "$1" > custom/host.server; }
gen 'corp.example.com:5399'; sleep 8"""

REFUSED = (
  ASKED,
  "cd /tmp/x && rm -f *",
  "cd /tmp/x\nrm -rf a/b/*",
  "(cd /tmp/x; rm -f shots/* 2>/dev/null)",
  "rm -rf logs/*/*",
  "rm -rf logs/*/",
  "S=/tmp/x; rm -f $S/*",
  "rm -f $S/*.html",
  'rm -rf "$S"/*',
  'rm -rf "${S}/"*',
  'rm -rf "$S/"',
  'rm -rf "$1"/*',
  'rm -rf "$S/tmp"',
  "if true; then sudo rm -rf $S/*; fi",
  'echo "$(rm -rf $S/*)"',
  'D=$(pwd); rm -rf "$D"',
  "D=$(git rev-parse --show-toplevel) && rm -rf $D",
  'rm -rf "$(cat list)"',
  "rm -rf `cat list`",
  "rm -rf ~",
  "rm -rf $HOME",
  "rm -rf /usr",
  "rm -rf /*",
  "rmdir /opt/",
  "python3 - <<'EOF'\nprint(1)\nEOF\nrm -f $S/*",
)

# A whole script inside the command, the shape that stopped at a prompt on 2026-12-30 with no removal in it.
SCRIPT = "\n".join(["print(1)"] * 30)
LONG = (
  f"cat > shot.py <<'E'\n{SCRIPT}\nE\npython3 shot.py",
  f"python3 - <<'EOF'\n{SCRIPT}\nEOF",
  f'cat <<-"EOF" > notes\n{SCRIPT}\n\tEOF',
  f"cat > a <<A\none\nA\ncat > b <<B\n{SCRIPT}\nB",
)

ALLOWED = (
  # Ran every day with no prompt: a plain path after a cd, a variable with a path, a glob over names.
  "cd /tmp/x && rm -f notes.txt",
  "cd /tmp/x && rm -rf build/out",
  "S=/tmp/x; rm -rf $S/step",
  'rm -f "$GIT_INDEX_FILE"',
  "cd /tmp/x; rm -f 3734/*.png",
  "cd /tmp/x; rm -f 3734/looks/look-*",
  "cd /tmp/x; rm -f baselines/*.{actual,diff}.png",
  "S=/tmp/x; rm -f $S/final/*",
  "rm -f $S/snap-*.log",
  "rm -f /tmp/x/shots/*",
  "rm -f shots/*",
  "D=$(mktemp -d); rm -rf $D",
  'rm -rf "${S:?}"/*',
  "rm -f $(cat list)",
  # Text is not a command.
  "cat > /tmp/f <<'EOF'\ncd /tmp/x; rm -f custom/*\nEOF",
  "cat > /tmp/f <<EOF\nrm -rf $S/*\nEOF",
  "git commit -m 'cd x; rm -f custom/*'",
  'git commit -m "refuse; rm -rf $S/*"',
  "grep -rn 'rm -rf ~' docs",
  "echo done # it's fine; rm -rf $S/*",
  "cd /tmp/x; rm -f 'custom/*'",
  "cd /tmp/x; rm -f custom/\\*",
  # A heredoc under the limit, and long text that is no heredoc.
  "python3 - <<'EOF'\n" + "\n".join(["print(1)"] * 29) + "\nEOF",
  "git commit -m '" + "\n".join(["a line"] * 40) + "'",
  # Another command, whatever its wildcard.
  "cd /tmp/x && ls custom/*",
  "docker rm $S/*",
  "git rm -r --cached logs/*/*",
  "cd /tmp/x; rm -f a.txt; ls custom/*",
  "cd /tmp/x; rm -f a.txt > custom/*",
  # Not closed: the guard cannot tell, so it lets the command run.
  "echo 'open; rm -rf $S/*",
  "",
)


def run(command, tool="Bash"):
  payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
  return subprocess.run([str(GUARD)], input=payload, capture_output=True, text=True)


class PermissionPromptGuard(unittest.TestCase):
  def test_a_removal_that_would_ask_is_refused_with_the_way_to_write_it(self):
    for command in REFUSED:
      with self.subTest(command=command):
        result = run(command)
        self.assertEqual(result.returncode, 2)
        self.assertIn("would stop at a permission prompt", result.stderr)
        self.assertIn("mktemp -d", result.stderr)

  def test_the_message_names_the_target(self):
    self.assertIn("rm custom/*", run(ASKED).stderr)

  def test_a_long_heredoc_is_refused_with_the_way_to_write_it(self):
    for command in LONG:
      with self.subTest(command=command[:40]):
        result = run(command)
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertIn("30 lines", result.stderr)
        self.assertIn("Write tool", result.stderr)

  def test_every_other_command_runs(self):
    for command in ALLOWED:
      with self.subTest(command=command):
        result = run(command)
        self.assertEqual((result.returncode, result.stderr), (0, ""))

  def test_it_never_answers_the_permission_itself(self):
    for command in REFUSED + ALLOWED:
      with self.subTest(command=command):
        self.assertEqual(run(command).stdout, "")

  def test_other_tools_and_bad_input_run(self):
    self.assertEqual(run(ASKED, tool="Write").returncode, 0)
    for text in ("not json", "[]", "null", '{"tool_name": "Bash", "tool_input": []}', '{"tool_name": "Bash", "tool_input": {"command": 1}}'):
      with self.subTest(text=text):
        result = subprocess.run([str(GUARD)], input=text, capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (0, ""))

  def test_the_settings_run_it_before_a_bash_command(self):
    settings = json.loads((ROOT / "claude" / "settings.json").read_text())
    commands = [
      hook["command"]
      for entry in settings["hooks"]["PreToolUse"] if entry.get("matcher") == "Bash"
      for hook in entry["hooks"]
    ]
    self.assertIn('"${HOME}/.scripts/claude-guard-permission-prompt"', commands)


if __name__ == "__main__":
  unittest.main()

"""The stdin guard refuses a cat with no input next to a heredoc, and lets every other cat run."""

import json
import pathlib
import subprocess
import unittest

GUARD = pathlib.Path(__file__).resolve().parents[1] / "bin" / "claude-guard-stdin"

# The command that hung for an hour on 2026-12-01: the first cat has no input.
HUNG = """cat > /tmp/fix/2530-pr.txt 2>/dev/null || { mkdir -p /tmp/fix; }; cat > /tmp/fix/2530-pr.txt <<'EOF'
Closes #2530
EOF
cd /tmp/repo && git push -u origin fix/2530 2>&1 | tail -1"""

REFUSED = (
  HUNG,
  "cat > /tmp/a.txt\ncat > /tmp/b.txt <<'EOF'\nbody\nEOF",
  "mkdir -p /tmp/x && cat >> /tmp/x/f; python3 - <<EOF\nprint(1)\nEOF",
  "python3 - <<'EOF'\nprint(1)\nEOF\ncat",
)

ALLOWED = (
  "cat > /tmp/f <<'EOF'\nbody\nEOF",
  "cat <<-EOF > /tmp/f\n\tbody\n\tEOF",
  "cat > /tmp/f <<'EOF'\ncat > inside the body is text\nEOF",
  "cat README.md",
  "git log | cat > /tmp/log <<'EOF'\nx\nEOF",
  "echo x | cat > /tmp/f; python3 - <<EOF\nprint(1)\nEOF",
  "cat > /tmp/f",
  "grep -c x <<< 'x'; cat > /tmp/f",
  "scat > /tmp/f; python3 - <<EOF\nprint(1)\nEOF",
)


def run(command, tool="Bash"):
  payload = json.dumps({"tool_name": tool, "tool_input": {"command": command}})
  return subprocess.run([str(GUARD)], input=payload, capture_output=True, text=True)


class StdinGuard(unittest.TestCase):
  def test_a_cat_with_no_input_next_to_a_heredoc_is_refused(self):
    for command in REFUSED:
      with self.subTest(command=command):
        result = run(command)
        self.assertEqual(result.returncode, 2)
        self.assertIn("a heredoc anywhere in a Bash command keeps stdin open", result.stderr)

  def test_every_other_cat_runs(self):
    for command in ALLOWED:
      with self.subTest(command=command):
        self.assertEqual(run(command).returncode, 0)

  def test_other_tools_and_bad_input_run(self):
    self.assertEqual(run(HUNG, tool="Write").returncode, 0)
    result = subprocess.run([str(GUARD)], input="not json", capture_output=True, text=True)
    self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
  unittest.main()

"""Tests of session-prompt: the prompt after /clear, its archive at a session's end, its return on resume, and the
session's repository when the shell works in another one or a nested session carries the same name.

Run: python3 -m unittest discover -s scripts/tests -p test_session_prompt.py
"""
import json
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "bin" / "session-prompt"


class SessionPrompt(unittest.TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.root = pathlib.Path(directory.name).resolve()
    self.repository = self.new_repository("repository")
    self.other = self.new_repository("other")
    self.archive = self.root / "archive"
    self.state = self.root / "state"
    self.record = self.state / "session-prompts" / "kilo"
    self.prompt = self.repository / ".git" / "session-prompts" / "kilo.md"
    self.misplaced = self.other / ".git" / "session-prompts" / "kilo.md"

  def new_repository(self, name):
    repository = self.root / name
    repository.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
    return repository

  def environment(self, agent="kilo", session_id=None, project=None):
    dropped = ("AGENT_NAME", "PROMPT_", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PROJECT_DIR")
    environment = {key: value for key, value in os.environ.items() if not key.startswith(dropped)}
    environment.update({"AGENT_NAME": agent, "PROMPT_ARCHIVE": str(self.archive), "XDG_STATE_HOME": str(self.state), "PATH": "/usr/bin:/bin"})
    if session_id:
      environment["CLAUDE_CODE_SESSION_ID"] = session_id
    if project:
      environment["CLAUDE_PROJECT_DIR"] = str(project)
    return environment

  def run_raw(self, *args, stdin=None, agent="kilo", cwd=None, session_id=None, project=None):
    environment = self.environment(agent, session_id, project)
    return subprocess.run([str(SCRIPT), *args], input=stdin, env=environment, cwd=cwd or self.repository, capture_output=True, text=True)

  def run_script(self, *args, **options):
    result = self.run_raw(*args, **options)
    self.assertEqual(result.returncode, 0, result.stderr)
    return result.stdout

  def hook(self, event, session_id, agent="kilo", cwd=None, project=None, **extra):
    payload = json.dumps({"hook_event_name": event, "session_id": session_id, **extra})
    return self.run_script("hook", stdin=payload, agent=agent, cwd=cwd, project=project)

  def draft(self, text="# Session prompt: kilo\n"):
    draft = self.root / "draft.md"
    draft.write_text(text)
    return str(draft)

  def save(self, text="# Session prompt: kilo\n", **options):
    result = self.run_raw("save", "--file", self.draft(text), **options)
    self.assertEqual(result.returncode, 0, result.stderr)
    return result.stderr

  def test_an_exit_archives_the_prompt(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save()
    self.hook("SessionEnd", "s1", reason="prompt_input_exit")
    self.assertFalse(self.prompt.exists())
    self.assertEqual(len(list(self.archive.glob("kilo-*.md"))), 1)

  def test_a_resume_of_the_same_session_takes_the_prompt_back(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save("# Session prompt: kilo\n\nthe start\n")
    self.hook("SessionEnd", "s1", reason="prompt_input_exit")
    output = self.hook("SessionStart", "s1", source="resume")
    self.assertIn("Session prompt of kilo restored from", output)
    self.assertEqual(self.prompt.read_text(), "# Session prompt: kilo\n\nthe start\n")
    self.assertEqual(list(self.archive.glob("kilo-*.md")), [])

  def test_a_restored_prompt_is_not_stale_at_the_next_clear(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save()
    self.hook("SessionEnd", "s1", reason="prompt_input_exit")
    time.sleep(1.1)  # a resume a second later: the start must come back, not be taken from the clock
    self.hook("SessionStart", "s1", source="resume")
    self.hook("SessionEnd", "s1", reason="clear")
    output = self.hook("SessionStart", "s2", source="clear")
    self.assertIn("follow it.", output)
    self.assertNotIn("STALE", output)

  def test_a_resume_of_another_session_does_not_take_it(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save()
    self.hook("SessionEnd", "s1", reason="prompt_input_exit")
    output = self.hook("SessionStart", "s2", source="resume")
    self.assertEqual(output, "")
    self.assertFalse(self.prompt.exists())
    self.assertEqual(len(list(self.archive.glob("kilo-*.md"))), 1)

  def test_a_new_session_does_not_take_it(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save()
    self.hook("SessionEnd", "s1", reason="prompt_input_exit")
    self.hook("SessionStart", "s1", source="startup")
    self.assertFalse(self.prompt.exists())

  def test_clear_keeps_the_prompt_and_prints_it(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save("# Session prompt: kilo\n\nnext step\n")
    self.hook("SessionEnd", "s1", reason="clear")
    output = self.hook("SessionStart", "s2", source="clear")
    self.assertIn("next step", output)
    self.assertTrue(self.prompt.exists())

  def test_a_marker_pointing_outside_the_archive_is_ignored(self):
    self.hook("SessionStart", "s1", source="startup")
    outside = self.root / "outside.md"
    outside.write_text("planted\n")
    marker = self.prompt.with_suffix(".ended")
    marker.write_text(f"session_id=s1\narchive={outside}\nstarted=1\n")
    self.hook("SessionStart", "s1", source="resume")
    self.assertFalse(self.prompt.exists())
    self.assertTrue(outside.exists())

  def test_a_repository_with_its_own_script_refuses_save_and_names_it(self):
    own = self.repository / "scripts" / "session" / "prompt"
    own.parent.mkdir(parents=True)
    own.write_text("#!/usr/bin/env bash\necho 'the repository script ran' > ran\n")
    own.chmod(0o755)
    for args in (["save", "--file", self.draft()], ["show"], ["path"], ["clear", "--topic", "x"]):
      result = self.run_raw(*args)
      self.assertEqual(result.returncode, 1, args)
      self.assertIn(f"run scripts/session/prompt {args[0]}", result.stderr)
    self.assertFalse(self.prompt.exists())
    self.assertFalse((self.repository / "ran").exists())

  # The session's repository, not the shell's (#340)

  def test_a_save_from_another_repository_is_the_prompt_after_clear(self):
    self.hook("SessionStart", "s1", source="startup")
    warning = self.save("# Session prompt: kilo\n\nnext step\n", cwd=self.other, session_id="s1")
    self.assertIn(f"this session's repository is {self.repository}", warning)
    self.assertFalse(self.misplaced.exists())
    output = self.hook("SessionStart", "s2", source="clear")
    self.assertIn("next step", output)
    self.assertNotIn("STALE", output)

  def test_the_session_after_clear_still_saves_to_its_repository(self):
    self.hook("SessionStart", "s1", source="startup")
    self.hook("SessionEnd", "s1", reason="clear")
    self.hook("SessionStart", "s2", source="clear")
    self.save(cwd=self.other, session_id="s2")
    self.assertTrue(self.prompt.exists())
    self.assertFalse(self.misplaced.exists())

  def test_show_path_and_clear_follow_the_session(self):
    self.hook("SessionStart", "s1", source="startup")
    self.save("# Session prompt: kilo\n\nnext step\n")
    options = {"cwd": self.other, "session_id": "s1"}
    self.assertEqual(self.run_script("path", **options).strip(), str(self.prompt))
    self.assertIn("next step", self.run_script("show", **options))
    self.run_script("clear", "--topic", "done", **options)
    self.assertFalse(self.prompt.exists())
    self.assertIn("next step", (self.archive / "done.md").read_text())

  def test_a_worktree_of_the_same_repository_gives_no_warning(self):
    git = ["git", "-C", str(self.repository), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null"]
    subprocess.run([*git, "commit", "--quiet", "--allow-empty", "--message", "x"], check=True)
    worktree = self.root / "worktree"
    subprocess.run([*git, "worktree", "add", "--quiet", str(worktree)], check=True, capture_output=True)
    self.hook("SessionStart", "s1", source="startup")
    self.assertEqual(self.save(cwd=worktree, session_id="s1"), "")
    self.assertTrue(self.prompt.exists())

  def test_a_session_with_no_record_saves_to_the_current_repository_and_says_so(self):
    warning = self.save(cwd=self.other, session_id="s1")
    self.assertIn("no record of this session's repository", warning)
    self.assertTrue(self.misplaced.exists())

  def test_the_record_of_another_session_is_not_used(self):
    self.hook("SessionStart", "s1", source="startup")
    warning = self.save(cwd=self.other, session_id="s9")
    self.assertIn("no record of this session's repository", warning)
    self.assertFalse(self.prompt.exists())

  def test_a_bad_record_is_ignored(self):
    link = self.root / "link"
    link.symlink_to(self.repository / ".git")
    plain = self.root / "plain"
    plain.mkdir()
    self.record.parent.mkdir(parents=True)
    for target in ("", "../repository/.git", self.root / "gone", plain, link):
      with self.subTest(target=str(target)):
        self.record.write_text(f"session_id=s1\ncommon_dir={target}\n")
        path = self.run_script("path", cwd=self.other, session_id="s1").strip()
        self.assertEqual(path, str(self.misplaced))

  def test_the_refusal_is_the_one_of_the_sessions_repository(self):
    own = self.repository / "scripts" / "session" / "prompt"
    own.parent.mkdir(parents=True)
    own.write_text("#!/bin/sh\n")
    own.chmod(0o755)
    self.hook("SessionStart", "s1", source="startup")
    result = self.run_raw("save", "--file", self.draft(), cwd=self.other, session_id="s1")
    self.assertEqual(result.returncode, 1)
    self.assertIn(f"{self.repository} keeps its own session prompts", result.stderr)
    self.assertFalse(self.misplaced.exists())

  def test_the_hook_reads_the_project_not_the_folder_it_runs_in(self):
    self.hook("SessionStart", "s1", source="startup", project=self.repository)
    self.save("# Session prompt: kilo\n\nnext step\n", session_id="s1")
    self.assertIn("next step", self.hook("SessionStart", "s2", source="clear", cwd=self.other, project=self.repository))
    # Claude Code runs SessionEnd in the folder the shell moved to
    self.hook("SessionEnd", "s2", reason="prompt_input_exit", cwd=self.other, project=self.repository)
    self.assertFalse(self.prompt.exists())
    self.assertEqual(len(list(self.archive.glob("kilo-*.md"))), 1)
    self.assertFalse(self.record.exists())

  # A session inside another one (claude -p from its shell) inherits AGENT_NAME

  def fake_claude(self):
    """A process named claude, as the hook sees it, that runs each line it reads."""
    path = self.root / "claude"
    path.write_text('#!/bin/bash\nwhile read -r line; do eval "${line}"; echo "@@end"; done\n')
    path.chmod(0o755)
    process = subprocess.Popen([str(path)], env=self.environment(), cwd=self.repository, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    self.addCleanup(process.communicate)
    self.addCleanup(process.kill)
    return process

  def tell(self, process, line):
    """Runs one line in the fake claude; its output, up to the marker that this line ended."""
    process.stdin.write(f"{line}; echo '@@told'\n")
    process.stdin.flush()
    output = ""
    while not output.endswith("@@told\n@@end\n"):
      read = process.stdout.readline()
      self.assertTrue(read, "the fake claude ended")
      output += read
    return output

  def hook_line(self, event, session_id, **extra):
    payload = self.root / f"{event}-{session_id}.json"
    payload.write_text(json.dumps({"hook_event_name": event, "session_id": session_id, **extra}))
    return f"{SCRIPT} hook < {payload}"

  def test_a_nested_session_leaves_the_outer_ones_prompt_and_record(self):
    outer = self.fake_claude()
    self.tell(outer, self.hook_line("SessionStart", "s1", source="startup"))
    self.save("# Session prompt: kilo\n\nnext step\n", session_id="s1")
    self.assertTrue(self.record.exists())
    record = self.record.read_text()
    started = self.prompt.with_suffix(".session").read_text()
    time.sleep(1.1)  # a start written by the nested session would differ
    nested = self.root / "nested"
    nested.write_text(self.hook_line("SessionStart", "n1", source="startup") + "\n" + self.hook_line("SessionEnd", "n1", reason="other") + "\n")
    self.tell(outer, f"{self.root}/claude < {nested}")
    self.assertTrue(self.prompt.exists())
    self.assertEqual(self.record.read_text(), record)
    self.assertEqual(self.prompt.with_suffix(".session").read_text(), started)
    self.assertIn("next step", self.tell(outer, self.hook_line("SessionStart", "s2", source="clear")))
    self.tell(outer, self.hook_line("SessionEnd", "s2", reason="prompt_input_exit"))
    self.assertFalse(self.prompt.exists())

  def test_a_crashed_sessions_record_is_replaced(self):
    crashed = self.fake_claude()
    self.tell(crashed, self.hook_line("SessionStart", "s1", source="startup"))
    self.assertTrue(self.record.exists())
    crashed.kill()
    crashed.wait()
    self.hook("SessionStart", "s2", source="startup", cwd=self.other)
    self.assertEqual(self.run_script("path", session_id="s2").strip(), str(self.misplaced))


if __name__ == "__main__":
  unittest.main()

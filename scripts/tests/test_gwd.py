"""gwd: a worktree whose commits are on the trunk is removed, and a session that runs inside it asks for the removal
once it exits (--after-exit), which its SessionEnd hook (--hook) carries out when no program runs there any more."""

import json
import os
import pathlib
import subprocess
import tempfile
import time
import unittest

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
SCRIPT = BIN / "gwd"


def git(*arguments, cwd):
  return subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True, text=True).stdout


class Gwd(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    root = pathlib.Path(folder.name)
    origin, self.clone, self.worktree = root / "origin.git", root / "repo", root / "repo-topic"
    git("init", "--quiet", "--bare", "--initial-branch", "main", str(origin), cwd=root)
    git("clone", "--quiet", str(origin), str(self.clone), cwd=root)
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
      git("config", key, value, cwd=self.clone)
    git("commit", "--quiet", "--allow-empty", "--message", "chore(repo): start", cwd=self.clone)
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    git("remote", "set-head", "origin", "main", cwd=self.clone)
    git("worktree", "add", "--quiet", str(self.worktree), "-b", "feat/topic", "origin/main", cwd=self.clone)
    # A fake tmux: its panes are the lines of a file, so a test says which pane runs what, and where.
    self.panes = root / "panes"
    self.panes.write_text("")
    self.keys = root / "keys"
    fake = root / "fake-bin"
    fake.mkdir()
    (fake / "tmux").write_text(
      f'#!/bin/sh\ncase "$1" in\n  list-panes) cat "{self.panes}" ;;\n  send-keys) echo "$@" >> "{self.keys}" ;;\nesac\n')
    (fake / "tmux").chmod(0o755)
    # A fake gh: the branch's pull requests are the lines of a file ("#7 CLOSED"), as gh pr list --jq prints them.
    self.pull_requests = root / "pull-requests"
    self.pull_requests.write_text("")
    (fake / "gh").write_text(f'#!/bin/sh\ncat "{self.pull_requests}"\n')
    (fake / "gh").chmod(0o755)
    self.state = root / "state"
    self.environment = {**os.environ, "PATH": f"{fake}:{BIN}:{os.environ['PATH']}", "XDG_STATE_HOME": str(self.state),
                        "GWD_HOOK_FOREGROUND": "true", "GWD_WAIT_SECONDS": "5"}

  def a_program_runs_inside(self):
    """A pane whose process is not a shell (this test's own python) is a program running inside the worktree."""
    self.panes.write_text(f"%1\t{os.getpid()}\t{self.worktree}\n")

  def gwd(self, *arguments, stdin=""):
    return subprocess.run([str(SCRIPT), *arguments], cwd=self.clone, input=stdin, capture_output=True, text=True,
                          env=self.environment)

  def hook(self, reason="prompt_input_exit", cwd=None):
    payload = {"session_id": "s1", "hook_event_name": "SessionEnd", "reason": reason, "cwd": str(cwd or self.worktree)}
    return self.gwd("--hook", stdin=json.dumps(payload))

  def work_not_on_the_trunk(self, pull_requests=""):
    """A commit only the worktree's branch has, and the branch's pull requests on the fake GitHub."""
    git("commit", "--quiet", "--allow-empty", "--message", "fix(repo): superseded", cwd=self.worktree)
    self.pull_requests.write_text(pull_requests)

  def branch_exists(self):
    return bool(git("branch", "--list", "feat/topic", cwd=self.clone).strip())

  def pending(self):
    folder = self.state / "gwd" / "pending"
    return sorted(folder.iterdir()) if folder.exists() else []

  def test_a_program_inside_still_stops_a_plain_removal(self):
    self.a_program_runs_inside()
    result = self.gwd(str(self.worktree))
    self.assertEqual(result.returncode, 1)
    self.assertIn("tmux panes run a program inside", result.stdout)
    self.assertTrue(self.worktree.exists())

  def test_after_exit_with_a_program_inside_records_the_removal_and_removes_nothing(self):
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", str(self.worktree))
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn("removed once", result.stdout)
    self.assertTrue(self.worktree.exists())
    self.assertEqual(len(self.pending()), 1)

  def test_after_exit_with_no_name_takes_the_worktree_it_runs_in(self):
    self.a_program_runs_inside()
    result = subprocess.run([str(SCRIPT), "--after-exit"], cwd=self.worktree, capture_output=True, text=True,
                            env=self.environment)
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertEqual(self.pending()[0].read_text().splitlines(), [str(self.clone), str(self.worktree)])

  def test_after_exit_with_nothing_inside_removes_at_once(self):
    result = self.gwd("--after-exit", str(self.worktree))
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertEqual(self.pending(), [])

  def test_after_exit_still_refuses_a_worktree_with_work_not_on_the_trunk(self):
    self.a_program_runs_inside()
    (self.worktree / "file").write_text("work")
    result = self.gwd("--after-exit", str(self.worktree))
    self.assertEqual(result.returncode, 1)
    self.assertIn("Uncommitted changes", result.stdout)
    self.assertEqual(self.pending(), [])

  def test_the_hook_removes_the_worktree_once_its_session_is_gone(self):
    self.a_program_runs_inside()
    self.gwd("--after-exit", str(self.worktree))
    self.panes.write_text("")
    result = self.hook()
    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    self.assertFalse(self.worktree.exists())
    self.assertNotIn("feat/topic", git("branch", "--list", cwd=self.clone))
    self.assertEqual(self.pending(), [])

  def test_the_hook_returns_at_once_and_removes_the_worktree_in_the_background(self):
    """As Claude Code runs it: the session's own process still runs while its hook does."""
    self.a_program_runs_inside()
    self.gwd("--after-exit", str(self.worktree))
    del self.environment["GWD_HOOK_FOREGROUND"]
    started = time.monotonic()
    result = self.hook()
    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    self.assertLess(time.monotonic() - started, 1.5)
    self.assertTrue(self.worktree.exists())
    self.panes.write_text("")
    deadline = time.monotonic() + 10
    while self.worktree.exists() and time.monotonic() < deadline:
      time.sleep(0.2)
    self.assertFalse(self.worktree.exists(), (self.state / "gwd" / "log").read_text())
    self.assertIn("removing", (self.state / "gwd" / "log").read_text())

  def test_the_hook_leaves_the_worktree_while_a_program_still_runs_there(self):
    self.environment["GWD_WAIT_SECONDS"] = "1"  # it waits the whole budget out: the shortest one keeps what it asserts
    self.a_program_runs_inside()
    self.gwd("--after-exit", str(self.worktree))
    self.hook()
    self.assertTrue(self.worktree.exists())
    self.assertEqual(len(self.pending()), 1)

  def test_a_clear_is_not_the_end_of_the_session(self):
    self.a_program_runs_inside()
    self.gwd("--after-exit", str(self.worktree))
    self.panes.write_text("")
    self.hook(reason="clear")
    self.assertTrue(self.worktree.exists())
    self.assertEqual(len(self.pending()), 1)

  def test_the_hook_of_a_session_elsewhere_leaves_the_worktree(self):
    self.a_program_runs_inside()
    self.gwd("--after-exit", str(self.worktree))
    self.panes.write_text("")
    result = self.hook(cwd=self.clone)
    self.assertEqual(result.returncode, 0)
    self.assertTrue(self.worktree.exists())

  def test_the_hook_with_nothing_pending_does_nothing(self):
    result = self.hook(cwd=self.worktree)
    self.assertEqual((result.returncode, result.stdout), (0, ""))
    self.assertTrue(self.worktree.exists())

  def test_closed_removes_the_worktree_and_branch_of_a_pull_request_closed_without_merging(self):
    self.work_not_on_the_trunk("#7 CLOSED\n")
    result = self.gwd("--closed", "feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn("pull request #7 CLOSED closed without merging", result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertFalse(self.branch_exists())

  def test_closed_refuses_a_branch_with_no_pull_request(self):
    self.work_not_on_the_trunk("")
    result = self.gwd("--closed", "feat/topic")
    self.assertEqual(result.returncode, 1)
    self.assertIn("Pull requests of feat/topic: none", result.stdout)
    self.assertTrue(self.worktree.exists())

  def test_closed_refuses_a_branch_with_a_pull_request_still_open(self):
    self.work_not_on_the_trunk("#7 CLOSED\n#8 OPEN\n")
    result = self.gwd("--closed", "feat/topic")
    self.assertEqual(result.returncode, 1)
    self.assertIn("none open", result.stdout)
    self.assertTrue(self.worktree.exists())

  def test_without_closed_work_not_on_the_trunk_is_kept_and_the_option_named(self):
    self.work_not_on_the_trunk("#7 CLOSED\n")
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 1)
    self.assertIn("Pass --closed", result.stdout)
    self.assertTrue(self.worktree.exists())

  def a_detached_worktree(self, off_the_trunk=False):
    """A worktree with no branch (git worktree add --detach), as a test leaves one; its HEAD commit when off the trunk."""
    detached = self.clone.parent / "repo-detached"
    git("worktree", "add", "--quiet", "--detach", str(detached), "origin/main", cwd=self.clone)
    if not off_the_trunk:
      return detached, None
    git("commit", "--quiet", "--allow-empty", "--message", "test(repo): an older version", cwd=detached)
    return detached, git("rev-parse", "HEAD", cwd=detached).strip()

  def test_a_detached_worktree_on_the_trunk_is_removed_with_no_flag(self):
    detached, _ = self.a_detached_worktree()
    result = self.gwd("repo-detached")
    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    self.assertFalse(detached.exists())
    self.assertTrue(self.branch_exists())

  def test_a_detached_worktree_with_a_commit_off_the_trunk_is_kept_and_the_option_named(self):
    detached, commit = self.a_detached_worktree(off_the_trunk=True)
    result = self.gwd("repo-detached")
    self.assertEqual(result.returncode, 1)
    self.assertIn(commit, result.stdout)
    self.assertIn("Pass --detached", result.stdout)
    self.assertNotIn("--closed", result.stdout)
    self.assertTrue(detached.exists())

  def test_closed_does_not_remove_a_detached_worktree_with_a_commit_off_the_trunk(self):
    detached, _ = self.a_detached_worktree(off_the_trunk=True)
    self.pull_requests.write_text("#7 CLOSED\n")
    result = self.gwd("--closed", "repo-detached")
    self.assertEqual(result.returncode, 1)
    self.assertIn("Pass --detached", result.stdout)
    self.assertTrue(detached.exists())

  def test_detached_removes_a_detached_worktree_and_names_the_commits_it_drops(self):
    detached, commit = self.a_detached_worktree(off_the_trunk=True)
    result = self.gwd("--detached", str(detached))
    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    self.assertIn("Dropped:", result.stdout)
    self.assertIn(f"+ {commit} test(repo): an older version", result.stdout)
    self.assertFalse(detached.exists())
    self.assertNotIn(str(detached), git("worktree", "list", cwd=self.clone))

  def test_detached_dry_run_names_the_commits_and_removes_nothing(self):
    detached, commit = self.a_detached_worktree(off_the_trunk=True)
    result = self.gwd("--detached", "--dry-run", "repo-detached")
    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
    self.assertIn(commit, result.stdout)
    self.assertIn("Dry run: nothing removed", result.stdout)
    self.assertTrue(detached.exists())

  def test_detached_still_refuses_while_a_program_runs_inside(self):
    detached, _ = self.a_detached_worktree(off_the_trunk=True)
    self.panes.write_text(f"%1\t{os.getpid()}\t{detached}\n")
    result = self.gwd("--detached", "repo-detached")
    self.assertEqual(result.returncode, 1)
    self.assertIn("tmux panes run a program inside", result.stdout)
    self.assertTrue(detached.exists())

  def test_detached_still_refuses_uncommitted_changes(self):
    detached, _ = self.a_detached_worktree(off_the_trunk=True)
    (detached / "file").write_text("work")
    result = self.gwd("--detached", "repo-detached")
    self.assertEqual(result.returncode, 1)
    self.assertIn("Uncommitted changes", result.stdout)
    self.assertTrue(detached.exists())

  def test_detached_does_not_let_go_the_commits_of_a_worktree_with_a_branch(self):
    self.work_not_on_the_trunk()
    result = self.gwd("--detached", "feat/topic")
    self.assertEqual(result.returncode, 1)
    self.assertIn("--detached is for a worktree with no branch", result.stdout)
    self.assertTrue(self.worktree.exists())
    self.assertTrue(self.branch_exists())

  def commit_lines(self, folder, lines, message):
    """Write the lines to a shared file and commit them, in the clone (the trunk) or the worktree (the branch)."""
    (folder / "notes.txt").write_text("".join(f"{line}\n" for line in lines))
    git("add", "notes.txt", cwd=folder)
    git("commit", "--quiet", "--message", message, cwd=folder)

  def a_shared_file_on_both(self):
    """Ten lines on the trunk, and the worktree's branch rebased on them."""
    self.commit_lines(self.clone, [str(n) for n in range(1, 11)], "chore(repo): notes")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    git("rebase", "--quiet", "origin/main", cwd=self.worktree)

  def cherry_pick_to_the_trunk(self, commit):
    git("cherry-pick", "-x", commit, cwd=self.clone)
    git("push", "--quiet", "origin", "main", cwd=self.clone)

  def test_a_commit_cherry_picked_to_the_trunk_counts_as_on_the_trunk(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    self.cherry_pick_to_the_trunk("feat/topic")
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn("matched by content", result.stdout)
    self.assertIn("            - ", result.stdout)
    self.assertIn("feat(repo): five", result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertFalse(self.branch_exists())

  def test_a_cherry_pick_whose_context_changed_on_the_trunk_counts_as_on_the_trunk(self):
    """A trunk that changed a line near the change gives the cherry-pick another patch-id: git cherry marks it +."""
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    self.commit_lines(self.clone, ["1", "two", "3", "4", "5", "6", "7", "8", "9", "10"], "feat(repo): two")
    self.cherry_pick_to_the_trunk("feat/topic")
    self.assertTrue(git("cherry", "origin/main", "feat/topic", cwd=self.clone).startswith("+"))
    result = self.gwd("--dry-run", "feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn("            = ", result.stdout)
    self.assertIn("feat(repo): five", result.stdout)
    self.assertIn("Dry run: nothing removed", result.stdout)

  def test_a_commit_missing_from_the_trunk_still_stops_the_removal_next_to_a_cherry_picked_one(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    self.cherry_pick_to_the_trunk("feat/topic")
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "ten"], "feat(repo): ten")
    result = self.gwd("--dry-run", "feat/topic")
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("not on origin/main:\n+", result.stdout)
    self.assertIn("feat(repo): ten", result.stdout)
    self.assertTrue(self.worktree.exists())


if __name__ == "__main__":
  unittest.main()

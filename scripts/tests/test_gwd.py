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

  def commit_lines(self, folder, lines, message, last_newline=True):
    """Write the lines to a shared file and commit them, in the clone (the trunk) or the worktree (the branch)."""
    text = "\n".join(lines) + ("\n" if last_newline else "")
    (folder / "notes.txt").write_text(text)
    git("add", "notes.txt", cwd=folder)
    git("commit", "--quiet", "--message", message, cwd=folder)

  def a_shared_file_on_both(self, lines=None):
    """Ten lines on the trunk (1 to 10 unless given), and the worktree's branch rebased on them."""
    self.commit_lines(self.clone, lines or [str(n) for n in range(1, 11)], "chore(repo): notes")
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

  def landed_amid_other_trunk_work(self, commit, message="feat(repo): five"):
    """The commit's change lands on the trunk by hand (a batch merge) between two other trunk commits, each changing
    a line next to its own: git cherry gives it "+" (another context, another patch-id) and applying it to the trunk
    conflicts (no "="). Another message rewords the trunk's copy; returns the copy's SHA."""
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "six", "7", "8", "9", "10"], "feat(repo): six")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "five", "six", "7", "8", "9", "10"], message)
    copy = git("rev-parse", "HEAD", cwd=self.clone).strip()
    self.commit_lines(self.clone, ["1", "2", "3", "four", "five", "six", "7", "8", "9", "10"], "feat(repo): four")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    self.assertTrue(git("cherry", "origin/main", commit, cwd=self.clone).startswith("+"))
    return copy

  def test_a_commit_whose_trunk_copy_has_other_context_counts_as_on_the_trunk_by_its_changed_lines(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    commit = git("rev-parse", "HEAD", cwd=self.worktree).strip()
    copy = self.landed_amid_other_trunk_work(commit)
    result = self.gwd("--twins", "feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn(f"            ~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertFalse(self.branch_exists())

  def test_a_reworded_trunk_copy_with_the_same_changed_lines_counts_as_on_the_trunk(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    commit = git("rev-parse", "HEAD", cwd=self.worktree).strip()
    copy = self.landed_amid_other_trunk_work(commit, message="feat(repo): line five spelled out")
    result = self.gwd("--twins", "--dry-run", "feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn(f"~ {commit} = {copy} feat(repo): five", result.stdout)

  def test_a_detached_worktree_whose_commit_reached_the_trunk_by_its_changed_lines_is_removed(self):
    self.a_shared_file_on_both()
    detached, _ = self.a_detached_worktree()
    self.commit_lines(detached, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    commit = git("rev-parse", "HEAD", cwd=detached).strip()
    copy = self.landed_amid_other_trunk_work(commit)
    result = self.gwd("--twins", "repo-detached")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn(f"~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertNotIn("Dropped:", result.stdout)
    self.assertFalse(detached.exists())

  def test_a_trunk_commit_with_the_same_subject_but_other_changed_lines_does_not_count(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "FIVE", "6", "7", "8", "9", "10"], "feat(repo): five")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--dry-run", "feat/topic")
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("not on origin/main:\n+", result.stdout)
    self.assertNotIn("~ ", result.stdout)
    self.assertTrue(self.worktree.exists())

  def head(self, folder):
    return git("rev-parse", "HEAD", cwd=folder).strip()

  def refused(self, result, *commits):
    """gwd kept the worktree and named each commit as not on the trunk."""
    self.assertEqual(result.returncode, 1, result.stdout)
    for commit in commits:
      self.assertIn(f"+ {commit} ", result.stdout)
    self.assertTrue(self.worktree.exists())

  def test_the_same_change_to_the_same_line_text_elsewhere_in_the_file_does_not_count(self):
    self.a_shared_file_on_both(["web", "30", "3", "4", "5", "db", "30", "8", "9", "10"])
    self.commit_lines(self.worktree, ["web", "60", "3", "4", "5", "db", "30", "8", "9", "10"], "fix(repo): web 60")
    commit = self.head(self.worktree)
    self.commit_lines(self.clone, ["web", "30", "3", "4", "5", "db", "60", "8", "9", "10"], "fix(repo): db 60")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--dry-run", "feat/topic")
    self.refused(result, commit)
    self.assertNotIn("~ ", result.stdout)

  def test_one_trunk_commit_stands_for_one_branch_commit_only(self):
    self.a_shared_file_on_both(["1", "2", "3", "4", "x", "6", "7", "8", "x", "10"])
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "y", "6", "7", "8", "x", "10"], "feat(repo): y")
    first = self.head(self.worktree)
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "y", "6", "7", "8", "y", "10"], "feat(repo): y")
    second = self.head(self.worktree)
    self.commit_lines(self.clone, ["1", "2", "3", "4", "x", "six", "7", "8", "x", "10"], "feat(repo): six")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "y", "six", "7", "8", "x", "10"], "feat(repo): y")
    copy = self.head(self.clone)
    self.commit_lines(self.clone, ["1", "2", "3", "four", "y", "six", "7", "8", "x", "10"], "feat(repo): four")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--twins", "--dry-run", "feat/topic")
    self.refused(result, second)
    self.assertIn(f"~ {first} = {copy} feat(repo): y", result.stdout)

  def test_a_change_made_again_after_its_revert_needs_a_trunk_copy_of_its_own(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    self.commit_lines(self.worktree, [str(n) for n in range(1, 11)], "revert(repo): five")
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five again")
    again = self.head(self.worktree)
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "six", "7", "8", "9", "10"], "feat(repo): six")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "five", "six", "7", "8", "9", "10"], "feat(repo): five")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "six", "7", "8", "9", "10"], "revert(repo): five")
    self.commit_lines(self.clone, ["1", "2", "3", "four", "5", "six", "7", "8", "9", "10"], "feat(repo): four")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    self.refused(self.gwd("--dry-run", "feat/topic"), again)

  def test_a_trunk_commit_git_cherry_matched_is_not_also_a_twin(self):
    """The trunk's "feat: five" is the "-" of the branch's first five: it cannot stand for the five made again."""
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    self.commit_lines(self.worktree, [str(n) for n in range(1, 11)], "revert(repo): five")
    self.commit_lines(self.worktree, ["1", "2", "3", "four", "5", "6", "7", "8", "9", "10"], "feat(repo): four")
    self.commit_lines(self.worktree, ["1", "2", "3", "four", "five", "6", "7", "8", "9", "10"],
                      "feat(repo): five again")
    again = self.head(self.worktree)
    self.commit_lines(self.clone, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five (#1)")
    self.commit_lines(self.clone, [str(n) for n in range(1, 11)], "revert(repo): five (#2)")
    self.commit_lines(self.clone, ["1", "2", "3", "four", "5", "6", "7", "8", "9", "10"], "feat(repo): four (#3)")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--dry-run", "feat/topic")
    self.refused(result, again)
    self.assertNotIn("~ ", result.stdout)

  def test_a_twin_reverted_later_on_the_trunk_still_counts_as_in_its_history(self):
    """Like git cherry's "-", "~" looks at the trunk's history: a later trunk commit may undo the twin."""
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    commit = self.head(self.worktree)
    copy = self.landed_amid_other_trunk_work(commit)
    self.commit_lines(self.clone, ["1", "2", "3", "four", "5", "six", "7", "8", "9", "10"], "revert(repo): five")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--twins", "--dry-run", "feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn(f"~ {commit} = {copy} feat(repo): five", result.stdout)

  def test_a_trunk_copy_that_drops_the_last_newline_does_not_count(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "5", "6", "7", "8", "9", "ten"], "feat(repo): ten")
    commit = self.head(self.worktree)
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "6", "7", "eight", "9", "10"], "feat(repo): eight")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "6", "7", "eight", "9", "ten"], "feat(repo): ten",
                      last_newline=False)
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "6", "seven", "eight", "9", "ten"], "feat(repo): seven",
                      last_newline=False)
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--dry-run", "feat/topic")
    self.refused(result, commit)
    self.assertNotIn("~ ", result.stdout)

  def test_a_trunk_copy_that_changes_more_lines_does_not_count(self):
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    commit = self.head(self.worktree)
    self.commit_lines(self.clone, ["1", "2", "3", "4", "5", "six", "7", "8", "9", "10"], "feat(repo): six")
    self.commit_lines(self.clone, ["1", "2", "3", "4", "five", "six", "7", "8", "nine", "10"], "feat(repo): five")
    self.commit_lines(self.clone, ["1", "2", "3", "four", "five", "six", "7", "8", "nine", "10"], "feat(repo): four")
    git("push", "--quiet", "origin", "main", cwd=self.clone)
    result = self.gwd("--dry-run", "feat/topic")
    self.refused(result, commit)
    self.assertNotIn("~ ", result.stdout)

  def a_twin_only_worktree(self):
    """A worktree whose only commit is matched by "~"; returns the commit and its trunk copy."""
    self.a_shared_file_on_both()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "10"], "feat(repo): five")
    commit = self.head(self.worktree)
    return commit, self.landed_amid_other_trunk_work(commit)

  def test_a_twin_only_worktree_is_kept_without_twins_and_the_option_is_named(self):
    commit, copy = self.a_twin_only_worktree()
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn(f"            ~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertIn("--twins", result.stdout)
    self.assertTrue(self.worktree.exists())
    self.assertTrue(self.branch_exists())

  def test_an_allow_twins_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    commit, copy = self.a_twin_only_worktree()
    self.environment = {**self.environment, "allow_twins": "true"}
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn(f"            ~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertTrue(self.worktree.exists())
    self.assertTrue(self.branch_exists())

  def test_a_dry_run_without_twins_says_what_twins_would_remove(self):
    commit, copy = self.a_twin_only_worktree()
    result = self.gwd("--dry-run", "feat/topic")
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn(f"~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertIn("--twins would remove", result.stdout)
    self.assertTrue(self.worktree.exists())

  def test_a_twin_only_worktree_is_removed_with_twins(self):
    commit, copy = self.a_twin_only_worktree()
    result = self.gwd("--twins", "feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertIn(f"~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertFalse(self.branch_exists())

  def test_twins_never_turns_a_commit_not_on_the_trunk_into_a_match(self):
    commit, _ = self.a_twin_only_worktree()
    self.commit_lines(self.worktree, ["1", "2", "3", "4", "five", "6", "7", "8", "9", "tenth"], "feat(repo): tenth")
    missing = self.head(self.worktree)
    self.refused(self.gwd("--twins", "feat/topic"), missing)

  def test_the_session_end_hook_never_removes_a_twin_only_worktree(self):
    self.a_program_runs_inside()
    self.gwd("--after-exit", str(self.worktree))
    self.a_twin_only_worktree()
    self.panes.write_text("")
    self.environment["GWD_WAIT_SECONDS"] = "1"
    self.hook()
    self.assertTrue(self.worktree.exists())
    self.assertTrue(self.branch_exists())
    self.assertEqual(len(self.pending()), 1)

  def the_environment_holds(self, **variables):
    """The variables a caller's environment holds, with the option itself left off the command line."""
    self.environment = {**self.environment, **variables}

  def test_a_closed_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    self.work_not_on_the_trunk("#7 CLOSED\n")
    self.the_environment_holds(closed="true")
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("Pass --closed", result.stdout)
    self.assertTrue(self.worktree.exists())
    self.assertTrue(self.branch_exists())

  def test_a_force_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    self.a_program_runs_inside()
    self.the_environment_holds(force="true")
    result = self.gwd(str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("tmux panes run a program inside", result.stdout)
    self.assertTrue(self.worktree.exists())

  def test_a_detached_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    detached, commit = self.a_detached_worktree(off_the_trunk=True)
    self.the_environment_holds(detached="true")
    result = self.gwd(str(detached))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("Pass --detached", result.stdout)
    self.assertTrue(detached.exists())

  def test_a_dry_run_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    self.the_environment_holds(dry_run="true")
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertNotIn("Dry run", result.stdout)
    self.assertFalse(self.worktree.exists())

  def test_a_keep_branch_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    self.the_environment_holds(keep_branch="true")
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertFalse(self.branch_exists())

  def test_an_after_exit_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    self.a_program_runs_inside()
    self.the_environment_holds(after_exit="true")
    result = self.gwd(str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertTrue(self.worktree.exists())
    self.assertEqual(self.pending(), [])

  def test_a_hook_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    self.the_environment_holds(hook="true")
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertFalse(self.worktree.exists())

  def test_a_remove_pending_variable_in_the_environment_does_not_stand_in_for_the_option(self):
    entry = self.state / "entry"
    self.state.mkdir()
    entry.write_text(f"{self.clone}\n{self.clone.parent / 'gone'}\n")
    self.the_environment_holds(remove_pending=str(entry))
    result = self.gwd("feat/topic")
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertFalse(self.worktree.exists())
    self.assertTrue(entry.exists())

  def test_after_exit_with_twins_records_nothing_when_a_commit_is_matched_only_by_a_twin(self):
    commit, copy = self.a_twin_only_worktree()
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", "--twins", str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn(f"~ {commit} = {copy} feat(repo): five", result.stdout)
    self.assertIn("gwd --twins", result.stdout)
    self.assertNotIn("removed once", result.stdout)
    self.assertEqual(self.pending(), [])
    self.assertTrue(self.worktree.exists())

  def test_after_exit_with_twins_and_dry_run_still_exits_1_and_records_nothing(self):
    self.a_twin_only_worktree()
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", "--twins", "--dry-run", str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("Not recorded", result.stdout)
    self.assertEqual(self.pending(), [])

  def test_after_exit_with_closed_records_nothing_and_prints_the_command_with_the_option(self):
    self.work_not_on_the_trunk("#7 CLOSED\n")
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", "--closed", str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("pull request #7 CLOSED closed without merging", result.stdout)
    self.assertIn(f"run by hand, from inside the repository (any worktree): gwd --closed '{self.worktree}'", result.stdout)
    self.assertNotIn("removed once", result.stdout)
    self.assertEqual(self.pending(), [])
    self.assertTrue(self.worktree.exists())

  def test_after_exit_with_detached_records_nothing_and_prints_the_command_with_the_option(self):
    detached, commit = self.a_detached_worktree(off_the_trunk=True)
    self.panes.write_text(f"%1\t{os.getpid()}\t{detached}\n")
    result = self.gwd("--after-exit", "--detached", str(detached))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn(f"+ {commit} test(repo): an older version", result.stdout)
    self.assertIn(f"run by hand, from inside the repository (any worktree): gwd --detached '{detached}'", result.stdout)
    self.assertNotIn("removed once", result.stdout)
    self.assertEqual(self.pending(), [])
    self.assertTrue(detached.exists())

  def test_after_exit_with_closed_and_a_twin_match_suggests_only_closed(self):
    self.a_twin_only_worktree()
    git("commit", "--quiet", "--allow-empty", "--message", "fix(repo): superseded", cwd=self.worktree)
    self.pull_requests.write_text("#7 CLOSED\n")
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", "--closed", "--twins", str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertNotIn("--twins '", result.stdout)
    self.assertIn(f"run by hand, from inside the repository (any worktree): gwd --closed '{self.worktree}'", result.stdout)
    self.assertEqual(self.pending(), [])

  def test_after_exit_prints_a_path_with_a_space_quoted(self):
    spaced = self.clone.parent / "repo topic two"
    git("worktree", "add", "--quiet", str(spaced), "-b", "feat/spaced", "origin/main", cwd=self.clone)
    git("commit", "--quiet", "--allow-empty", "--message", "fix(repo): superseded", cwd=spaced)
    self.pull_requests.write_text("#7 CLOSED\n")
    self.panes.write_text(f"%1\t{os.getpid()}\t{spaced}\n")
    result = self.gwd("--after-exit", "--closed", str(spaced))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn(f"run by hand, from inside the repository (any worktree): gwd --closed '{spaced}'", result.stdout)

  def test_after_exit_without_an_option_the_hook_lacks_still_records_a_removal_with_dry_run_off(self):
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", str(self.worktree))
    self.assertEqual(result.returncode, 0, result.stdout)
    self.assertEqual(len(self.pending()), 1)

  def test_after_exit_with_keep_branch_records_nothing_and_prints_the_command_with_the_option(self):
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", "--keep-branch", str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("Not recorded", result.stdout)
    self.assertIn(f"gwd --keep-branch '{self.worktree}'", result.stdout)
    self.assertEqual(self.pending(), [])

  def test_after_exit_with_closed_and_dry_run_and_a_busy_pane_exits_1_not_recorded(self):
    self.work_not_on_the_trunk("#7 CLOSED\n")
    self.a_program_runs_inside()
    result = self.gwd("--after-exit", "--closed", "--dry-run", str(self.worktree))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("Not recorded", result.stdout)
    self.assertEqual(self.pending(), [])

  def test_after_exit_with_detached_and_dry_run_and_a_busy_pane_exits_1_not_recorded(self):
    detached, _ = self.a_detached_worktree(off_the_trunk=True)
    self.panes.write_text(f"%1\t{os.getpid()}\t{detached}\n")
    result = self.gwd("--after-exit", "--detached", "--dry-run", str(detached))
    self.assertEqual(result.returncode, 1, result.stdout)
    self.assertIn("Not recorded", result.stdout)
    self.assertEqual(self.pending(), [])


if __name__ == "__main__":
  unittest.main()

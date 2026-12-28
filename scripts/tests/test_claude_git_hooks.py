"""claude-git-hooks: in a Claude Code session git refuses a commit in a main clone and runs the repository's own hooks.

Real commits in temporary repositories, with an isolated HOME whose ~/.scripts points at this checkout's scripts/bin,
and the variables exactly as claude/settings.json sets them.
"""

import gzip
import json
import os
import pathlib
import re
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BIN = ROOT / "scripts" / "bin"
HOOKS = BIN / "claude-git-hooks"
SESSION = {key: value for key, value in json.loads((ROOT / "claude" / "settings.json").read_text())["env"].items() if key.startswith("GIT_CONFIG_")}
REFUSED = "is the main clone of smsilva/linux"

# hook names git documents that must not have a link in claude-git-hooks/, and why
LEFT_OUT = {
  "push-to-checkout": "its presence, even doing nothing, replaces git's own update of the working tree",
  "fsmonitor-watchman": "git runs it from the path in core.fsmonitor, never from core.hooksPath",
}

# a repository's own hook: writes down what it was given, and fails when the test asks for it
OWN = """#!/bin/bash
name="${0##*/}"
{
  echo "${name} args=[${*}]"
  if [[ "${name}" == "pre-push" ]]; then sed "s/^/${name} stdin=/"; fi
  echo "${name} hooks=[$(git rev-parse --git-path hooks)] count=[${GIT_CONFIG_COUNT}] extra=[$(git config --get test.extra)]"
} >> "${OWN_LOG}"
if [[ "${OWN_FAILS}" == "${name}" ]]; then exit 7; fi
"""


class ClaudeGitHooks(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = pathlib.Path(folder.name).resolve()
    home = self.root / "home"
    home.mkdir()
    (home / ".scripts").symlink_to(BIN)
    (home / ".gitconfig").write_text("[user]\n  name = agent\n  email = agent@example.invalid\n[init]\n  defaultBranch = main\n")
    self.log = self.root / "own.log"
    self.owner = {
      "PATH": os.environ["PATH"], "HOME": str(home), "XDG_STATE_HOME": str(home / "state"), "XDG_CONFIG_HOME": str(home / "config"),
      "GIT_CONFIG_NOSYSTEM": "1", "OWN_LOG": str(self.log), "LC_ALL": "C",
    }
    self.session = {**self.owner, **SESSION}

  def bash(self, command, cwd, environment=None):
    return subprocess.run(["bash", "-c", command], cwd=cwd, env=environment or self.session, capture_output=True, text=True)

  def ok(self, command, cwd, environment=None):
    done = self.bash(command, cwd, environment)
    self.assertEqual(done.returncode, 0, done.stderr)
    return done

  def repository(self, origin="git@github.com:smsilva/linux.git", name="repo"):
    """A main clone with one commit and a linked worktree next to it, made with the owner's environment."""
    main = self.root / name
    main.mkdir()
    self.ok(f"git init --quiet && git commit --quiet --allow-empty --message first && git worktree add --quiet ../{name}-wt -b change", main, self.owner)
    if origin:
      self.ok(f"git remote add origin {origin}", main, self.owner)
    return main, self.root / f"{name}-wt"

  def own_hooks(self, main, worktree, local, *names):
    """The repository's own hooks: in .git/hooks, or in a versioned .githooks found by a relative core.hooksPath."""
    folders = [main / ".githooks", worktree / ".githooks"] if local else [main / ".git" / "hooks"]
    for folder in folders:
      folder.mkdir(exist_ok=True)
      for name in names:
        (folder / name).write_text(OWN)
        (folder / name).chmod(0o755)
    if local:
      self.ok("git config core.hooksPath .githooks", main, self.owner)

  def commits(self, directory):
    return int(self.ok("git rev-list --count HEAD", directory, self.owner).stdout)

  def own_log(self):
    text = self.log.read_text() if self.log.exists() else ""
    self.log.unlink(missing_ok=True)
    return text

  def test_a_commit_in_the_main_clone_is_refused_however_it_is_started(self):
    main, worktree = self.repository()
    script = self.root / "script"
    script.write_text("#!/bin/bash\ngit commit --allow-empty --message x\n")
    script.chmod(0o755)
    commands = {
      "directly": (main, "git commit --allow-empty --message x"),
      "after a cd back": (worktree, f"cd {worktree} && git status --short; cd {main}; git commit --allow-empty --message x"),
      "by bash -c": (main, "bash -c 'git commit --allow-empty --message x'"),
      "by a script": (main, str(script)),
    }
    for name, (cwd, command) in commands.items():
      with self.subTest(name):
        done = self.bash(command, cwd)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(REFUSED, done.stderr)
        self.assertIn(f"git -C {main} worktree add", done.stderr)
        self.assertEqual(self.commits(main), 1)

  def test_a_merge_commit_in_the_main_clone_is_refused_and_a_fast_forward_passes(self):
    main, worktree = self.repository()
    self.ok("git commit --quiet --allow-empty --message change", worktree)
    done = self.bash("git merge --no-ff --no-edit change", main)
    self.assertNotEqual(done.returncode, 0)
    self.assertIn(REFUSED, done.stderr)
    self.ok("git merge --abort; git merge --ff-only change", main)
    self.assertEqual(self.commits(main), 2)

  def test_a_commit_in_a_worktree_passes_however_it_is_written(self):
    main, worktree = self.repository()
    commands = {
      "variable in -C": f'dir={worktree}\ngit -C "${{dir}}" commit --allow-empty --message one',
      "cd on its own line, message from a heredoc": f"cd {worktree}\ngit commit --allow-empty --file - <<'EOF'\nfix: from stdin\nEOF",
    }
    for number, (name, command) in enumerate(commands.items(), start=2):
      with self.subTest(name):
        self.ok(command, main)
        self.assertEqual(self.commits(worktree), number)
    self.assertEqual(self.ok("git log -1 --format=%s", worktree).stdout, "fix: from stdin\n")

  def test_a_repository_not_opted_in_and_the_owner_commit_in_the_main_clone(self):
    commit = "git commit --quiet --allow-empty --message x"
    for name, origin in (("other", "git@github.com:someone/else.git"), ("no-origin", None)):
      with self.subTest(name):
        main, _ = self.repository(origin, name)
        self.ok(commit, main)
        self.assertEqual(self.commits(main), 2)
    main, _ = self.repository()
    self.assertIn(REFUSED, self.bash(commit, main).stderr)
    self.ok(commit, main, self.owner)
    self.assertEqual(self.commits(main), 2)

  def test_the_repository_s_own_hooks_run_with_arguments_environment_and_exit_code(self):
    commit = "git commit --allow-empty --message x"
    for local in (False, True):
      # not opted in, so that the main clone reaches its own hooks too
      main, worktree = self.repository("git@github.com:someone/else.git", f"own-{local}")
      self.own_hooks(main, worktree, local, "pre-commit", "commit-msg")
      for place in (main, worktree):
        with self.subTest(local=local, place=place.name):
          self.ok(commit, place, self.owner)
          expected = self.own_log()
          self.assertRegex(expected, r"commit-msg args=\[\S*COMMIT_EDITMSG\]")
          self.ok(commit, place)
          self.assertEqual(self.own_log(), expected, "the hook sees what it sees in the owner's shell")
          before = self.commits(place)
          done = self.bash(commit, place, {**self.session, "OWN_FAILS": "commit-msg"})
          self.assertNotEqual(done.returncode, 0)
          self.assertIn("commit-msg args=", self.own_log())
          self.assertEqual(self.commits(place), before)

  def test_private_data_staged_in_the_versioned_settings_is_refused_and_not_printed(self):
    _, worktree = self.repository()
    (worktree / "scripts" / "bin").mkdir(parents=True)
    (worktree / "scripts" / "bin" / "claude-settings-sync").symlink_to(BIN / "claude-settings-sync")
    settings = worktree / "claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"env": {"TOOL_ENDPOINT": "do-not-print"}}))
    refused = self.bash("git add claude && git commit --quiet --message settings", worktree)
    self.assertNotEqual(refused.returncode, 0)
    self.assertIn("env.TOOL_ENDPOINT", refused.stderr)
    self.assertNotIn("do-not-print", refused.stdout + refused.stderr)
    # what counts is what is staged, not the file
    settings.write_text(json.dumps({"theme": "dark"}))
    self.assertNotEqual(self.bash("git commit --quiet --message settings", worktree).returncode, 0)
    self.ok("git add claude && git commit --quiet --message settings", worktree)

  def test_the_exit_code_of_the_own_hook_is_kept(self):
    main, worktree = self.repository()
    self.own_hooks(main, worktree, False, "commit-msg")
    done = self.bash("git hook run commit-msg -- file", worktree, {**self.session, "OWN_FAILS": "commit-msg"})
    self.assertEqual(done.returncode, 7)
    self.assertIn("commit-msg args=[file]", self.own_log())

  def test_pre_push_gets_its_stdin(self):
    for local in (False, True):
      main, worktree = self.repository(name=f"push-{local}")
      self.own_hooks(main, worktree, local, "pre-push")
      self.ok(f"git init --quiet --bare ../target-{local}", main, self.owner)
      for place, branch in ((main, "main"), (worktree, "change")):
        with self.subTest(local=local, place=place.name):
          self.ok(f"git push ../target-{local} {branch}", place)
          text = self.own_log()
          self.assertIn(f"pre-push args=[../target-{local} ../target-{local}]", text)
          self.assertRegex(text, rf"pre-push stdin=refs/heads/{branch} [0-9a-f]{{40}} refs/heads/{branch} 0{{40}}")

  def test_the_other_configuration_entries_of_the_environment_stay(self):
    main, worktree = self.repository()
    self.own_hooks(main, worktree, False, "commit-msg")
    extra = {"KEY": "test.extra", "VALUE": "kept value"}
    ours = {"KEY": SESSION["GIT_CONFIG_KEY_0"], "VALUE": SESSION["GIT_CONFIG_VALUE_0"]}
    for entries in ([ours, extra], [extra, ours]):
      with self.subTest(first=entries[0]["KEY"]):
        variables = {f"GIT_CONFIG_{part}_{index}": entry[part] for index, entry in enumerate(entries) for part in entry}
        self.ok("git commit --allow-empty --message x", worktree, {**self.owner, "GIT_CONFIG_COUNT": "2", **variables})
        self.assertIn("count=[1] extra=[kept value]", self.own_log())

  def test_a_repository_whose_own_hooks_path_is_this_folder_does_not_loop(self):
    main, worktree = self.repository()
    self.ok(f"git config core.hooksPath {HOOKS}", main, self.owner)
    done = subprocess.run(["git", "commit", "--allow-empty", "--message", "x"], cwd=worktree, env=self.session, capture_output=True, text=True, timeout=20)
    self.assertEqual(done.returncode, 0, done.stderr)

  def test_an_explicit_hooks_path_on_the_command_line_wins(self):
    main, _ = self.repository()
    self.ok("git -c core.hooksPath=/dev/null commit --allow-empty --message x", main)
    self.assertEqual(self.commits(main), 2)

  def test_a_push_that_updates_a_checked_out_branch_still_updates_its_files(self):
    """The reason push-to-checkout is left out, with the variables given to the receiving side."""
    main, worktree = self.repository()
    self.ok("git clone --quiet repo target && git -C target config receive.denyCurrentBranch updateInstead && git -C target switch --quiet --create change", self.root, self.owner)
    (worktree / "new-file").write_text("x\n")
    self.ok("git add new-file && git commit --quiet --message x", worktree)
    variables = " ".join(f"{key}={value}" for key, value in SESSION.items()).replace("~", self.owner["HOME"])
    self.ok(f"git push --receive-pack='env {variables} git-receive-pack' ../target change", worktree)
    self.assertTrue((self.root / "target" / "new-file").exists())

  def test_every_hook_git_documents_is_forwarded(self):
    found = subprocess.run(["man", "--where", "githooks"], capture_output=True, text=True)
    if found.returncode != 0:
      self.skipTest("the githooks manual page is not installed")
    page = pathlib.Path(found.stdout.split()[0])
    text = gzip.decompress(page.read_bytes()).decode() if page.suffix == ".gz" else page.read_text()
    section = re.search(r'^\.SH "?HOOKS"?$(.*?)^\.SH ', text, re.MULTILINE | re.DOTALL).group(1)
    documented = {name.replace("\\", "") for name in re.findall(r'^\.SS "?([^"\n]+)"?$', section, re.MULTILINE)}
    self.assertIn("pre-commit", documented)
    links = {path.name for path in HOOKS.iterdir()} - {"dispatch"}
    self.assertEqual(documented - links, set(LEFT_OUT) & documented)
    self.assertEqual(links & set(LEFT_OUT), set())
    for name in links:
      self.assertEqual(os.readlink(HOOKS / name), "dispatch")


if __name__ == "__main__":
  unittest.main()

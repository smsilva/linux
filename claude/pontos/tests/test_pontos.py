"""Tests of pontos-save (the raw log) and claude-guard-main-clone (no change in a main clone).

Run: python3 -m unittest discover -s claude/pontos/tests
"""
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True  # no __pycache__ next to the scripts
BIN = pathlib.Path(__file__).resolve().parents[3] / "scripts/bin"
# turn headers the way render_log writes them: only these end a turn
AGENT_TURN = "### 2026-12-02 10:00:00 -0300 · agent (claude-opus-5-5)"
OWNER_TURN = "### 2026-12-02 10:01:00 -0300 · owner"


def load(name):
  loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(BIN / name))
  module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
  loader.exec_module(module)
  return module


def git(*args, cwd):
  subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def repository(root, remote):
  """A main clone with one commit and a linked worktree next to it."""
  main = root / "repo"
  main.mkdir()
  git("init", "--initial-branch", "main", cwd=main)
  git("remote", "add", "origin", remote, cwd=main)
  (main / ".gitignore").write_text("CLAUDE.local.md\n")
  (main / "README.md").write_text("readme\n")
  git("add", ".", cwd=main)
  git("-c", "user.email=agent@example.com", "-c", "user.name=agent", "-c", "core.hooksPath=/dev/null", "commit", "--no-verify", "--message", "chore: first", cwd=main)
  git("worktree", "add", str(root / "repo-change"), "-b", "change", cwd=main)
  return main, root / "repo-change"


class Guard(unittest.TestCase):
  def setUp(self):
    self.root = pathlib.Path(tempfile.mkdtemp())

  def guard(self, tool, tool_input, cwd, hooks=None):
    """hooks: the core.hooksPath of the session's environment; None is a session opened before claude-git-hooks."""
    data = json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)})
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    if hooks:
      environment.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=str(hooks))
    return subprocess.run([sys.executable, str(BIN / "claude-guard-main-clone")], input=data, capture_output=True, text=True, env=environment)

  def test_an_edit_in_the_main_clone_is_refused_with_how_to_make_a_worktree(self):
    main, _ = repository(self.root, "git@github.com:smsilva/linux.git")
    done = self.guard("Edit", {"file_path": str(main / "README.md")}, main)
    self.assertEqual(done.returncode, 2)
    self.assertIn("is the main clone of smsilva/linux", done.stderr)
    self.assertIn("worktree add", done.stderr)

  def test_an_edit_in_a_worktree_or_of_an_ignored_file_passes(self):
    main, worktree = repository(self.root, "git@github.com:smsilva/linux.git")
    self.assertEqual(self.guard("Edit", {"file_path": str(worktree / "README.md")}, main).returncode, 0)
    self.assertEqual(self.guard("Write", {"file_path": str(main / "CLAUDE.local.md")}, main).returncode, 0)

  def test_a_commit_is_refused_in_the_main_clone_and_passes_with_git_c_a_worktree(self):
    main, worktree = repository(self.root, "git@github.com:getnereus/nereus.git")
    self.assertEqual(self.guard("Bash", {"command": "git add . && git commit --message x"}, main).returncode, 2)
    self.assertEqual(self.guard("Bash", {"command": f"git -C {worktree} commit --message x"}, main).returncode, 0)
    self.assertEqual(self.guard("Bash", {"command": f"cd {worktree} && git commit --message x"}, main).returncode, 0)
    self.assertEqual(self.guard("Bash", {"command": "git log --oneline"}, main).returncode, 0)

  def test_with_the_commit_hook_active_the_text_of_a_command_is_not_read(self):
    main, worktree = repository(self.root, "git@github.com:smsilva/linux.git")
    scratch = self.root / "scratchpad"
    commands = {
      "variable in -C": f'dir={worktree}\ngit -C "${{dir}}" commit --message x',
      "heredoc": f"cat > {scratch}/P.md <<'EOF'\nrun git commit here\nEOF",
      "quotes": "gh issue comment 1 --body 'the git commit was refused'",
      "path": f"git -C {main} worktree add ../repo-130-commit-hook -b fix/130-commit-hook",
      "#263": f"mkdir -p {scratch}/ci && cd {scratch}/ci && cat > P.md <<'EOF'\ngit commit\nEOF",
    }
    for name, command in commands.items():
      with self.subTest(name):
        self.assertEqual(self.guard("Bash", {"command": command}, main, BIN / "claude-git-hooks").returncode, 0)

  def test_the_old_check_stays_when_the_hooks_path_is_not_the_commit_hook(self):
    main, _ = repository(self.root, "git@github.com:smsilva/linux.git")
    for hooks in (None, self.root / "missing", self.root):
      with self.subTest(str(hooks)):
        done = self.guard("Bash", {"command": "git commit --message x"}, main, hooks)
        self.assertEqual(done.returncode, 2)
        self.assertIn("is the main clone of smsilva/linux", done.stderr)

  def test_an_edit_in_the_main_clone_is_refused_with_the_commit_hook_active(self):
    main, _ = repository(self.root, "git@github.com:smsilva/linux.git")
    done = self.guard("Edit", {"file_path": str(main / "README.md")}, main, BIN / "claude-git-hooks")
    self.assertEqual(done.returncode, 2)
    self.assertIn("is the main clone of smsilva/linux", done.stderr)

  def test_a_repository_of_someone_else_is_left_alone(self):
    main, _ = repository(self.root, "git@github.com:someone/else.git")
    self.assertEqual(self.guard("Edit", {"file_path": str(main / "README.md")}, main).returncode, 0)


def transcript(path, lines):
  path.write_text("".join(json.dumps(line) + "\n" for line in lines))


class Pontos(unittest.TestCase):
  def setUp(self):
    self.root = pathlib.Path(tempfile.mkdtemp())
    os.environ["PONTOS_STATE"] = str(self.root / "state")
    os.environ["PONTOS_CONFIG"] = str(self.root / "config")
    os.environ.pop("TMUX_PANE", None)
    self.pontos = load("pontos-save")
    self.main, _ = repository(self.root, "git@github.com:smsilva/linux.git")
    self.session = "ed1a5c33-1b20-4e67-adde-68dc7ab46509"
    self.path = self.root / f"{self.session}.jsonl"
    transcript(self.path, [
      {"type": "user", "timestamp": "2026-10-29T13:00:00Z", "version": "2.1.312", "cwd": str(self.main),
       "message": {"role": "user", "content": "abre o deck, né?"}},
      {"type": "user", "isMeta": True, "timestamp": "2026-10-29T13:00:01Z", "message": {"content": "<local-command-caveat>x"}},
      {"type": "assistant", "timestamp": "2026-10-29T13:00:02Z",
       "message": {"model": "claude-opus-5-5", "content": [{"type": "thinking", "thinking": "private"}]}},
      {"type": "assistant", "timestamp": "2026-10-29T13:00:03Z",
       "message": {"model": "claude-opus-5-5", "content": [{"type": "text", "text": "Abrindo o deck."}]}},
      {"type": "assistant", "timestamp": "2026-10-29T13:00:04Z", "message": {"model": "claude-opus-5-5", "content": [
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "gh issue view 479", "description": "Read the issue"}}]}},
      {"type": "user", "timestamp": "2026-10-29T13:00:05Z", "toolUseResult": {},
       "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "secret output"}]}},
      {"type": "assistant", "timestamp": "2026-10-29T13:00:06Z", "message": {"model": "claude-opus-5-5", "content": [
        {"type": "tool_use", "id": "t2", "name": "Write", "input": {"file_path": str(self.main / "a.md"), "content": "x" * 1000}}]}},
    ])
    self.me = self.pontos.identity({"session_id": self.session, "cwd": str(self.main), "transcript_path": str(self.path)})

  def built(self):
    return self.pontos.build_session(self.me)

  def test_a_session_closed_before_its_transcript_exists_builds_nothing(self):
    self.path.unlink()
    self.assertEqual(self.built(), [])

  def test_the_file_is_named_by_start_time_and_agent_in_its_day_folder(self):
    day, name, _ = self.built()[0]
    started = self.pontos.local_time("2026-10-29T13:00:00Z")
    self.assertEqual(day, started.strftime("%Y-%m-%d"))
    self.assertEqual(name, f"{started.strftime('%H%M')}-{self.me['agent']}.md")
    self.assertTrue(self.me["agent"].endswith("-repo-ed1a5c33"))

  def test_the_header_carries_the_identity(self):
    text = self.built()[0][2]
    self.assertTrue(text.startswith("---\npontos: 1\n"))
    for line in ('repository: "smsilva/linux"', "main_checkout: true", 'model: "claude-opus-5-5"', "issues: [479]",
                 "traceparent: \"00-ed1a5c331b204e67adde68dc7ab46509-0000000000000001-01\""):
      self.assertIn(line, text)

  def test_the_log_keeps_words_and_calls_but_no_outputs_or_thinking(self):
    text = self.built()[0][2]
    self.assertIn("abre o deck, né?", text)
    self.assertIn("Abrindo o deck.", text)
    self.assertIn("gh issue view 479", text)
    self.assertIn("→ ok, 13 chars of output", text)
    self.assertIn('"content": "<1000 chars>"', text)
    for hidden in ("secret output", "private", "local-command-caveat"):
      self.assertNotIn(hidden, text)

  def test_the_check_finds_secrets_and_personal_data(self):
    for text in ("ghp_" + "a" * 36, "token: abcdefghijklmnop", "CPF 123.456.789-09", "write to someone@company.io",
                 "-----BEGIN RSA PRIVATE KEY-----"):
      self.assertTrue(self.pontos.check(text), text)
    self.assertEqual(self.pontos.check("mail agent@example.com, fine"), [])
    self.assertEqual(self.pontos.check("git@github.com:getnereus/nereus.git"), [])
    self.assertEqual(self.pontos.check("me@home.io", {"me@home.io"}), [])

  def test_secrets_inside_json_headers_urls_and_jwts_are_found(self):
    for text in ('{\\"api_key\\": \\"abcdefghijklmnop\\"}', "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
                 "https://user:pass@example.com/x", "curl -u admin:hunter22 https://x", "Me@Company.IO",
                 "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuv"):
      self.assertTrue(self.pontos.check(text), text)

  def test_a_date_format_after_dash_u_is_no_password(self):
    for text in ("date -u +%H:%M:%S", "date -u '+%Y-%m-%dT%H:%M:%SZ'", 'date -u "+%H:%M:%S"', "date --user +%H:%M:%S"):
      self.assertEqual(self.pontos.check(text), [], text)
      self.assertEqual(self.pontos.redact(text), (text, 0), text)
    for text in ("curl -u admin:hunter22 https://x", "curl --user admin:hunter22 https://x", "curl -u +admin:hunter22 https://x"):
      self.assertTrue(self.pontos.check(text), text)

  def test_a_value_that_only_names_a_secret_is_no_secret(self):
    for text in ("mandate apply keycloak --param googleSecret=google-oauth --param admins=x",
                 "--key client-secret=GOOGLE_CLIENT_SECRET", "client-secret: GOOGLE_CLIENT_SECRET",
                 "--secret-value google.clientSecret=default/google-oauth/GOOGLE_CLIENT_SECRET",
                 "  secret: default/google-oauth"):
      self.assertEqual(self.pontos.check(text), [], text)
      self.assertEqual(self.pontos.redact(text), (text, 0), text)
    for text in ("secret=google-oauth-2026", "secret=GOOGLE_CLIENT_SECRET1", "secret=googleOauthSecret",
                 "secret=default/abc123def456", "token: abcdefghijklmnop",
                 # a name that does not end its token, or a password's, still hides nothing
                 "secret=google-oauth$abc123def", "secret=google-oauth-token=realsecret123456",
                 "password=correct-horse-battery-staple"):
      self.assertTrue(self.pontos.check(text), text)
      self.assertNotEqual(self.pontos.redact(text)[1], 0, text)
    self.assertEqual(self.pontos.redact("secret=google-oauth-token=realsecret123456")[0], "[REDACTED]")
    self.assertEqual(self.pontos.check('{"secret": "default/google-oauth"}, next'), [])
    # a name quoted in markdown, in a table or a sentence
    self.assertEqual(self.pontos.check("| 565 | `--param googleSecret=google-oauth` |"), [])
    self.assertEqual(self.pontos.check("the key `client-secret: GOOGLE_CLIENT_SECRET`, then"), [])
    self.assertTrue(self.pontos.check("`secret=google-oauth`abc123def"))
    self.assertTrue(self.pontos.check("token=correct-horse-battery! next"))

  # The fixtures below are fake and built from parts, so that this file's own diff does not block a session's raw log.
  QUOTED_VALUE = "fake alpha bravo charlie delta 12345"

  def assert_line_hidden(self, text):
    self.assertTrue(self.pontos.check(text), text)
    self.assertEqual(self.pontos.redact(text), ("[REDACTED]", 1))

  def test_a_quoted_value_with_spaces_is_a_secret_after_every_label(self):
    for label in ("token", "secret", "password", "passwd", "api_key", "api-key", "access_key"):
      self.assert_line_hidden(f'{label} = "{self.QUOTED_VALUE}"')

  def test_a_quoted_value_with_spaces_is_hidden_in_every_quote(self):
    for quote in ('"', "'"):
      self.assert_line_hidden(f"password={quote}{self.QUOTED_VALUE}{quote}, then")
      self.assert_line_hidden(f"{{{quote}password{quote}: {quote}{self.QUOTED_VALUE}{quote}}} end")
    for quote in ('\\"', '\\\\\\"'):  # hidden too, and an escaped quote hides the rest of its turn
      self.assert_hidden_to_turn_end(f"password={quote}{self.QUOTED_VALUE}{quote}, then")
      self.assert_hidden_to_turn_end(f"{{{quote}password{quote}: {quote}{self.QUOTED_VALUE}{quote}}} end")

  def test_a_quoted_value_with_a_quote_inside_is_hidden(self):
    for text in ('password = "fake \\" alpha bravo" end', "password = \"it's a fake value\" end",
                 'password = \\"fake \\\\\\" alpha bravo\\" end'):  # an odd count: the marker, the safe side
      self.assertTrue(self.pontos.check(text), text)
      self.assertEqual(self.pontos.redact(text), (self.pontos.REDACTED_TO_TURN_END, 1), text)
    self.assert_line_hidden("password = 'fake \"alpha\" bravo' end")

  def test_a_quoted_value_with_a_long_first_word_leaves_no_tail(self):
    self.assert_line_hidden('password = "abcdefghijklmnop alpha bravo" end')

  def test_each_quoted_value_on_a_line_is_hidden(self):
    self.assert_line_hidden(f'password="{self.QUOTED_VALUE}" token="{self.QUOTED_VALUE}" end')

  def test_a_quoted_value_with_spaces_that_names_a_secret_is_still_a_secret(self):
    self.assertTrue(self.pontos.check('secret = "see the vault entry"'))

  def test_a_value_fetched_at_run_time_is_no_secret(self):
    # the line claude/rules/github.md asks for (smsilva/linux#332), and its kin
    for text in ('GH_TOKEN="$(gh auth token --user smsilva)" gh pr create --repo smsilva/linux',
                 "GH_TOKEN='$(gh auth token --user smsilva)' gh issue list",
                 'export API_KEY="$(pass show work/api-key)"', '`TOKEN="$(gh auth token)"`, then',
                 'token="$(vault kv get -field=token secret/ci)"; next',
                 'secret="$(kubectl get secret ci -o name | base64 --decode)" end',
                 'API_KEY="$(security find-generic-password -s ci -w)"'):
      self.assertEqual(self.pontos.check(text), [], text)
      self.assertEqual(self.pontos.redact(text), (text, 0), text)

  def test_a_literal_value_next_to_a_run_time_one_is_still_a_secret(self):
    literal = "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123"  # built from parts, so this file's diff blocks no log
    for text in (f"GH_TOKEN={literal} gh pr create", f'GH_TOKEN="{literal}" gh pr create',
                 f'TOKEN="{self.QUOTED_VALUE}"', 'token="abcdefghijkl" next',
                 # a literal inside the substitution, or text joined to it
                 f'TOKEN="$(echo {literal})"', 'TOKEN="$(echo fake alpha bravo)"', 'TOKEN="$(echo s3cr3t' + 'v4lue123 now)"',
                 'TOKEN="$(pass show s3cr3t' + 'v4lue123)"', 'TOKEN="$(gh auth token) and more words"',
                 'TOKEN="$(gh auth token)"abc123def456ghi', 'TOKEN="$(gh auth token; echo fake alpha)"',
                 # an expansion's default may be a literal: only a plain reference passes
                 f'TOKEN="${{X:-{literal}}}"', 'token="${X:-fake alpha bravo}"', 'token="${X:=fake alpha bravo}"',
                 # a password's value is never exempted, fetched or not (as before smsilva/linux#332)
                 'password = "$(read -s secret value)"; next', 'PASSWORD="$(gh auth token --user smsilva)" next'):
      self.assertTrue(self.pontos.check(text), text)
      self.assertNotEqual(self.pontos.redact(text)[1], 0, text)

  def test_what_is_no_quoted_value_with_spaces_stays_as_it_was(self):
    for text in ('password = ""', 'token = " "', 'password = "[REDACTED]"', 'token = "short"',
                 # the closing quote ends the value: the next string is not part of it
                 'token = "x" + "y z"', "the token: 'x' and 'y z'",
                 # a quote not closed on its line takes nothing from the next one
                 'secret: "open words\nnext line "here"',
                 # no quote right after the separator
                 'token = get("some words")'):
      self.assertEqual(self.pontos.check(text), [], text)
      self.assertEqual(self.pontos.redact(text), (text, 0), text)

  def test_an_owner_s_name_on_another_host_is_not_opted_in(self):
    self.assertEqual(self.pontos.repository_of("git@github.com:getnereus/nereus.git"), "getnereus/nereus")
    self.assertEqual(self.pontos.repository_of("https://github.com/smsilva/linux"), "smsilva/linux")
    self.assertFalse(self.pontos.opted_in(self.pontos.repository_of("git@gitlab.example.com:smsilva/app.git")))

  def test_the_upload_checks_the_bytes_again(self):
    self.pontos.write_spool(self.session, [("2026-10-29", "x.md", "clean")], set())
    (self.root / f"state/sessions/{self.session}/out/2026-10-29/x.md").write_text("ghp_" + "a" * 36)
    self.pontos.REMOTE = str(self.root / "nowhere")
    self.assertTrue(self.pontos.upload(self.session))
    self.assertIn("2026-10-29/x.md", self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")["blocked"])

  def test_the_deny_list_and_live_tokens_block(self):
    (self.root / "config").mkdir()
    (self.root / "config/deny-list").write_text("# names\nAcme Corp\nC&A.\n")
    self.assertTrue(self.pontos.check("we met at acme corp today"))
    self.assertTrue(self.pontos.check("bought at C&A. yesterday"))
    os.environ["SOME_TOKEN"] = "live-value-1234567890"
    self.addCleanup(os.environ.pop, "SOME_TOKEN")
    self.assertTrue(self.pontos.check("it was live-value-1234567890"))

  def test_a_blocked_file_stays_in_the_spool_and_raises_the_alert(self):
    blocked = self.pontos.write_spool(self.session, [("2026-10-29", "x.md", "ghp_" + "a" * 36)], set())
    self.assertIn("2026-10-29/x.md", blocked)
    self.assertEqual(self.pontos.pending(self.session), [])
    self.assertTrue(self.pontos.alert())
    self.assertTrue((self.root / "state/alert").exists())

  def test_a_blocked_file_holds_back_only_itself_the_clean_ones_go_up(self):
    calls = []
    self.pontos.in_background = lambda *args: calls.append(args)
    self.pontos.build_session = lambda me, end=None: [
      ("2026-10-29", "x.md", "ghp_" + "a" * 36), ("2026-10-29", "x-agent.md", "clean")]
    stdin = sys.stdin
    self.addCleanup(setattr, sys, "stdin", stdin)
    sys.stdin = io.StringIO(json.dumps({"session_id": self.session, "hook_event_name": "SubagentStop",
                                        "cwd": str(self.main), "transcript_path": str(self.path)}))
    self.pontos.hook(None)
    self.assertIn(("upload", "--session", self.session), calls)
    self.assertEqual([key for key, _, _ in self.pontos.pending(self.session)], ["2026-10-29/x-agent.md"])

  def test_redact_hides_a_secret_s_line_and_only_an_exact_value_in_place(self):
    (self.root / "config").mkdir(exist_ok=True)
    (self.root / "config/deny-list").write_text("Acme Corp\n")
    text = ("WWW-Authenticate: Bearer resource_metadata_location=\"https://x\"\n  token = os.environ.get(\"X\")\n"
            "write to someone@company.io or agent@example.com at Acme Corp")
    redacted, count = self.pontos.redact(text)
    self.assertEqual(count, 4)
    self.assertEqual(redacted, "[REDACTED]\n[REDACTED]\nwrite to [REDACTED] or agent@example.com at [REDACTED]")
    self.assertEqual(self.pontos.check(redacted), [])

  def test_redact_leaves_nothing_of_the_secret_behind(self):
    os.environ["SOME_TOKEN"] = "live(value)1234567890"
    self.addCleanup(os.environ.pop, "SOME_TOKEN")
    for text, kept in (("password=abcdefghijklmnop$qrs(tuv) end", "[REDACTED]"),
                       ("aws_secret_access_key = wJal(rXUtnFEMI/K7MDENG end", "[REDACTED]"),
                       ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nbody\n-----END RSA PRIVATE KEY-----\nend", "[REDACTED]\nend"),
                       ("token: live(value)1234567890 end", "token: [REDACTED] end")):
      redacted, _ = self.pontos.redact(text)
      self.assertEqual(redacted, kept)
      self.assertEqual(self.pontos.check(redacted), [], text)
    # a label with no value, or a redacted one, is no secret
    self.assertEqual(self.pontos.check("the aws_secret_access_key = [REDACTED] label"), [])
    self.assertEqual(self.pontos.check(r"grep 'aws_secret_access_key = \\[REDACTED\\]' in a log"), [])
    self.assertTrue(self.pontos.check(r"aws_secret_access_key = \"wJal(rXUtnFEMI\""))

  def test_redact_hides_the_whole_line_whatever_its_quoting(self):
    for text in ("""--data '{"password":"abcdefghijklmnop"}' | cut -c1-80; echo "FAKEWORD\"""",  # a closed value
                 """token="$(curl --data '{"username":"FAKEWORD"}' | cut)"; echo "done\"""",  # a command in a value
                 """password='abcdefghijklmnop'"'"'FAKEWORD end""",  # shlex quoting
                 """password='abcdefghijklmnop'"'"' FAKEWORD' end""",  # shlex quoting, a space after it
                 """password='alpha bravo'"'"'FAKEWORD end""",
                 """password="abcdefghijklmnop"\\" FAKEWORD" end""",  # an escaped quote, a space after it
                 """password="abcdefghijklmnop"FAKEWORD end""",  # adjacent segments
                 """password="abcdefghijklmnop"x FAKEWORD" end""",
                 """password="alpha bravo"x FAKEWORD" end""",
                 """password="abcdefghijklmnop",FAKEWORD end""",  # a delimiter, then text
                 """password="abcdefghijklmnop"},FAKEWORD end""",
                 """password="abcdefghijklmnop","a":FAKEWORD end""",
                 """password="abcdefghijklmnop","a":"FAKEWORD" end""",  # the next JSON field
                 """{"a":{"password":"alpha bravo"},"secret":"FAKEWORD FAKEWORD"} end""",  # nested JSON
                 r"""{\"a\":{\"password\":\"alpha bravo\"},\"secret\":\"FAKEWORD FAKEWORD\"} end""",
                 r"""password=abcdefghijklmnop\ FAKEWORD end""",  # an escaped space
                 """password=abcdefghijklmnop"alpha FAKEWORD" end""",  # a quote opened inside the value
                 "Bearer abcdefghijklmnopqrstuvwxyz FAKEWORD"):
      self.assertTrue(self.pontos.check(text), text)
      redacted, count = self.pontos.redact(f"before\n{text}\nafter")
      self.assertEqual(count, 1, text)
      self.assertIn(redacted, ("before\n[REDACTED]\nafter", f"before\n{self.pontos.REDACTED_TO_TURN_END}"), text)

  def test_a_line_with_its_quotes_in_pairs_leaves_the_log_clean(self):
    for text in ('''--data '{"password":"abcdefghijklmnop"}' | cut -c1-80; echo "FAKEWORD"''',
                 '''{"a":{"password":"alpha bravo"},"secret":"FAKEWORD FAKEWORD"} end''',
                 "password=abcdefghijklmnop end", "Bearer abcdefghijklmnopqrstuvwxyz FAKEWORD"):
      redacted, count = self.pontos.redact(f"before\n{text}\nafter")
      self.assertEqual((redacted, count), ("before\n[REDACTED]\nafter", 1), text)
      self.assertEqual(self.pontos.check(redacted), [], text)

  def test_redact_hides_every_line_a_match_runs_over(self):
    for text in ("token:\nabcdefghijklmnop FAKEWORD", 'password="alpha bravo" token:\nabcdefghijklmnop FAKEWORD'):
      redacted, _ = self.pontos.redact(f"before\n{text}\nafter")
      self.assertEqual(redacted, "before\n[REDACTED]\nafter", text)
      self.assertEqual(self.pontos.check(redacted), [], text)

  NEXT_TURN = f"\n{OWNER_TURN}\n\nthe next turn"

  def test_a_quote_left_open_on_its_line_hides_the_rest_of_its_turn(self):
    for text in ('password="abcdefghijklmnop\nFAKEWORD" end', "password='abcdefghijklmnop$qrs end\nFAKEWORD'",
                 'aws_secret_access_key = "wJal(rXUtnFEMI\nFAKEWORD"',
                 'password="alpha bravo" token="abcdefghijklmnop\nFAKEWORD"',
                 'password="abcdefghijklmnop"x"\nFAKEWORD" end',  # an odd count, whatever closes first
                 """password='abcdefghijklmnop'"'"'\nFAKEWORD' end""",  # shlex quoting
                 "password=abcdefghijklmnop\\\nFAKEWORD end",  # a backslash continuation
                 """--data '{"password":"abcdefghijklmnop"}\nFAKEWORD end""",  # a quote opened before, never closed
                 "it's password=abcdefghijklmnop\nFAKEWORD"):  # an apostrophe counts too: the safe side
      self.assert_hidden_to_turn_end(text)
    # the old marker blocks only as a line of its own: code or prose that quotes it does not
    self.assertTrue(self.pontos.check(self.pontos.REDACTED_OPEN_QUOTE))
    self.assertEqual(self.pontos.check(f'  MARKER = "{self.pontos.REDACTED_OPEN_QUOTE}"'), [])
    self.assertEqual(self.pontos.check(self.pontos.REDACTED_TO_TURN_END), [])

  def assert_hidden_to_turn_end(self, text):
    """The marked line and the rest of its turn are gone behind one marker; the next turn stays as it was."""
    redacted, count = self.pontos.redact(f"before\n{text}{self.NEXT_TURN}")
    self.assertEqual(count, 1, text)
    self.assertTrue(redacted.startswith(f"before\n{self.pontos.REDACTED_TO_TURN_END}\n### "), (text, redacted))
    self.assertTrue(redacted.endswith(self.NEXT_TURN), (text, redacted))
    self.assertNotIn("FAKEWORD", redacted, text)
    self.assertEqual(self.pontos.check(redacted), [], text)
    self.assertEqual(self.pontos.redact(redacted), (redacted, 0), text)  # stays the same

  def test_a_quote_left_open_in_the_first_turn_keeps_the_second_turn(self):
    text = (f"{AGENT_TURN}\n\nbefore\npassword='abcdefghijklmnop\nFAKEWORD'\nmore of it\n"
            f"{OWNER_TURN}\n\nthe second turn\n")
    redacted, count = self.pontos.redact(text)
    self.assertEqual((redacted, count), (f"{AGENT_TURN}\n\nbefore\n{self.pontos.REDACTED_TO_TURN_END}\n"
                                         f"{OWNER_TURN}\n\nthe second turn\n", 1))
    self.assertEqual(self.pontos.check(redacted), [])

  def test_a_heading_inside_a_value_left_open_does_not_end_its_turn(self):
    # markdown in a tool's output or a quoted log: only a header render_log writes ends a turn (smsilva/linux#296)
    for heading in ("### heading", "### 10:00 · agent", f"{OWNER_TURN} and more"):
      text = f"{AGENT_TURN}\n\nbefore\npassword='abcdefghijklmnop\n{heading}\nFAKEWORD'{self.NEXT_TURN}"
      redacted, count = self.pontos.redact(text)
      self.assertEqual((redacted, count), (f"{AGENT_TURN}\n\nbefore\n{self.pontos.REDACTED_TO_TURN_END}{self.NEXT_TURN}", 1), heading)
      self.assertEqual(self.pontos.check(redacted), [], heading)

  def test_a_turn_without_a_timestamp_ends_at_its_header(self):
    text = "### ? · agent (unknown model)\n\nbefore\npassword='abcdefghijklmnop\nFAKEWORD'\n### ? · context compacted\n\nkept"
    redacted, _ = self.pontos.redact(text)
    self.assertEqual(redacted, f"### ? · agent (unknown model)\n\nbefore\n{self.pontos.REDACTED_TO_TURN_END}\n### ? · context compacted\n\nkept")

  def test_every_place_inside_the_hidden_rest_of_a_turn_counts_once(self):
    text = ("a\npassword='abcdefghijklmnop\nb\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz\n"
            "it's token='qrstuvwxyzabcdef\nFAKEWORD'" + self.NEXT_TURN)
    redacted, count = self.pontos.redact(text)
    self.assertEqual((redacted, count), (f"a\n{self.pontos.REDACTED_TO_TURN_END}{self.NEXT_TURN}", 1))

  def test_a_released_line_hides_only_itself(self):
    text = "a\npassword='abcdefghijklmnop\nFAKEWORD'\nb" + self.NEXT_TURN
    listing = []
    self.pontos.redact(text, listing=listing)
    self.assertEqual(len(listing), 1)
    used = set()
    redacted, count = self.pontos.redact(text, released=[listing[0][0]], used=used)
    self.assertEqual((redacted, count), ("a\n[REDACTED]\nFAKEWORD'\nb" + self.NEXT_TURN, 1))
    self.assertEqual(used, {listing[0][0]})

  def test_the_listing_names_every_marked_line_of_a_turn(self):
    # the one the rest of the turn absorbed too, so one release lets the whole turn go
    text = "a\npassword='abcdefghijklmnop\nb\nit's token='qrstuvwxyzabcdef\nFAKEWORD'\nc" + self.NEXT_TURN
    listing = []
    self.pontos.redact(text, listing=listing)
    self.assertEqual(len(listing), 2)
    redacted, _ = self.pontos.redact(text, released=[digest for digest, _, _ in listing])
    self.assertEqual(redacted, "a\n[REDACTED]\nb\n[REDACTED]\nFAKEWORD'\nc" + self.NEXT_TURN)

  def test_an_old_marker_left_on_disk_hides_the_rest_of_its_turn(self):
    # a file the redact of before wrote: its marker line, then the value's next lines in clear
    text = f"{AGENT_TURN}\n\nbefore\n{self.pontos.REDACTED_OPEN_QUOTE}\nFAKEWORD'\nmore{self.NEXT_TURN}"
    self.assertTrue(self.pontos.check(text))
    redacted, count = self.pontos.redact(text)
    self.assertEqual((redacted, count), (f"{AGENT_TURN}\n\nbefore\n{self.pontos.REDACTED_TO_TURN_END}{self.NEXT_TURN}", 1))
    self.assertEqual(self.pontos.check(redacted), [])
    self.assertEqual(self.pontos.without_marker(f"a\n{self.pontos.REDACTED_OPEN_QUOTE}\nb"), "a\n[REDACTED]\nb")

  def test_release_proves_an_old_spool_by_its_text_and_a_new_one_by_its_digest(self):
    body = "a\n[REDACTED]\nFAKEWORD'\nb"
    self.assertTrue(self.pontos.proven(f"a\n{self.pontos.REDACTED_OPEN_QUOTE}\nFAKEWORD'\nb", body, None))
    self.assertFalse(self.pontos.proven(f"a\n{self.pontos.REDACTED_OPEN_QUOTE}\nOTHER'\nb", body, None))
    digest = hashlib.sha256(body.encode()).hexdigest()
    spool = f"a\n{self.pontos.REDACTED_TO_TURN_END}"
    self.assertTrue(self.pontos.proven(spool, body, digest))
    self.assertFalse(self.pontos.proven(spool, body + "\nmore", digest))
    self.assertFalse(self.pontos.proven(spool, body, None))

  def test_a_closed_value_inside_a_quote_that_closes_on_a_later_line_leaves_the_log_clean(self):
    # the value ends on its line (its own quote closed, then a space, a delimiter or the line's end); what stays open is
    # a wrapper around it (a Python ''' or """ string, an outer shell quote, a backslash continuation), and it closes
    # further down the turn, so nothing of the value is on the next lines
    for text in ('''rep(\'\'\'echo "Admission refuses" password="$(kubectl get secret alpha | base64 --decode)"\n\'\'\', \'\'\'other\'\'\')''',
                 '''run("""token = "fake alpha bravo charlie" \nend""")''',
                 '''curl --fail --user "probes:${password}" \\\n  --header "Accept: x" \\\n  "http://example.com/v2/"''',
                 # a shell line inside a Python string, the way a test script holds it
                 '''digest="$(curl --fail --user "probes:${password}" \\\\\n\'\'\'\nassert a\n\'\'\'  "http://example.com" | cut)"''',
                 """--data '{"password":"abcdefghijklmnop"}\nFAKEWORD' end""",  # an outer quote opened before the match
                 "password=abcdefghijklmnop \\  \nFAKEWORD end"):  # the value ended at a space
      redacted, count = self.pontos.redact(f"before\n{text}")
      self.assertEqual(count, 1, text)
      self.assertEqual(redacted.split("\n")[1], "[REDACTED]", text)
      self.assertEqual(self.pontos.check(redacted), [], text)

  # a Bash call's block, holding a Python script whose ''' string opened above the hidden line
  FENCED = (f"{AGENT_TURN}\n\n`Bash`:\n\n```bash\npython3 - <<'EOF'\nrep('''x = 1\n"
            'digest="$(curl --fail --user "probes:${password}" \\\\\n  "http://example.com/v2/" | cut)"\n'
            "{close}EOF\n```\n  → ok, 10 chars of output\n\nit's done")

  def test_a_line_inside_a_code_block_whose_quotes_pair_leaves_the_log_clean(self):
    # the block is what a shell reads: its quotes pair, an apostrophe inside a word aside, so nothing runs out of it
    redacted, count = self.pontos.redact(self.FENCED.replace("{close}", "''', '''it's new''')\n"))
    self.assertEqual(count, 1)
    self.assertIn("\n[REDACTED]\n", redacted)
    self.assertEqual(self.pontos.check(redacted), [])

  def test_a_line_inside_a_code_block_whose_quotes_do_not_pair_hides_the_rest_of_its_turn(self):
    redacted, count = self.pontos.redact(self.FENCED.replace("{close}", "") + self.NEXT_TURN)  # the ''' never closes
    self.assertEqual(count, 1)
    self.assertTrue(redacted.endswith(f"\n{self.pontos.REDACTED_TO_TURN_END}{self.NEXT_TURN}"), redacted)
    self.assertNotIn("it's done", redacted)
    self.assertEqual(self.pontos.check(redacted), [])

  def test_a_wrapper_quote_that_never_closes_or_a_value_that_goes_on_hides_the_rest_of_its_turn(self):
    for text in ('''rep(\'\'\'password="fake alpha bravo charlie"\nFAKEWORD''',  # the ''' never closes in the turn
                 '''rep(\'\'\'password="fake alpha bravo charlie"\nFAKEWORD\n''' + OWNER_TURN + '''\n\'\'\')''',
                 '''curl --fail --user "probes:${password}" \\''',  # a continuation with nothing after it
                 '''curl --fail --user "probes:${password}"\\\nFAKEWORD end''',  # the continuation glued to the value
                 '''rep(\'\'\'password="abcdefghijklmnop qrs\nFAKEWORD delta" \'\'\')''',  # the value itself spans lines
                 """password="abcdefghijklmnop"'\nFAKEWORD' end""",  # an adjacent segment on the next line
                 '''password="alpha bravo" token=\\\nabcdefghijklmnop end''',  # a secret the continuation joins
                 '''rep(\'\'\'password="fake alpha bravo" \\"\nFAKEWORD\'\'\')'''):  # an escaped quote
      self.assert_hidden_to_turn_end(text)

  def test_a_value_s_own_quote_left_open_hides_the_rest_of_its_turn_whatever_comes_before_it(self):
    for text in ("it's password='abcdefghijklmnop\nFAKEWORD'",  # the apostrophe evens the count
                 """it's "x" password='abcdefghijklmnop\nFAKEWORD'""",
                 "it's 'ghp_abcdefghijklmnopqrstuvwx\nFAKEWORD'",  # a value that starts the match: its quote is before it
                 "it's 'Bearer abcdefghijklmnopqrstuvwxyz\nFAKEWORD'",
                 "it's 'token=abcdefghijklmnop\nFAKEWORD'"):
      self.assert_hidden_to_turn_end(text)

  def test_an_escaped_quote_on_a_hidden_line_hides_the_rest_of_its_turn(self):
    for text in ("password='abcdefghijklmnop\\'\nFAKEWORD'",  # closed for a shell, escaped for Python or JSON
                 '{\\"password\\":\\"abcdefghijklmnop\\\\\\"\nFAKEWORD\\"}',  # the same, inside an escaped JSON
                 'token=abcdefghijklmnop \\"FAKEWORD\\"',  # any escaped quote, even with nothing visibly open
                 r'''{\"password\":\"alpha bravo\"} end'''):
      self.assert_hidden_to_turn_end(text)

  def test_a_value_whose_quote_closes_on_its_line_stays_clean(self):
    # the anchored check adds no block to these: the opening quote is found and closed, or the key's own quote closes
    for text in ('''"token": abcdefghijklmnop''', """'token=abcdefghijklmnop' end""", """'ghp_abcdefghijklmnopqrstuvwx' end""",
                 '''{"password":"abcdefghijklmnop"} end''', """password='alpha bravo' end"""):
      redacted, count = self.pontos.redact(f"before\n{text}\nafter")
      self.assertEqual((redacted, count), ("before\n[REDACTED]\nafter", 1), text)
      self.assertEqual(self.pontos.check(redacted), [], text)

  def test_redact_never_clears_a_log_that_shrank(self):
    self.pontos.write_spool(self.session, [("2026-10-29", "x.md", "### a\n### b\nghp_" + "a" * 36)], set())
    state = self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")
    state["files"] = {"2026-10-29/x.md": {"turns": 5}}
    self.pontos.save(self.root / f"state/sessions/{self.session}/state.json", state)
    self.pontos.REMOTE = str(self.root / "drive")
    self.pontos.command_redact(type("Args", (), {"session": self.session[:8], "dry_run": False}))
    blocked = self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")["blocked"]
    self.assertIn("the log shrank", blocked["2026-10-29/x.md"][0])

  def test_the_name_of_a_git_setting_is_not_a_live_value(self):
    name = "core.settingName"
    with mock.patch.dict(os.environ, {"GIT_CONFIG_KEY_0": name, "GIT_CONFIG_KEY_12": name}):
      self.assertEqual(self.pontos.check(f"git config {name}"), [])
      self.assertEqual(self.pontos.redact(f"git config {name}"), (f"git config {name}", 0))

  def test_a_variable_that_only_looks_like_a_git_setting_stays_checked(self):
    live = "live-value-of-the-key-1234567890"
    for variable in ("GIT_CONFIG_KEY", "GIT_CONFIG_KEY_FILE", "MY_GIT_CONFIG_KEY_0", "API_KEY_0"):
      with mock.patch.dict(os.environ, {variable: live}):
        self.assertIn(f"the live value of ${variable}", self.pontos.check(f"a {live} b"), variable)

  def blocked_by_a_live_value(self, extra=""):
    live = "live-value-of-the-token-1234567890"
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": live}):
      self.pontos.write_spool(self.session, [("2026-10-29", "x.md", f"{live}{extra}")], set())
    self.pontos.REMOTE = str(self.root / "drive")
    return type("Args", (), {"session": self.session[:8], "dry_run": False})

  def assert_held_back(self):
    blocked = self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")["blocked"]
    self.assertIn("the live value of $GITHUB_TOKEN", blocked["2026-10-29/x.md"])
    self.assertEqual(list((self.root / "drive").rglob("x.md")) if (self.root / "drive").exists() else [], [])

  def test_redact_without_the_blocking_variable_keeps_the_file_back(self):
    args = self.blocked_by_a_live_value()
    with mock.patch.dict(os.environ):
      os.environ.pop("GITHUB_TOKEN", None)
      self.pontos.command_redact(args)
    self.assert_held_back()

  def test_redacting_something_else_does_not_clear_a_live_value_it_cannot_see(self):
    args = self.blocked_by_a_live_value("\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz")
    with mock.patch.dict(os.environ):
      os.environ.pop("GITHUB_TOKEN", None)
      self.pontos.command_redact(args)
    self.assert_held_back()

  def test_another_value_of_the_variable_does_not_clear_a_live_value(self):
    args = self.blocked_by_a_live_value("\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz")
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "another-value-of-the-token-0987654321"}):
      self.pontos.command_redact(args)
    self.assert_held_back()

  def held_back_with_this_value_of_the_variable(self, value):
    args = self.blocked_by_a_live_value("\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz")
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": value}):
      self.pontos.command_redact(args)
    self.assert_held_back()

  def test_an_empty_value_of_the_variable_does_not_clear_a_live_value(self):
    self.held_back_with_this_value_of_the_variable("")

  def test_a_short_value_of_the_variable_does_not_clear_a_live_value(self):
    self.held_back_with_this_value_of_the_variable("live")

  def test_the_session_s_own_value_clears_a_live_value(self):
    args = self.blocked_by_a_live_value()
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "live-value-of-the-token-1234567890"}):
      self.pontos.command_redact(args)
    state = self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")
    self.assertEqual(state.get("blocked", {}), {})

  def test_redact_that_replaced_nothing_never_clears_a_block(self):
    args = self.blocked_by_a_live_value()
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "another-value-of-the-token-0987654321"}):
      self.pontos.command_redact(args)
    self.assert_held_back()

  def test_redact_needs_exactly_one_session(self):
    self.assertEqual(self.pontos.command_redact(type("Args", (), {"session": "nope", "dry_run": True})), 1)

  def test_the_redact_command_unblocks_the_file_and_uploads_it(self):
    self.pontos.write_spool(self.session, [("2026-10-29", "x.md", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz")], set())
    self.pontos.REMOTE = str(self.root / "drive")
    args = type("Args", (), {"session": self.session[:8], "dry_run": False})
    self.assertEqual(self.pontos.command_redact(args), 0)
    state = self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")
    self.assertEqual(state["blocked"], {})
    self.assertEqual((self.root / "drive/raw/2026-10-29/x.md").read_text(), "[REDACTED]")
    self.assertFalse((self.root / "state/alert").exists())
    # an open session rebuilds its log each turn: the next build is redacted too, not blocked again
    self.assertEqual(self.pontos.write_spool(self.session, [("2026-10-29", "x.md", "Bearer abcdefghijklmnopqrstuvwxyz, then more")], set()), {})

  def test_the_redact_command_unblocks_a_file_the_old_marker_blocked(self):
    old = f"{AGENT_TURN}\n\nbefore\n{self.pontos.REDACTED_OPEN_QUOTE}\nFAKEWORD'\nmore\n{OWNER_TURN}\n\nkept"
    self.assertTrue(self.pontos.write_spool(self.session, [("2026-10-29", "x.md", old)], set()))
    self.pontos.REMOTE = str(self.root / "drive")
    with mock.patch("sys.stdout", new=io.StringIO()):
      self.assertEqual(self.pontos.command_redact(type("Args", (), {"session": self.session[:8], "dry_run": False})), 0)
    self.assertEqual(self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")["blocked"], {})
    self.assertEqual((self.root / "drive/raw/2026-10-29/x.md").read_text(),
                     f"{AGENT_TURN}\n\nbefore\n{self.pontos.REDACTED_TO_TURN_END}\n{OWNER_TURN}\n\nkept")

  MARKED = "it's password='abcdefghijklmnop\nFAKEWORD'\nthe line after"

  def rewrite_transcript(self, *texts):
    """One owner turn per text."""
    transcript(self.path, [{"type": "user", "timestamp": f"2026-10-29T13:00:{second:02d}Z", "version": "2.1.312", "cwd": str(self.main),
                            "message": {"role": "user", "content": text}} for second, text in enumerate(texts)])

  def marked_log(self, text=MARKED):
    """A session whose log the redact hid from a marked line to the end of its turn: not blocked, uploaded, and
    releasable."""
    self.rewrite_transcript(text)
    hook = {"session_id": self.session, "cwd": str(self.main), "transcript_path": str(self.path)}
    me = self.pontos.me_of(self.session, hook)
    self.pontos.REMOTE = str(self.root / "drive")
    self.pontos.write_spool(self.session, self.pontos.build_session(me), set())
    with mock.patch("sys.stdout", new=io.StringIO()):
      self.pontos.command_redact(type("Args", (), {"session": self.session[:8], "dry_run": False}))
    self.assertFalse(self.state()["blocked"])
    self.assertTrue(self.state()["releasable"])
    self.assertTrue(all(self.pontos.REDACTED_TO_TURN_END in copy and "FAKEWORD" not in copy for copy in self.on_drive()))
    return me

  def state(self):
    return self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")

  def on_drive(self):
    return [path.read_text() for path in (self.root / "drive").rglob("*.md")] if (self.root / "drive").exists() else []

  def release(self, typed, live=False):
    """Runs release as from a terminal where the owner types `typed`; returns its exit code and what it printed."""
    class Terminal(io.StringIO):
      def isatty(self):
        return True
    with mock.patch("sys.stdin", new=Terminal(typed)), mock.patch("sys.stdout", new=io.StringIO()) as printed, mock.patch.dict(os.environ):
      code = self.pontos.command_release(type("Args", (), {"session": self.session[:8], "live": live}))
    return code, printed.getvalue()

  def session_process(self, environ, command="claude"):
    """A fake /proc entry for a running session's process; returns its pid."""
    self.pontos.PROC = self.root / "proc"
    folder = self.pontos.PROC / "4242"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cmdline").write_bytes(f"{command}\0--name\0cymo\0".encode())
    (folder / "environ").write_bytes(b"".join(f"{name}={value}\0".encode() for name, value in environ.items()))
    self.pontos.session_pid = lambda session: 4242 if session == self.session else None
    return 4242

  def test_release_live_builds_a_live_session_again_and_releases(self):
    # a live session writes past every build it makes; --pid builds again in its environment first
    self.marked_log()
    self.rewrite_transcript(f"{self.MARKED}\n\nwritten after the last build")
    self.session_process({"PATH": os.environ["PATH"]})
    code, printed = self.release("1\n", live=True)
    self.assertEqual(code, 0, printed)
    self.assertFalse(self.state().get("blocked"))
    self.assertTrue(any("written after the last build" in copy for copy in self.on_drive()))

  def test_release_live_hides_the_session_live_value_this_terminal_lacks(self):
    live = "live-value-of-the-token-1234567890"
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": live}):
      self.marked_log(f"{self.MARKED}\n\n{live} in a sentence")
    with mock.patch.dict(os.environ):
      os.environ.pop("GITHUB_TOKEN", None)
      self.session_process({"PATH": os.environ["PATH"], "GITHUB_TOKEN": live})
      self.assertEqual(self.release("1\n", live=True)[0], 0)
    self.assertTrue(self.on_drive())
    self.assertFalse(any(live in copy for copy in self.on_drive()))

  def test_release_live_keeps_hiding_this_terminal_values_and_keeps_its_environment(self):
    # the session's environment joins this terminal's, never replaces it
    mine = "terminal-only-value-of-the-token-0987654321"
    with mock.patch.dict(os.environ, {"NPM_TOKEN": mine}):
      self.marked_log()
      self.rewrite_transcript(f"{self.MARKED}\n\n{mine} in a later turn")
      self.session_process({"PATH": "/session/bin"})
      self.assertEqual(self.release("1\n", live=True)[0], 0)
      self.assertEqual(os.environ["NPM_TOKEN"], mine)
      self.assertNotEqual(os.environ["PATH"], "/session/bin")
    self.assertTrue(self.on_drive())
    self.assertFalse(any(mine in copy for copy in self.on_drive()))

  def test_release_live_refuses_a_session_no_running_claude_holds_and_changes_nothing(self):
    self.marked_log()
    before, drive = self.state(), self.on_drive()
    self.session_process({"PATH": "/usr/bin"}, command="bash")
    self.assertEqual(self.release("1\n", live=True)[0], 1)
    self.pontos.session_pid = lambda session: None
    self.assertEqual(self.release("1\n", live=True)[0], 1)
    self.assertEqual(self.state(), before)
    self.assertEqual(self.on_drive(), drive)

  def test_release_without_a_terminal_refuses_and_changes_nothing(self):
    self.marked_log()
    before, drive = self.state(), self.on_drive()
    done = subprocess.run([sys.executable, str(BIN / "pontos-save"), "release", "--session", self.session[:8]],
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, env={**os.environ, "PONTOS_REMOTE": str(self.root / "drive")})
    self.assertEqual(done.returncode, 1)
    self.assertIn("terminal", done.stderr)
    self.assertEqual(done.stdout, "")  # no listing either
    self.assertEqual(self.state(), before)
    self.assertEqual(self.on_drive(), drive)

  def test_release_clears_the_marker_uploads_and_a_rebuild_keeps_passing(self):
    me = self.marked_log()
    code, _ = self.release("1\n")
    self.assertEqual(code, 0)
    self.assertEqual(self.state()["blocked"], {})
    text = self.on_drive()[0]
    self.assertNotIn(self.pontos.REDACTED_TO_TURN_END, text)
    self.assertIn("[REDACTED]\nFAKEWORD'\nthe line after", text)  # the next line stays as the owner looked at it
    self.assertIn("\nreleased_lines: 1", text.split("\n---\n")[0])
    self.assertEqual(self.pontos.write_spool(self.session, self.pontos.build_session(me), set()), {})
    printed = io.StringIO()
    with mock.patch("sys.stdout", new=printed):
      self.pontos.command_status(type("Args", (), {"limit": 15}))
    self.assertIn("1 line(s) released", printed.getvalue())

  def test_release_needs_the_count_typed(self):
    self.marked_log()
    before, drive = self.state(), self.on_drive()
    for typed in ("", "y\n", "2\n"):
      code, _ = self.release(typed)
      self.assertEqual(code, 1, typed)
      self.assertEqual(self.state(), before, typed)
    self.assertEqual(self.on_drive(), drive)

  def spool(self):
    return next((self.root / f"state/sessions/{self.session}/out").rglob("*.md")).read_text()

  def assert_hidden_again(self, me, tail):
    self.assertEqual(self.pontos.write_spool(self.session, self.pontos.build_session(me), set()), {})
    self.assertIn(self.pontos.REDACTED_TO_TURN_END, self.spool())
    self.assertNotIn(tail, self.spool())

  def test_a_new_marked_line_hides_its_turn_again_after_a_release(self):
    me = self.marked_log()
    self.release("1\n")
    self.rewrite_transcript(f"{self.MARKED}\nit's token='qrstuvwxyzabcdef\nFAKEWORD'")
    self.assert_hidden_again(me, "FAKEWORD")

  def test_a_released_line_with_another_next_line_hides_its_turn_again(self):
    me = self.marked_log()
    self.release("1\n")
    self.rewrite_transcript("it's password='abcdefghijklmnop\nANOTHERTAIL'\nthe line after")
    self.assert_hidden_again(me, "ANOTHERTAIL")

  def test_release_refuses_a_rebuild_that_hides_less_than_the_spool(self):
    live = "live-value-of-the-token-1234567890"
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": live}):
      self.marked_log(f"{self.MARKED}\nthe value {live} here")
    before, drive = self.state(), self.on_drive()
    with mock.patch.dict(os.environ):
      os.environ.pop("GITHUB_TOKEN", None)  # another terminal: the rebuild would upload the live value in clear
      code, printed = self.release("1\n")
    self.assertEqual(code, 1)
    self.assertEqual(printed, "")
    self.assertEqual(self.state(), before)
    self.assertEqual(self.on_drive(), drive)

  def test_release_refuses_when_a_live_value_filled_a_whole_line(self):
    # hidden as the bare `[REDACTED]` other lines also show: only its position tells it apart
    live = "live-value-of-the-token-1234567890"
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": live}):
      self.marked_log(f"{self.MARKED}\n\nAuthorization: Bearer abcdefghijklmnopqrstuvwxyz\n\n{live}")
    before, drive = self.state(), self.on_drive()
    with mock.patch.dict(os.environ):
      os.environ.pop("GITHUB_TOKEN", None)
      self.assertEqual(self.release("1\n")[0], 1)
    self.assertEqual(self.state(), before)
    self.assertEqual(self.on_drive(), drive)

  def test_release_refuses_a_transcript_that_went_past_the_spool(self):
    # never checked in the session's environment, so never uploaded from here
    self.marked_log()
    before, drive = self.state(), self.on_drive()
    self.rewrite_transcript(f"{self.MARKED}\n\nwritten after the last build")
    self.assertEqual(self.release("1\n")[0], 1)
    self.assertEqual(self.state(), before)
    self.assertEqual(self.on_drive(), drive)

  def test_release_refuses_a_file_with_no_spool(self):
    self.marked_log()
    before, drive = self.state(), self.on_drive()
    next((self.root / f"state/sessions/{self.session}/out").rglob("*.md")).unlink()
    self.assertEqual(self.release("1\n")[0], 1)
    self.assertEqual(self.state(), before)
    self.assertEqual(self.on_drive(), drive)

  def test_release_keeps_what_the_session_end_wrote_in_the_header(self):
    me = self.marked_log()
    path = next((self.root / f"state/sessions/{self.session}/out").rglob("*.md"))
    path.write_text(path.read_text().replace("end_reason: null", 'end_reason: "clear"', 1))
    self.assertEqual(self.release("1\n")[0], 0)
    self.assertIn('end_reason: "clear"', self.on_drive()[0])

  def test_a_second_release_counts_every_line_once_in_the_header(self):
    me = self.marked_log()
    self.release("1\n")
    self.pontos.write_spool(self.session, self.pontos.build_session(me), set())
    self.rewrite_transcript(self.MARKED, "it's token='qrstuvwxyzabcdef\nFAKEWORD'")
    self.pontos.write_spool(self.session, self.pontos.build_session(me), set())
    self.assertEqual(self.release("1\n")[0], 0)
    header = [copy for copy in self.on_drive() if "qrstuv" not in copy and "released_lines: 2" in copy]
    self.assertEqual(len(header), 1)
    self.assertEqual(header[0].split("\n---\n")[0].count("released_lines"), 1)

  def test_a_changed_line_further_down_the_block_hides_its_turn_again(self):
    lines = "it's password='abcdefghijklmnop\none\ntwo\nthree\nfour"
    me = self.marked_log(lines)
    self.release("1\n")
    self.rewrite_transcript(lines.replace("four", "FAKEWORD'"))
    self.assert_hidden_again(me, "FAKEWORD")

  def test_release_lists_the_whole_block_and_says_when_it_goes_past_the_window(self):
    self.marked_log("it's password='abcdefghijklmnop\none\ntwo\nthree\nfour")
    self.assertIn("next: four", self.release("0\n")[1])
    block = "\n".join("word" for _ in range(self.pontos.RELEASE_WINDOW + 5))
    self.setUp()
    self.marked_log(f"it's password='abcdefghijklmnop\n{block}")
    printed = self.release("0\n")[1]
    self.assertEqual(printed.count("next: word"), self.pontos.RELEASE_WINDOW)
    self.assertIn("not shown", printed)

  def test_release_reports_the_lines_only_after_the_upload(self):
    self.marked_log()
    seen = []
    real = self.pontos.upload

    def recording(session):
      seen.append(sys.stdout.getvalue())
      return real(session)

    with mock.patch.object(self.pontos, "upload", recording):
      code, printed = self.release("1\n")
    self.assertEqual(code, 0)
    self.assertIn("keep this terminal open", seen[0])
    self.assertNotIn("line(s) released", seen[0])
    self.assertIn("1 line(s) released", printed)

  def test_release_says_when_the_log_did_not_reach_drive(self):
    self.marked_log()
    with mock.patch.object(self.pontos, "upload", lambda session: False):
      code, printed = self.release("1\n")
    self.assertEqual(code, 1)
    self.assertIn("not on Drive yet", printed)
    self.assertIn("pontos-save retry", printed)

  def test_a_digest_no_longer_in_use_leaves_the_count(self):
    me = self.marked_log()
    self.release("1\n")
    self.rewrite_transcript("it's password='abcdefghijklmnop\nANOTHERTAIL'\nthe line after")
    self.assert_hidden_again(me, "ANOTHERTAIL")
    self.assertEqual([len(digests) for digests in self.state()["released"].values()], [0])
    self.assertEqual(self.release("1\n")[0], 0)
    self.assertEqual([len(digests) for digests in self.state()["released"].values()], [1])
    copy = next(copy for copy in self.on_drive() if "ANOTHERTAIL" in copy)
    self.assertIn("\nreleased_lines: 1", copy.split("\n---\n")[0])

  def test_a_build_counts_only_the_digests_in_use(self):
    me = self.marked_log()
    self.release("1\n")
    state = self.state()
    key = next(iter(state["released"]))
    state["released"][key].append("a digest of a line that is gone")
    self.pontos.save(self.root / f"state/sessions/{self.session}/state.json", state)
    self.pontos.write_spool(self.session, self.pontos.build_session(me), set())
    self.assertEqual(len(self.state()["released"][key]), 1)
    path = next((self.root / f"state/sessions/{self.session}/out").rglob("*.md"))
    self.assertIn("\nreleased_lines: 1", path.read_text().split("\n---\n")[0])

  def test_the_refusal_never_sends_a_build_to_another_terminal(self):
    # a build there, without the session's live values, would write them in clear, and a release would then match it
    self.marked_log()
    self.rewrite_transcript(f"{self.MARKED}\n\nwritten after the last build")
    with mock.patch("sys.stderr", new=io.StringIO()) as refused:
      self.assertEqual(self.release("1\n")[0], 1)
    self.assertIn("never from another terminal", refused.getvalue())
    self.assertNotIn("in one command", refused.getvalue())

  def test_release_keeps_a_live_value_blocked(self):
    live = "live-value-of-the-token-1234567890"
    hook = {"session_id": self.session, "cwd": str(self.main), "transcript_path": str(self.path)}
    self.rewrite_transcript(f"{self.MARKED}\n{live}")
    me = self.pontos.me_of(self.session, hook)
    self.pontos.REMOTE = str(self.root / "drive")
    with mock.patch.dict(os.environ, {"GITHUB_TOKEN": live}):
      self.pontos.write_spool(self.session, self.pontos.build_session(me), set())
    with mock.patch.dict(os.environ), mock.patch("sys.stdout", new=io.StringIO()):
      os.environ.pop("GITHUB_TOKEN", None)
      self.pontos.command_redact(type("Args", (), {"session": self.session[:8], "dry_run": False}))
      self.release("1\n")
    self.assertIn("the live value of $GITHUB_TOKEN", self.state()["blocked"][next(iter(self.state()["blocked"]))])
    self.assertEqual(self.on_drive(), [])

  def test_release_keeps_a_log_that_shrank_blocked(self):
    self.marked_log()
    state = self.state()
    state["files"] = {key: {"turns": 99} for key in state["releasable"]}
    self.pontos.save(self.root / f"state/sessions/{self.session}/state.json", state)
    self.release("1\n")
    self.assertIn("the log shrank", self.state()["blocked"][next(iter(self.state()["blocked"]))][0])

  def test_release_lists_the_lines_and_prints_no_value(self):
    self.marked_log()
    _, printed = self.release("0\n")
    self.assertIn("the line after", printed)  # plain words give the owner the context
    for value in ("abcdefghijklmnop", "FAKEWORD", "password"):
      self.assertNotIn(value, printed)

  def test_release_with_no_marker_changes_nothing(self):
    self.pontos.write_spool(self.session, [("2026-10-29", "x.md", "plain")], set())
    self.assertEqual(self.release("")[0], 0)
    self.assertEqual(self.state()["blocked"], {})

  def test_release_never_clears_a_marker_on_a_transcript_it_cannot_read(self):
    self.marked_log()
    before = self.state()
    self.path.unlink()
    self.assertEqual(self.release("1\n")[0], 1)
    self.assertEqual(self.state(), before)

  def end_session(self, calls):
    self.pontos.in_background = lambda *args: calls.append(args)
    stdin = sys.stdin
    self.addCleanup(setattr, sys, "stdin", stdin)
    sys.stdin = io.StringIO(json.dumps({"session_id": self.session, "hook_event_name": "SessionEnd", "reason": "clear",
                                        "cwd": str(self.main), "transcript_path": str(self.path)}))
    self.pontos.hook(None)

  def summarized(self, reply):
    """Ends the session, then runs summarize with the model's reply (a dict, or an exception it raises)."""
    self.end_session([])
    self.pontos.SUMMARY_MIN_TURNS = 0
    self.pontos.REMOTE = str(self.root / "drive")
    asked = []

    def model(text):
      asked.append(text)
      if isinstance(reply, Exception):
        raise reply
      return {kind: reply.get(kind, "") for kind in self.pontos.NOTES}

    self.pontos.ask_model = model
    return self.pontos.summarize(self.session), asked

  def state(self):
    return self.pontos.load(self.root / f"state/sessions/{self.session}/state.json")

  def write_notes(self, *kinds):
    folder = self.root / f"state/sessions/{self.session}/notes"
    folder.mkdir(parents=True, exist_ok=True)
    for kind in kinds:
      (folder / f"{kind}.md").write_text(f"The agent's {kind}\n")
    return folder

  def test_a_session_that_ends_with_no_notes_is_summarized_instead_of_uploaded(self):
    calls = []
    self.end_session(calls)
    self.assertEqual(calls, [("summarize", "--session", self.session)])
    self.assertEqual(self.state()["summary"], {"status": "due", "tries": 0, "end": "clear"})

  def test_a_session_whose_agent_wrote_the_notes_is_only_uploaded(self):
    self.write_notes("title", "summary")
    calls = []
    self.end_session(calls)
    self.assertEqual(calls, [("upload", "--session", self.session)])

  def test_summarize_writes_the_missing_notes_keeps_the_agent_s_own_and_uploads(self):
    folder = self.write_notes("title")
    status, asked = self.summarized({"title": "A model's title", "summary": "What was done.", "decisions": "- Owner, 2026-10-30: yes"})
    self.assertEqual(status, "done")
    self.assertIn("abre o deck", asked[0])
    self.assertEqual((folder / "title.md").read_text(), "The agent's title\n")
    self.assertFalse((folder / "title.generated").exists())
    self.assertTrue((folder / "summary.generated").exists())
    uploaded = next((self.root / "drive/raw").glob("*/*.md")).read_text()
    for line in ("# The agent's title", "What was done.", "pontos-save summarize", "- Owner, 2026-10-30: yes", 'end_reason: "clear"'):
      self.assertIn(line, uploaded)
    self.assertEqual(self.state()["summary"]["status"], "done")

  def test_the_agent_s_note_replaces_a_generated_one(self):
    self.summarized({"title": "A model's title", "summary": "What was done."})
    self.assertTrue(self.pontos.needs_notes(self.session))  # a resumed session gets new ones
    note = self.root / "note.md"
    for kind in ("title", "summary"):
      note.write_text(f"the agent's {kind}")
      self.pontos.command_note(type("Args", (), {"session": self.session, "kind": kind, "file": str(note)}))
    self.assertFalse(self.pontos.needs_notes(self.session))

  def test_a_failed_summary_is_retried_a_few_times_then_left(self):
    status, _ = self.summarized(RuntimeError("claude failed: offline"))
    self.assertEqual(status, "failed")
    self.assertEqual(self.state()["summary"]["reason"], "claude failed: offline")
    for _ in range(5):
      self.pontos.command_retry(None)
    self.assertEqual(self.state()["summary"]["tries"], self.pontos.SUMMARY_TRIES)

  def test_a_short_session_is_not_summarized(self):
    self.end_session([])
    self.pontos.SUMMARY_MIN_TURNS = 100
    self.pontos.REMOTE = str(self.root / "drive")
    self.pontos.ask_model = lambda text: self.fail("the model was asked")
    self.assertEqual(self.pontos.summarize(self.session), "skipped")

  def test_a_blocked_log_is_never_sent_to_the_model(self):
    self.pontos.build_session = lambda me, end=None: [("2026-10-29", f"1300-{self.me['agent']}.md", "### a\nghp_" + "a" * 36)]
    status, asked = self.summarized({"title": "x", "summary": "y"})
    self.assertEqual((status, asked), ("failed", []))

  def test_the_session_summarize_runs_is_never_saved(self):
    os.environ["PONTOS_SUMMARIZING"] = "1"
    self.addCleanup(os.environ.pop, "PONTOS_SUMMARIZING")
    calls = []
    self.end_session(calls)
    self.assertEqual(calls, [])
    self.assertFalse((self.root / f"state/sessions/{self.session}").exists())

  def test_a_long_log_is_cut_in_the_middle(self):
    self.pontos.SUMMARY_HEAD, self.pontos.SUMMARY_TAIL = 3, 4
    self.assertEqual(self.pontos.excerpt("abcdef"), "abcdef")
    self.assertEqual(self.pontos.excerpt("abc-middle-wxyz"), "abc\n\n[... the middle of the log is left out ...]\n\nwxyz")

  def test_another_owner_s_repository_is_not_opted_in_unless_listed(self):
    self.assertTrue(self.pontos.opted_in("getnereus/nereus"))
    self.assertFalse(self.pontos.opted_in("client/app"))
    (self.root / "config").mkdir(exist_ok=True)
    (self.root / "config/allow-list").write_text("client/app  # mine too\n")
    self.assertTrue(self.pontos.opted_in("client/app"))


if __name__ == "__main__":
  unittest.main()

"""The /land e2e mark: the owner's prompt writes it, any other prompt removes it, and nothing else touches it."""

import json
import pathlib
import subprocess
import tempfile
import unittest

HOOK = pathlib.Path(__file__).resolve().parents[1] / "bin" / "claude-land-e2e-mark"


class LandE2EMark(unittest.TestCase):
  def setUp(self):
    self.folder = tempfile.TemporaryDirectory()
    self.directory = pathlib.Path(self.folder.name) / "marks"

  def tearDown(self):
    self.folder.cleanup()

  def prompt(self, text, session="s-1"):
    answer = subprocess.run(
      [str(HOOK)],
      input=json.dumps({"session_id": session, "prompt": text, "hook_event_name": "UserPromptSubmit"}),
      capture_output=True,
      text=True,
      env={"CLAUDE_LAND_E2E_DIR": str(self.directory), "PATH": "/usr/bin:/bin"},
    )
    self.assertEqual(answer.returncode, 0, answer.stderr)
    return self.directory / session

  def test_each_form_of_land_e2e_writes_the_mark(self):
    for text in ("/land e2e", "/land end-to-end", "/land end to end", "  /land push e2e", "/LAND E2E"):
      with self.subTest(text=text):
        self.assertTrue(self.prompt(text).is_file())
        self.prompt("ok")

  def test_another_prompt_removes_the_mark(self):
    self.assertTrue(self.prompt("/land e2e").is_file())
    self.assertFalse(self.prompt("aprovo").exists())

  def test_land_alone_or_e2e_elsewhere_writes_nothing(self):
    for text in ("/land", "/land push", "please /land e2e", "e2e", "/landing e2e", "/land e2e-tests"):
      with self.subTest(text=text):
        self.assertFalse(self.prompt(text).exists())

  def test_marks_are_per_session(self):
    self.prompt("/land e2e", session="a")
    self.prompt("aprovo", session="b")
    self.assertTrue((self.directory / "a").is_file())

  def test_a_session_id_that_is_not_a_plain_name_is_ignored(self):
    self.prompt("/land e2e", session="../escape")
    self.assertFalse((pathlib.Path(self.folder.name) / "escape").exists())
    self.assertFalse(self.directory.exists())

  def test_input_that_is_not_json_passes(self):
    answer = subprocess.run([str(HOOK)], input="not json", capture_output=True, text=True,
                            env={"CLAUDE_LAND_E2E_DIR": str(self.directory), "PATH": "/usr/bin:/bin"})
    self.assertEqual(answer.returncode, 0)


if __name__ == "__main__":
  unittest.main()

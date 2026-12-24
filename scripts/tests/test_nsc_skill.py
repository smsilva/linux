"""The nsc skill: the owner's short form of `/next save clear`. It hands over to the next skill with what the owner
typed after it, only the owner starts it, and it carries none of the rules of `save clear` itself."""

import pathlib
import unittest

SKILLS = pathlib.Path(__file__).resolve().parents[2] / "claude" / "skills"
SKILL = SKILLS / "nsc" / "SKILL.md"


def parts():
    _, front, body = SKILL.read_text().split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in front.splitlines() if ": " in line)
    return fields, body


class NscSkill(unittest.TestCase):
    def test_it_is_typed_as_nsc_and_only_the_owner_starts_it(self):
        fields, _ = parts()
        self.assertEqual(fields["name"], "nsc")
        self.assertEqual(fields["disable-model-invocation"], "true")

    def test_it_calls_next_with_save_clear_and_the_owners_extra_words(self):
        _, body = parts()
        self.assertIn("`skill: next`", body)
        self.assertIn("`args: save clear $ARGUMENTS`", body)

    def test_the_skill_it_calls_exists_and_still_knows_save_clear(self):
        target = (SKILLS / "next" / "SKILL.md").read_text()
        self.assertIn("name: next\n", target)
        self.assertIn("- **`save clear`**", target)

    def test_it_copies_no_rule_of_save_clear(self):
        _, body = parts()
        for command in ("session-prompt save", "session-prompt show", "session-prompt clear", "PROMPT_TEAM"):
            self.assertNotIn(command, body)
        self.assertLess(len(body.split()), 120)


if __name__ == "__main__":
    unittest.main()

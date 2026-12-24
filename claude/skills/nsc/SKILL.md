---
name: nsc
description: The owner's short form of `/next save clear` ("/nsc"): saves this session's prompt and waits for the owner's `/clear`. Only the owner starts it, by typing it; every other phrase belongs to `next`.
argument-hint: "[extra words for the prompt, e.g. what to start with after /clear]"
disable-model-invocation: true
---

Invoke the `next` skill now, through the Skill tool, with `skill: next` and `args: save clear $ARGUMENTS`, and do exactly what it says for `save clear`; any words after `save clear` are the owner's own, to take into the prompt.

This skill has no rules of its own. Where the Skill tool is not available, read `~/.claude/skills/next/SKILL.md` ("Session prompt", `save clear`) and follow it. The `/clear` stays the owner's: no skill can run it.

# Fable

- A second opinion from Fable (the `fable` skill) may be asked at any time, on the agent's own initiative, without asking the owner first.
- A failing test is classified before anyone fixes it: a failure that matches the repository's known-flaky list, or that does not reproduce when the failing test runs alone and whose step the change does not touch, is a flake: file or update its issue, rerun once, and do not count it.
- A real failure gets one fix from the session's own agent. When the same test fails again after that fix, delegate the investigation and the fix to a fresh agent on the Fable model (Agent tool, `model: fable`, `effort: medium`), briefed with the failing test, its log, and what was tried as facts ruled out, not as a hypothesis. When Fable's fix fails too, stop and ask the owner (owner, 2026-12-18).

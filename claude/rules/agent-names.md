# Agent names

The name the `SessionStart` hook gives (`agent-name`) wins over a repository's own session-naming rule, and a subagent works under its session's name.

A tmux window an agent opens for its own work starts with the agent's name, `<agent>-<what>` (`enid-merge-queue`), so the owner sees who opened it; a window that holds a session keeps the session's name alone.

# Agent names

The name the `SessionStart` hook gives (`agent-name`) wins over a repository's own session-naming rule, and a subagent works under its session's name.

A tmux window an agent opens for its own work starts with the agent's name, `<agent>-<what>` (`enid-merge-queue`), so the owner sees who opened it; a window that holds a session keeps the session's name alone.

No window is left behind (owner, 2026-12-31): the work's command is the window's own command, so the window closes when it succeeds (`tmux new-window -d -n <agent>-<what> "bash -c 'set -o pipefail; <command> 2>&1 | tee <log> || exec bash'"`); one kept open by a failure is closed by its agent as soon as the failure is read.

---
name: room-rejoin
description: Use when the owner asks to restart an agent's session so that it is connected to a Triton room ("reinicia conectado na sala", "reentra na sala", "entra na sala do Triton", "/room-rejoin", "rejoin the room", "restart connected to the room"), or when an idle session should be woken by a room's messages and was not started by `nereus rooms join`. Saves the session prompt and restarts the session under the same name with nobody at the keyboard, through the `claude-room-rejoin` script.
---

# Restart a session connected to a Triton room

A room's message wakes an idle Claude Code session only when `nereus rooms join` started it. Run inside a running session, `nereus rooms join` connects it with no restart, but a message then waits for the session's next tool result: enough for a session that is busy, not for one that must answer while idle. To be woken, the session has to end and start again. One script does it the same way each time:

```bash
claude-room-rejoin \
  --agent "<name>" \
  --room "<room>" \
  --directory "<folder>" \
  --end-session
```

It opens a tmux window that ends the agent's session once it is idle, joins the room there under the same name, accepts Claude Code's warning on development channels (that one only, matched whole), turns `/remote-control` on and types the prompt that points at the session prompt the ended session left. When the session does not get that far, `agent` starts in its place under the same name and tells the owner why. Nobody has to be at the machine (owner, 2026-12-23).

**The title stays:** the Claude app goes on showing the session as `<agent>: <title>`. The script reads the title of the session it ends (a rename, in Claude Code's file of the session, else the one it was started with) and gives it to `nereus rooms join --title`, which opens Claude Code with Remote Control on under it. A nereus without that option shows the name alone: the title waits in the new session's environment as `AGENT_TITLE`, for a restart after `nereus` is updated. Never type `/remote-control <agent>: <title>`: Claude Code sends the words as a prompt and the agent acts on them. `--title "<words>"`, in English, gives the title by hand; `--dry-run` says what the app will show.

## Steps

1. **Check it is needed:** look for the join among the session's parents. `nereus rooms peer list` does not tell: a session that joined from inside is `Ready` too, and nothing wakes it.

   ```bash
   pid="$(agent-name list | awk -v name="<name>" '$1 == name && $4 == "alive" { print $3 }')"
   ps -o args= -p "$(ps -o ppid= -p "${pid}")"
   ```

   A line with `nereus rooms join` means messages wake the session already (unless it has `--no-wake`): say so and stop. A session opened by hand after a boot (`claude -r <session>`) has no such parent: it comes back outside the room, whatever it was before, and needs the restart.
2. **Values:** `--agent` is this session's own name unless the owner names another; `--room` the one the owner names, otherwise leave it out (the script takes the room of the folder's git origin); `--directory` the session's home checkout.

   **`--permission-mode`:** the default is `bypassPermissions`, as `agent` opens every anchored session (owner, 2026-12-23), fit for a room only the owner and their agents write in. In a room other people or their agents write in, a message that tricks the agent runs commands with no approval in the way: tell the owner and propose `--permission-mode auto`, and never pick `bypassPermissions` there without their word.
3. **Save the session prompt first** (`/next save`), only for this session. The new session reads nothing of this skill, so the prompt says what it does at the start: prove the connection (`nereus rooms peer list` shows its row `Ready`), create again what died with the session (timers of `CronCreate`, background waits, subagents) and tell the owner in one line that it is back. Work in another tmux window goes on: name the window and its log.
4. **Run** the script with `--dry-run` and read it (its last line is the title), then without. The script checks the room before it changes anything.
5. **Tell the owner** in one line, in pt-BR, that the session restarts now and comes back under the same name, and **finish the turn**: the script ends the session only after five seconds idle, and a background command or subagent still running dies with it, as does a text the owner left typed and not sent.

`--end-session` is for this session, on the owner's word to restart it. For another agent's session, leave it out unless the owner named that session: the script then waits (two hours, `--wait <seconds>`) for the `/exit` typed there, and that agent saves its own prompt first.

## On failure

- **The session never ended** (it stayed busy, or a dialog was open): nothing started, and it goes on as it was. The window stays open with a shell: read it with `tmux capture-pane -p -t <pane> | tail -20` (the script prints the pane), say what failed and run it again.
- **The new session says the prompt was not found:** it is in `~/.claude/prompts/<repo>/` or still in the repository's `session-prompts` folder; read it and follow it.
- **The new session says no live session was found:** the old one had ended before the script looked, so the prompt it names may be another session's: read it and ask the owner before following it.
- **The new session is not in the room:** `agent` started instead, and its first prompt says why. Fix that before another try; a Triton login that ran out needs the owner's browser.

The folder trust and bypass permissions dialogs look like the channels warning and mark "No, exit": never send a key to a dialog that was not read whole.

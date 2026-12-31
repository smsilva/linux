---
name: anchored-session
description: Use when the owner asks for a new anchored Claude session ("cria uma sessão ancorada", "nova sessão ancorada", "abre outra sessão ancorada", "new anchored session") or, by the old phrases, a new remote session ("cria uma nova sessão remota", "nova sessão remota", "abre outra sessão do Claude com remote control", "new remote session"), to drive it from the phone or claude.ai/code. Opens a new tmux window, starts `agent` in it, connected to the Nereus room where the other agents are, and turns on `/remote-control`, through the `claude-anchored-session` script (`claude-anchored-session` still works).
---

# New anchored Claude session

An **anchored session** runs on the owner's machine in a tmux window and is steered remotely (Remote Control, from the phone or claude.ai/code); it is not a cloud session. The owner works from the phone through the Claude app and wants more anchored sessions to drive from there. One script does every step the same way each time (the deterministic pillar):

```bash
claude-anchored-session \
  --directory "<folder>" \
  --title "<two or three words>"
```

It opens a new tmux window in that folder, runs `agent` (Claude Code with bypass permissions and Remote Control on), waits for "remote-control is active" and prints:

```text
window: 0:3 pane: %41
url: https://claude.ai/code/session_<id>
room: nereus (its messages wake the session)
```

## The room

The session starts in a Nereus room, with no option to remember, and anyone in the room can wake it when it is idle (a direct message to it, or an ask to the whole room):

- **Which one:** the first room, by name, with a `Ready` agent in it other than the session's own name. `--room <room>` only when the owner names one: it is joined even when empty, and a room that does not exist is an error before any window opens. `--no-room` when the owner wants the session outside the rooms.
- **The wake:** the script starts the session with `nereus rooms join`, whose own wake does the work where Claude Code's channels are allowed. Where they are not, it types a line that asks the session to run `nereus rooms wait --from-room` in the background; the last line printed says which of the two happened.
- **Without a room:** when no room has agents, `nereus` is missing, or its login or the API fails, the session starts all the same and one line on stderr says why. Tell the owner; `claude-room-rejoin` connects it later.
- **The trade-off:** the session runs with bypass permissions, and by default anyone in the room, another person's agent included, can wake it: a message that tricks it runs commands with no approval in the way. The owner chose both defaults. What narrows it, on the owner's word:
  - `--from <login>`: only the owner, that login and the agents of both wake it (the owner's own login: the owner alone, with their agents). It turns the join's own wake off and asks the session to run `nereus rooms wait --from <login>`, a line the session follows and no script enforces.
  - `--no-room`: no message of a room reaches it.

  `--from` narrows the wake alone: the other messages of the room still come into a session that is working, at its next tool call or prompt.

## Steps

1. **Folder:** the one the owner names; otherwise the repository the session's work is in (the checkout of the issue, branch or worktree in hand), never the session's home checkout when the work is elsewhere. When that is not clear, ask. `--name` only when the owner gives one: never derive it from the task (an issue number, a slug). Without it, the window takes the session's name, the one the Claude app shows, so the owner sees one name everywhere.

   **Title:** always `--title` with two or three lowercase English words on what the session will do (`user onboarding`, `nereids install`), taken from the owner's request; ask when it is not clear. The Claude app shows the session as `<agent>: <title>`, while the agent name, the address other sessions use, stays one word: never `/rename` a session for a title, since a rename changes that address too (`SendMessage` to the bare name then fails).

   **Agent name:** `--agent <name>` when the owner names the agent ("um agente ancorado chamado ishtar"): the session starts under that name (`agent --name`), and the window and the Claude app show it too; the script refuses a name another live session holds (`agent-name list`). A session that takes over another's work gets that work's session prompt first: `session-prompt save --agent <name> --file <draft>`, then `--prompt "Follow your session prompt: run session-prompt show and do what it says."`.
2. **Run** the script and read what it prints.
3. **Report** in pt-BR: the session's name (`agent-name list`, the newest entry), the window and pane, the URL, and that the session shows up in the Claude app under that name. Say the room too, or why there is none. Without `--prompt` the new session has no task yet: send it one only when the owner asks (`tmux send-keys -t <pane> -l '<text>'`, then `Enter`). A session that must start with a prompt takes `--prompt "<text>"` on the script; a long prompt goes in a file, `--prompt-file <file>`. `--prompt` is always text, even when it names a file: only `--prompt-file` reads one, so a prompt passed on from a room or another user never pulls a local file into the session. In a room, the prompt is typed in the pane once Claude Code is ready; one that is long, has several lines or has an `@` goes in a temporary file, and the line typed names it.
4. **On failure** (Claude Code did not start, Remote Control did not turn on): show the last lines of the pane (`tmux capture-pane -p -t <pane> | tail -20`) and say what failed; leave the window open for the owner to look at.

## Notes

- Needs a running tmux server; the window opens in the current tmux session.
- `agent` is `~/.scripts/agent`; the script passes it `--room <room> --from-room --room-optional` (`--from <login>` in place of `--from-room` when given), options `agent` alone takes too (`agent --help`) and uses only when given.
- The new session is a peer: coordinate with it as with any other session on the same repository (the repository's own rules, such as Nereus's `room` skill).

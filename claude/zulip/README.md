# Zulip

A PoC (2026-12-04): Zulip as the window where the owner reads what the local agents do, instead of one tmux window that carries the anchored agent, every subagent's result and the peers' messages. Each anchored agent is a stream, each subagent or task a topic inside it, and only what needs the owner notifies.

## Layout

| Event (Claude Code hook) | Stream | Topic | Notifies |
| --- | --- | --- | --- |
| `SubagentStop` | `<agent>` (the `agent-name` of the session) | the subagent's description | no |
| `Stop` (the main turn ends, with no subagent still running) | `<agent>` | `main` | only when the text has a 🔴 or 🟠 item, then posted whole |
| `Notification` (a permission, a question, the agent's own push; not `idle_prompt`, which posts nothing) | `<agent>` | `needs-owner` | yes, mentions the owner |
| `PostToolUse` on `SendMessage` or Triton's `post_room` | `peers-room` | the repository | only an `[ask]` |
| `SessionStart` (not on `compact`) | `<agent>` | `main`: where it started | no |
| `SessionEnd` | no message | resolves `main` and `needs-owner` | no |

A message carries a summary (the first 3 lines, at most 400 characters) and the path of a file with the whole text, under `~/.local/state/zulip-agents/out/<agent>/`. Streams are created on first use, with the owner subscribed.

Two facts of Claude Code 2.1.336 the hook depends on, found in the PoC:

- `SubagentStop` carries no `last_assistant_message`: the subagent's result is the `message` of its last `SubagentHandback` tool call, read from `agent_transcript_path`; the topic is the `description` in the transcript's `.meta.json`.
- `Stop` fires at the end of every turn, also the turns a session ends while its background subagents still run, and wakes again when they end. The hook skips a `Stop` whose `background_tasks` has one `running`, so `main` gets one message per task, not one per wake.

What ended is resolved, so what is open in Zulip is what is still alive: a subagent's topic is posted already resolved (Zulip's `✔ ` prefix), `needs-owner` is resolved at the session's next `Stop` (it went on, so the owner answered), and `main` and `needs-owner` at `SessionEnd`. The hook keeps one file per open topic under `~/.local/state/zulip-agents/open/`, with a message id to move; a resolve moves the whole topic quietly, merging into an earlier `✔ ` one. Search `-is:resolved` hides the rest.

The peers' messages are mirrored on the sender's side, by the hook on the tool that sends them, so each one is posted once, whatever the transport.

## Pieces

- `compose.yaml`: Zulip 13 from [docker-zulip](https://github.com/zulip/docker-zulip), five containers (zulip, postgresql, rabbitmq, redis, memcached), served only on `https://zulip.localhost:9443` with a self-signed certificate. Zulip refuses a host without a domain part; `*.localhost` resolves to loopback with no `/etc/hosts` entry (RFC 6761).
- `init.py`: creates the organization, the owner's user (realm owner) and `agents-bot`; idempotent.
- `scripts/bin/zulip-agents`: `up`, `init`, `status`, `down`, `purge`.
- `scripts/bin/zulip-agents-hook`: the hook; reads the hook's JSON on stdin, posts through the REST API (`POST /api/v1/messages`), trusts only the server's own certificate, never fails the session (errors go to `~/.local/state/zulip-agents/hook.log`). `--dry-run` prints the message instead.
- `hooks.json`: the hooks, all `async`, wired in `claude/settings.json` since 2026-12-04 (the owner, for the 20-minute run); this file is for a session started with `--settings`.

Secrets and config stay out of the repository, in `~/.config/zulip-agents/` (mode 700): `compose.env` (the services' passwords), `env` (server URL, bot e-mail and API key, owner id, owner password), `cert.pem`.

## Run

```bash
zulip-agents up
zulip-agents init --email owner@example.com --name "Owner"
zulip-agents status
```

Log in at `https://zulip.localhost:9443` with `ZULIP_OWNER_EMAIL` and `ZULIP_OWNER_PASSWORD` from `~/.config/zulip-agents/env`. Without that file the hook does nothing, so the hooks can stay wired while Zulip is down.

## Next steps

- Two-way: a reply in Zulip reaches the agent (an outgoing webhook or the events API into the session).
- The provocation: the thread lives in Triton (a NATS subject per conversation, history in JetStream), and Zulip becomes one pluggable window, like the dashboard.
- The phone: the Zulip mobile app needs a certificate it trusts and a host it can reach (Tailscale, a real domain).

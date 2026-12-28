# Settings sync

`~/.claude/settings.json` is one of two things, by the machine:

- **The owner's personal machine: a link** to the repository's [`claude/settings.json`](../settings.json), made once by `claude-settings-sync link` (owner, 2026-12-28).
- **Every other machine: a plain file of its own.** Tools installed there that configure Claude Code (a telemetry installer, on every install or update) write their `env` with a plain write, which follows a link, so a link would carry that machine's configuration into this public repository.

Claude Code replaces a link with a plain file when a setting is saved (a plugin turned on, a model's effort, #239). On the linked machine the `SessionStart` hook puts the link back when the plain file holds nothing new; when it does, the hook names what is new and leaves the file, for it to be brought into the repository first.

The repository's file stays the versioned source of the hooks, permissions, plugins and the rest. [`claude-settings-sync`](../../scripts/bin/claude-settings-sync) brings into the live file what the repository's file has and the live file lacks, and never removes or changes what only the live file holds (the machine's own `env`, a `modelSettings` Claude Code saved, a machine-only hook).

| Command | What it does |
| --- | --- |
| `claude-settings-sync check` | lists the entries missing from the live file, then the values that differ; exit 1 when one is missing |
| `claude-settings-sync sync` | adds the missing entries, after a backup next to the live file (`settings.json.bak-<time>`); `--overwrite` also takes the repository's value where they differ |
| `claude-settings-sync hook` | the `SessionStart` hook: one line, to the owner and the session, when an entry is missing, the link could not be put back, the versioned file holds private data, or a change made through the link is not committed |
| `claude-settings-sync link` | makes the live file a link, after a backup; refused while it holds something the repository lacks |
| `claude-settings-sync unlink` | makes it a plain file again, with the same content |
| `claude-settings-sync guard` | refuses private data in the versioned file, by its place and never its value: an `env` name outside the script's list, an e-mail, a token, a private key, a name such as `password`, a URL not on github.com |

A hook is matched by its command inside the groups of the same event and matcher: a hook added to an existing group of the repository lands in that group of the live file. A value present in both files and different (a setting changed by hand or by Claude Code) is left alone and does not raise the warning; `check` lists it.

## After a change to `claude/settings.json`

Once it is on `main` and the main clone is pulled, the next session's `SessionStart` warns that an entry is missing; run `claude-settings-sync sync`. Claude Code picks up a hook added to the settings file in the sessions already running. It applies a changed `env` to them too. Values of `env` are taken literally (no `${HOME}`): the path of the session's git hooks starts with `~/`, which git itself expands.

## Machine effects

- `guard` also runs in the `pre-commit` of a Claude Code session (`scripts/bin/claude-git-hooks/dispatch`) and in the test suite; a commit from the owner's own shell is seen by the suite alone. It knows the usual shapes, not every secret.
- `link` keeps a mark in `~/.local/state/claude-settings-sync/linked`; `unlink` removes it.
- `install.sh` turns a link without that mark into a copy of the file it pointed to, then runs `claude-settings-sync sync`; it no longer deletes the live file.
- `sync` writes `~/.claude/settings.json` (mode 600) and one backup per write next to it. To undo a sync, copy the backup it printed back over the live file.

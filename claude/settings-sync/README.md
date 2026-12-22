# Settings sync

`~/.claude/settings.json` is a plain file of this machine, not a link to the repository's [`claude/settings.json`](../settings.json). Two programs write to it:

- Claude Code, when a setting is saved (a plugin turned on, a model's effort): it replaces a link with a plain file, so a link never lasts (#239).
- Tools installed on the machine that configure Claude Code themselves (a telemetry installer, on every install or update): they write their `env` with a plain write, which follows a link, so a link would carry this machine's own configuration into this public repository.

The repository's file stays the versioned source of the hooks, permissions, plugins and the rest. [`claude-settings-sync`](../../scripts/bin/claude-settings-sync) brings into the live file what the repository's file has and the live file lacks, and never removes or changes what only the live file holds (the machine's own `env`, a `modelSettings` Claude Code saved, a machine-only hook).

| Command | What it does |
| --- | --- |
| `claude-settings-sync check` | lists the entries missing from the live file, then the values that differ; exit 1 when one is missing |
| `claude-settings-sync sync` | adds the missing entries, after a backup next to the live file (`settings.json.bak-<time>`); `--overwrite` also takes the repository's value where they differ |
| `claude-settings-sync hook` | the `SessionStart` hook: one line, to the owner and the session, when an entry is missing |

A hook is matched by its command inside the groups of the same event and matcher: a hook added to an existing group of the repository lands in that group of the live file. A value present in both files and different (a setting changed by hand or by Claude Code) is left alone and does not raise the warning; `check` lists it.

## After a change to `claude/settings.json`

Once it is on `main` and the main clone is pulled, the next session's `SessionStart` warns that an entry is missing; run `claude-settings-sync sync`. Claude Code picks up a hook added to the settings file in the sessions already running. It applies a changed `env` to them too. Values of `env` are taken literally (no `${HOME}`): the path of the session's git hooks starts with `~/`, which git itself expands.

## Machine effects

- `install.sh` turns an old link into a copy of the file it pointed to, then runs `claude-settings-sync sync`; it no longer deletes the live file.
- `sync` writes `~/.claude/settings.json` (mode 600) and one backup per write next to it. To undo a sync, copy the backup it printed back over the live file.

# Agent names

Every agent session on this machine has a unique name from the active lists of names, lowercase (owner, 2026-10-31, lists 2026-11-04). The rule the agents follow is [`claude/rules/agent-names.md`](../rules/agent-names.md); this page is how it works.

## Lists and configuration

The lists live in `lists/`, one file per list, named in English. Each line holds a name, then spaces, then a short description in English, so the name keeps its meaning (owner, 2026-11-23); `agent-name` takes only the first word, a test fails when a line has no description, and another when a list is not in alphabetical order. A line that starts with `#` gives no name, so a name commented out (`#alicent  ...`) stays in its list, in its place, and is never given until the `#` goes (owner, 2026-12-04). The lists: `candomble` (19 orixás of Brazilian Candomblé, Ketu nation, 9 of them commented out, active; a living faith, so the descriptions stay respectful and no orixá is left out of the file, Exu included; owner, 2026-11-28), `mesopotamia` (40 names, 6 of them commented out, from the *Epic of Gilgamesh*, related Mesopotamian myths and records, such as Nanni's complaint to the copper merchant Ea-nasir, active; no villains or monsters, other than Ea-nasir), `nereids` (17 Nereids of Hesiod's *Theogony*, off), `series` (40 characters, 18 of them commented out, of famous TV series that premiered from 2021 on, off; no villains, killers or names of crime series, and no names that clash with tools, such as `loki`), `folklore` (28 figures of Brazilian folklore, off; one word per figure where the name allows, such as `mula` for the Mula sem Cabeça; owner, 2026-12-04) and `nato` (the NATO phonetic alphabet in the ICAO spelling, off).

`config`, with `~/.config/agent-names/config` on top of it key by key, chooses: `lists` holds the active lists in order; `scope` is `list` (finish one list, then the next) or `all` (one pool); `order` is `listed`, `alphabetical` or `random`. Today: `lists=candomble`, `scope=all`, `order=random`: 10 names, shuffled. A machine that wants other names sets them in its `~/.config/agent-names/config` (`lists=nato`, for one), which git never sees. `agent-name config` shows what is in force.

## The names go round, like hurricane names

Since 2026-11-03, each session takes the next free name of the queue, and a new round is built only when the queue ends, so no name comes back before the whole round has passed, even at random. With every active name in use at once: `ploto-2`, `eudora-2` and so on.

The reference is the Atlantic hurricane names, kept by a World Meteorological Organization (WMO) committee: six lists of 21 names, one per year, recycled every six years; each storm takes the next name, and a season that runs out of names goes on in a supplemental list (the [National Hurricane Center's page](https://www.nhc.noaa.gov/aboutnames.shtml), the [WMO's 2021 decision](https://public.wmo.int/node/20645)). Taken from it: the next name in order, and a second list when the first runs out (the suffix here). Not taken: the rotation here follows the configuration instead of the year, and no name is ever retired. The storms' own names stay out, so no session carries the name of a tragedy.

## Reserved names

`reserved` holds the names that may not be an agent's (the platform's own, and those of Nereus's controllers); a test fails when a list holds one. A controller that takes a name from the myth adds a line there.

## The hooks

`SessionStart` runs `agent-name hook`, which takes the next free name (atomically, under `flock`, in `~/.local/state/agent-names/`, one file per name, `.queue` for the names still to come) and puts "Your name is <name>" in the session's context; `SessionEnd` frees it. A freed name, or one whose process is gone (a crash, a kill), comes back on its turn. `/clear` keeps the name.

`agent-name list` shows every name in use, its session, pid and whether it is still alive. `nato-name` stays as an alias of `agent-name` for the sessions started before the rename.

## The launcher

`agent` reserves the name before Claude Code starts and passes it as `--name`, so other sessions see it in `ListAgents` and the owner sees it in the session list. The `SessionStart` hook names the tmux window after the session, also when the session is resumed with a bare `claude --resume`, unless the window was named by hand or by another session; the `SessionEnd` hook (but not `/clear`) gives a window that still bears the session's name back to tmux's own name, and `agent` does the same after a `claude` that died without its hook. It turns on Remote Control under that name by default, or as `<name>: <title>` with `agent --title <words>` (or `-t`; `claude-anchored-session --title`), so the Claude app shows what the session is about while the agent name, the address `SendMessage` uses, stays one word; a `/rename` (or a hook's `sessionTitle`) changes that address too, and the bare name then no longer reaches the session (owner, 2026-12-16) (`--local`, `-l`, leaves it off, and so does `AGENT_REMOTE=false` in the environment); `claude-anchored-session` does the same in a new window. `claude-room-rejoin` gives the title of the session it restarts to `nereus rooms join --title`; with a nereus that has no such option the app shows the name alone, and the title waits in the session's environment (`AGENT_TITLE`). `/remote-control <name>: <title>` typed in a session sends the words as a prompt and gives no title. `agent -n <name>` (or `--name`) asks for that name: `agent-name acquire --name <name> --exact` takes it, or the launcher stops before Claude Code starts when another live session holds it, or the name is invalid or reserved (owner, 2026-11-24).

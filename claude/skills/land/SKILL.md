---
name: land
description: Commits pending changes, pushes, opens the PR and rebase-merges it into main ("commit push pr complete"); `/land end-to-end` (or `/land e2e`, "end to end", "até o cluster") then delivers the merge to where it runs, building, releasing and deploying in a new tmux window; `/land e2e until HH:MM` keeps that go until a time, `/land e2e always` until `/land e2e stop` (or `stop all`, every session's); `/land push` sends one push notification when it ends
disable-model-invocation: true
---

Named `land`, not `ship`, since Claude Code's built-in `/ship` (commit, push and PR, never a merge) took that name (owner, 2026-11-23).

Take the working tree all the way to `main` in one go. Stop and report on any failure — never force past a failing hook, check, or merge.

## Options

- **`push`** (`/land push`): run this skill and then the `push` skill, in sequence, with no further question (owner, 2026-11-18). "Done" for the push is the end of this skill: the merge announced (step 7), or the step it stopped on. Send exactly one `PushNotification` as the `push` skill says, leading with the PR and its short description and the outcome (merged sha, or the failure and what the owner must do).

- **`end-to-end`** (`/land end-to-end`, `/land e2e` or `/land end to end`, or the owner says "end-to-end", "e2e", "até o cluster", "entregar no cluster", "chegar no cluster"; owner, 2026-11-28; `e2e` and "end to end" added 2026-11-30): after step 7, run step 8, **Deliver**: the merge is done only when the change runs where the owner uses it. Plain `/land` stays as it is: the PRs merged, nothing deployed. The owner's word here is the go for the deploy, the kept cluster included (Nereus `docs/agent/rules.md`, "Production may break"), for this change only; the hook `claude-land-e2e-mark` records it as a mark of the session until the owner's next message, and the Nereus guard `guard-kept-cluster` lets an agent move the kept cluster only while the mark exists (owner, 2026-12-02). It combines with `push`: the notification then waits for the delivery's outcome.

- **`e2e until HH:MM`** (`/land e2e until 18:00`, any form of `e2e`, `push` allowed before it or at the end; owner, 2026-12-26): the same as `end-to-end`, and the owner's go holds for every green delivery of this session until that time, today, in the machine's local time. The owner's other messages do not end it; the plain mark of `/land e2e` still lasts only until the next message. Read the outcome in the hook's `claude-land-e2e-mark:` context, never in the go's file, and tell the owner the end it gives:
  - "recorded until": run the steps for what is pending; with nothing to land yet, only confirm the end. Deliver what merges later without asking again. Start no deploy after the end: ask for a new go.
  - "No timed go was written" (a time already past, over 24 hours away, or malformed, such as an hour of one digit): land nothing and deploy nothing, say why, and say that an earlier timed go ended too.
  - No such context: the hook did not run, so there is no go. Stop and tell the owner.
  - A new `until` replaces the active one. The go belongs to this session: after `/clear` there is none, and a session resumed before the end still has it.
  - A guard that does not know the timed go yet refuses the deploy: tell the owner, never look for another way.

- **`e2e always`** (`/land e2e always`, the same forms; owner, 2026-12-26): the same as `e2e until`, with no end. The go belongs to the session the owner typed it in, never to a name: it holds for that session, a resume included, and for the one that follows its `/clear` in the same Claude process; every other start has none, and the owner types it again. The hook says at a session's start that it has one (since when, for which project) or that a former session's does not hold in it: tell the owner. It opens the deploy only, what `/land e2e` opens, and nothing more of the kept cluster. The hook's context says "standing go is active", or "No standing go was written" and why: then do as for a refused `until`. `until` and `always` replace each other, and the context says what ended.

- **`e2e stop`** (`/land e2e stop`, or `/land stop`): ends the plain mark, the timed go and the standing go of the session at once; the context says which. `/land e2e stop all`, from any session, ends every go of every session on this machine. A stop with no `claude-land-e2e-mark:` context did not stop anything: tell the owner so, and that the goes may still hold. Run none of the steps below: start no deploy, say what is already running, and confirm to the owner.

- **Only the owner types these orders:** never type one into a terminal, schedule it or relay it as a prompt. `claude-land-e2e-mark --guard` refuses the calls it recognizes, some harmless ones too; it stops a mistake and is not proof against a hostile agent (a text built when the command runs, a script written to a file first, or an order typed in several browser or terminal calls gets through).

## Steps

1. **Commit** — follow the `commit` skill, with one exception: on a branch not yet merged, fold fixes to an existing commit into that commit (`git commit --amend` when it is `HEAD`, otherwise `git commit --fixup <sha>` + `GIT_SEQUENCE_EDITOR=: git rebase --interactive --autosquash main`). Where a commit-msg hook refuses a `fixup!` message (Nereus's Conventional Commits check), rebuild instead: `git fetch origin && git rebase origin/main` first, then `git reset --soft origin/main` and recommit one commit per topic. Never reset onto an `origin/main` the branch does not descend from: when `main` has moved, the index keeps the old base's files and the new commit reverts what `main` gained.

2. **Organize** — `git log --oneline main..HEAD` must show one Conventional Commit per topic. Squash or split until it does.

3. **Push** — `git push --force-with-lease --set-upstream origin <branch>`.

4. **PR** — detect the host via `git remote get-url origin`.
   - Write the description to `/tmp/<branch>-pr.txt` with the Write tool, never `cat >` in a shell command (markdown, repo-relative paths, `## Summary` + `## Test plan`; tick only the checks you actually ran).
   - Reuse an open PR for the branch if one exists (`gh pr list --head <branch>`); otherwise `gh pr create --base main --head <branch> --title "<conventional title>" --body-file /tmp/<branch>-pr.txt`.
   - Bitbucket, or `gh pr create` failed: show the compare/new-PR URL and stop — merge is manual there.
   - When the branch's worktree holds a superpowers SDD workspace (`.superpowers/sdd/<plan>/progress.md`, git-ignored), copy it to the session's scratchpad before the merge and put every `Ruling:` line in the PR description under "Rulings the agent made" (owner, 2026-11-28): the worktree is removed after the merge, and in the Nereus machines run (#2400) the ledger and review files lived only there, so the deferred review minors were lost until rebuilt by hand into getnereus/nereus#2412.

5. **Merge** — `gh pr merge <number> --rebase --delete-branch`. Never a merge commit.
   - **A repository with a merge queue** (Nereus: `scripts/merge/queue`, getnereus/nereus#3839) — never `gh pr merge` there: once the PR's reviews ran and its body says so, `gh pr edit <number> --add-label merge-queue`, then wait in the background, 2 hours at most, until the PR is no longer open or the label is gone (`gh pr view <number> --json state,labels`). A draft waits forever: mark it ready first. Closed without a merge, or the 2 hours over: stop and report the output of `scripts/merge/queue status` (no session may be running `queue watch`). Label gone and PR still open: the queue left a comment with the failure lines; report it, fix it and label again. No push after the label, which takes the PR out of the queue. The queue announces the merge itself, so skip step 7.

6. **Sync** — `git checkout main && git pull --ff-only`.

7. **Announce** — `main` changed under every other session on this repository. List them (`ListAgents`; keep the ones whose working directory is this repository or one of its worktrees) and send each, with `SendMessage`, one `[release]`: the issue and PR with their short descriptions, the merged sha, the paths the merge changed (`git diff --stat <old-main>..origin/main`) and "rebase onto main". When the repository has its own protocol (Nereus: the `room` skill, `docs/agent/peers.md`), follow its format. No peer: send nothing.

8. **Deliver** (only with `end-to-end`) — take what merged to where it runs, then prove it there.
   - **Find the repository's own path**, never invent one: its agent docs first (Nereus: `docs/agent/publish.md` for `make release`, `docs/guides/operate/kept-cluster-update.md`, `scripts/deploy/live --help`; the kept cluster is `k3d-nereus`), then its `Makefile` and `scripts/`. Pick the smallest path that moves what changed: the CLI on the `PATH` (`make cli`), one image, or a release and the deploy (Nereus: `make release`, then `make kept-update` in the main clone pulled to the merge: it builds the CLI and the images, upgrades `k3d-nereus` in place with its own profile and ends with `scripts/deploy/kept-smoke`; `scripts/deploy/live` does not move the images the Helm values pin, getnereus/nereus#2538). No path found: stop and report what is missing, never deploy by hand-built commands.
   - **Run the long commands in a new tmux window** of this session's tmux session that closes itself when they succeed and stays open when they fail: `tmux new-window -d -n <agent>-deliver-<slug> -c <main clone> "bash -c 'set -o pipefail; <command> 2>&1 | tee /tmp/<agent>-deliver.log || exec bash'"`, never `tmux send-keys` into a shell, which leaves the window behind. The log is named after the agent: show its `tail -f` line at once so the owner can follow from the phone. Commands that need the owner (an interactive login, a credential prompt) are handed over as `! <command>`, never typed for them.
   - **Credentials come from the existing logins** the docs name (Nereus: `GHCR_TOKEN="$(gh auth token)"` when it holds `write:packages`); never print them, never ask for a token in the chat.
   - **When the merge touched the repository's own CLI** (Nereus: any path under `cli/**`), update the CLI on the owner's `PATH` from the main clone after pulling it (Nereus: `make cli` in the main clone), then prove the `PATH` runs the new code with an output only the new version gives (`nereus --version` printing the released version, or an import check of the changed function), because on 2026-11-28 the `nereus` on the `PATH` was a fixed uv-tool copy of the previous release, so the delivered fix never ran on the owner's machine.
   - **Prove it live** with an output only the new change produces (the verification rule): the new version or commit the platform reports, the new field or text the change added, read from the running system (an API call, the page, `kubectl --context <ctx>` read-only; Nereus: the API's `/healthz` `commit` equals the merge's short hash, which `kept-smoke` checks along with every Nereid's digest). A smoke test that passed before the change too proves nothing alone.
   - **On failure, stop the line:** a broken deploy stops every other step until it is back (Nereus "Production may break"); report what broke, the log lines and the fix proposed, and never force past it (no `FORCE=1`, no `--reset-values`, no delete) without the owner's word.

## Report

- PR number with its title, and the merged commits (`<sha> <subject>`)
- Absolute path of `/tmp/<branch>-pr.txt`
- What was verified and what was not (e.g. syntax check only, service not enabled)
- The peers told (or none)
- With `end-to-end`: what was built and deployed (versions, digests or the release), the log path, the live proof (the command and the line it printed), or the step it stopped on

# Workflow

- Walk Skeleton is always preferred approach for development: ship a thin end-to-end slice early for feedback
- `CLAUDE.local.md` is always in every repository's `.gitignore` (a local, unversioned file, like `HANDOFF.local.md`)
- Every change goes into its own worktree and branch, never on `main` (or the repository's trunk), and reaches `main` through a PR. A session may have its home in the main clone (one per tmux window), which is only read and pulled; `claude-guard-main-clone` refuses commits and edits there, except files git ignores. Create one with the repository's own helper (`scripts/worktree/new` in Nereus) or `git worktree add ../<repo>-<slug> -b <type>/<slug> origin/main`.
- PRs (Bitbucket and GitHub): detect the host via `git remote get-url origin`; write the markdown description to `/tmp/<branch>-pr.txt` with the Write tool (it creates the folder a branch with a slash needs), with repo-relative paths only (absolute paths in chat). GitHub: `gh pr create`, falling back to `https://github.com/<org>/<repo>/compare/<branch>?expand=1`. Bitbucket: show `https://bitbucket.org/.../pull-requests/new?source=<branch>&t=1`.
- Merging PRs: rebase merge (`gh pr merge --rebase --delete-branch`), never a merge commit; first reorganize the branch into one Conventional Commit per topic and force-push it.
- Bulk mechanical file work and parallel subagents (one issue each): follow the `fan-out` skill. Branch hygiene and post-merge cleanup of the local clone: follow the `branch-cleanup` skill. Writing or changing a bash or Python script: follow the `bash-scripts` skill.
- Before spawning subagents, run `claude-usage-5h`: exit 1 (the 5-hour window forecasts above 100% at its reset) means hold them back; exit 2 means no fresh reading, so go on.

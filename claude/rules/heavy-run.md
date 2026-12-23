# Heavy run

- Heavy work (a test suite, a linter over the tree, a build, a cluster run) starts through `heavy-run <command>`, never bare and never under a lock agreed by message: it takes one of the machine's slots, or waits and says why. The number of slots follows the machine alone (cores, memory, pressure) by the table in [`claude/heavy-run/README.md`](../heavy-run/README.md). One test file is not heavy, nor is the suite of smsilva/linux (`python3 -m unittest discover -s scripts/tests`): run it bare, without waiting for a slot (owner, 2026-12-23).
- `claude-guard-heavy-run` refuses the commands listed in `claude/heavy-run/commands` outside it; a script or a Makefile target that runs something heavy calls `heavy-run` itself.
- A wait can outlast the Bash timeout: start a long run with `run_in_background: true`. `heavy-run --status` shows the slots, who holds them and each reading with the rule it triggered.

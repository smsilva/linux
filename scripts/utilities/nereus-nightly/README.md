# nereus-nightly

Runs Nereus's `make nightly` (getnereus/nereus#4626) every day at 02:00, on `origin/main`: every case of the browser tests, the contract tests and the presentations' end-to-end tests, which a merge round leaves out. They run one after the other, each through `heavy-run`, so they wait for a merge round that still runs.

Each suite's result goes to the data product `nereus-checks` of the local instance's data Reef, as every other run of this machine does: the suite, pass or fail, how long it took, the first failure and the commit, under the agent `nightly`. With the instance down, the runs stay in the local history and the next run sends them.

The timer runs only while the user has a session open, and a night the machine was off is skipped.

## Commands

```bash
systemctl --user list-timers nereus-nightly.timer
systemctl --user start nereus-nightly.service        # run now
journalctl --user --unit nereus-nightly.service      # what passed and what failed
ls /tmp/nightly-*.log                                # the whole log of each suite
```

## Install

```bash
. scripts/utilities/nereus-nightly/install.sh
```

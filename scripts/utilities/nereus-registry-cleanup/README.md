# nereus-registry-cleanup

Runs Nereus's `scripts/registry/cleanup --apply` (getnereus/nereus#2151): the local docker images every hour, the registry once a day. It removes every tag of the local k3d registry (`localhost:5111`) and every local docker image of Nereus that is not the latest release, not in use (by a docker container or a Pod of any k3d cluster) and older than 24 hours, then runs the registry's garbage collection. The scenes' builds filled the registry with 12.6 GB in a few days; the first run left 4.0 GB.

The collection is skipped while a scene's cluster exists (a scene may be pushing); the tags are still removed, and the next run frees their blobs. Before the run, the service fetches the tags of Nereus's main clone, since the latest release is its highest tag `v*`.

## When it runs

The timer calls `hourly` at :30 of every hour. It first removes the docker images (`--only docker`), which needs no lock: the scenes build about 2,000 a day, and while they waited for the registry's lock they piled up to more than 4,000 (2026-12-23).

Then comes the registry (`--only registry`), left alone while its last cleanup that worked (`~/.local/state/nereus-registry-cleanup/last-success`) is under 23 hours old. Else it asks for the resource `registry` of Nereus's `scripts/lock/resource` and gives up at once while an end-to-end test holds it, to try again an hour later. Past 72 hours it waits for up to 15 minutes.

Until 2026-12-23 it ran at 04:30 and waited in the line of the lock, first come, first served: behind a contract test of an hour, it held back every test with a cluster that came after it, one of them for 45 minutes with its `heavy-run` slot taken (getnereus/nereus#3840).

## Commands

```bash
systemctl --user list-timers nereus-registry-cleanup.timer
systemctl --user start nereus-registry-cleanup.service    # run now
journalctl --user --unit nereus-registry-cleanup.service  # the last runs
~/git/getnereus/nereus/scripts/registry/cleanup           # the plan, without removing anything
```

## Install

```bash
. scripts/utilities/nereus-registry-cleanup/install.sh
```

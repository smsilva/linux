# Heavy run

On 2026-12-03 five Claude Code sessions ran their test suites at the same time on one 8-core laptop: the load average reached 62 during a call and the machine was too slow to use. The sessions then agreed, by message, to wrap every heavy run in one `flock`, which brought the load down and held only while each agent remembered it (smsilva/linux#306). `heavy-run` (`scripts/bin/heavy-run`) is the deterministic version: heavy work (a test suite, a linter over the tree, a build, a cluster run) takes one of the machine's slots, and the number of slots follows the machine alone (its cores, memory and pressure) by the table below. The rule the agents follow is [`claude/rules/heavy-run.md`](../rules/heavy-run.md); `claude-guard-heavy-run` refuses a heavy command started outside it.

## Usage

```bash
# Run a heavy command in a slot; it waits while there is none, and its exit code is the command's
heavy-run make test

# Give up after 10 minutes with no slot: exit 75, and the command did not run
heavy-run --max-wait 600 -- make lint test

# The slots now, who holds them, and each reading with the rule it triggered
heavy-run --status

# Who holds each slot and who waits, in order, as two tables without the readings
heavy-run --status --output table

# The same for a program, as JSON: `running` (slot, holder, command, cwd, since) and `waiting` (place, entry, cwd, asked, and how long that command waited before)
heavy-run --status --output json

# What the table says for readings you give instead of measuring
heavy-run --status --reading cpu-pressure=45 --reading memory-available=20

# The decisions of the last 6 hours: when the slots were fewer, why, and how long each run waited
heavy-run --history --since 6h

# Let the cluster ceiling climb to 4 scene clusters again, after 3 overloads in a row banned it
heavy-run --unban 4

# Take a run of your own out of the line, by the entry --status shows
heavy-run --cancel 3
```

A run that gets a slot at once prints nothing of its own. A run that waits says why on stderr, in one line, and again only when the reason changes:

```text
heavy-run: waiting: 1 of 1 slot held by enkidu (sleep 6, 4s); 1 slot because cpu pressure 45.0% (40% or more: at most 1)
heavy-run: running in slot 1 after 2s
```

With a slot free, a run that asks within 30 seconds of the last grant, its run still going, waits for the rest of them ([the settle time](#the-settle-time)):

```text
heavy-run: waiting: 1 of 2 slots held by enkidu (sleep 100, 3s); no new slot because last grant 2s ago (under 30s ago, with a slot held: no new slot)
heavy-run: running in slot 2 after 27s
```

The runs that wait stand in line ([the queue](#the-queue)): one that asked later says who it waits for and its place.

```text
heavy-run: waiting: 1 of 2 slots held by enkidu (sleep 100, 31s); no new slot because earlier run gilgamesh (make docs-build, waiting 29s) (asked first and a slot is free for it: no new slot); place 2 in line
```

`heavy-run --status`, in those 30 seconds:

```text
Slots: 2 now, 1 held
  slot 1: enkidu, pid 59270, 2s, make test-e2e-tenancy (/home/me/git/nereus-344-scene), scene: 4.0 GiB reserved for 9m58s more
Readings:
  cores                 8        base 2  <- decides
  memory available      56.7%    25% or more: no limit
  cpu pressure          4.2%     under 20%: no limit
  memory pressure       0.0%     under 10%: no limit
  memory full pressure  0.0%     under 5%: no limit
  io pressure           1.9%     under 40%: no limit
  cluster ceiling       3        learned from the scenes' runs, 1 to 5
  cluster limit         3        lowest of memory 3 (11.7 GiB over the floor at 4.0 GiB a cluster: 2 more than 1 running), ceiling 3
  clusters              1        not a scene: no limit
  memory reserved       4.0 GiB  18.1 GiB available - 4.0 reserved - 0.5 for a small command = 13.6 GiB, the floor of 6.4 or more: no limit
  last grant            2s ago   under 30s ago, with a slot held: no new slot  <- decides
```

`<- decides` marks the readings that give the number of slots, and the last grant or the memory reserved when it is what makes a run wait. With runs waiting, a `Waiting: <n>` block after the slots lists them in their order, each with the entry `--cancel` takes, as `place 1, entry 3: gilgamesh, pid 4242, 1m29s, make docs-build (/home/user/git/repo), suite`. `heavy-run --status -- <command>` reads the clusters and the memory reserved for that command's class.

## The history

`heavy-run` records every decision it makes, so one can answer later when and why the slots were fewer and how long each run waited (smsilva/linux#347). Each event is one JSON line of `events.jsonl` in the state folder, appended under the gate: `grant` (the slot, the slots held and the seconds waited since the run first asked), `wait` and `pause` (once, and again only when the reason changes, as the line on stderr), `release` (the seconds the slot was held and the command's exit code; a scene's also carries its `outcome`, [what its run taught the cluster ceiling](#the-cluster-ceiling), which `--history` shows as its rule), `timeout` (`--max-wait` passed) `ceiling` (the cluster ceiling moved: `from`, `to` and its `cause`), `ban` and `unban` (a number of clusters banned or lifted, [the cluster ceiling](#the-cluster-ceiling)). Every line has the time with its offset, the pid, the session's name (`AGENT_NAME`, as `--status` shows the holder), the command's class and its command line, the slots the decision gave, the rule that decided (the rows `--status` marks with `<- decides`, joined by `; `) and every reading. Past 10 MiB the file moves to `events.jsonl.1`, one generation kept (`EVENTS_BYTES`). A log that cannot be written says so on stderr and never stops a run.

`heavy-run --history` prints the log as a table, the older generation first; `--since <duration>` (`90s`, `30m`, `6h`, `2d`) keeps the last part of it. It reads only:

```text
TIME                 EVENT    WHO     CLASS  SLOTS  WAITED/HELD         RULE
2026-12-10 10:42:07  wait     enkidu  suite  1      waited 0s           cpu pressure 47.3% (40% or more: at most 1)
2026-12-10 10:44:31  grant    enkidu  suite  2      waited 2m24s        cores 8 (base 2)
2026-12-10 10:51:02  release  enkidu  suite  2      held 6m31s, exit 0  cores 8 (base 2)
```

A `release` repeats the decision of its `grant`, or a scene's shows its outcome (`slow: exit 0 with 3 clusters in 1h1m, 2x or more the 30m0s of its runs alone: the climb waits`). A `ceiling` line shows the move in the WAITED/HELD column and its cause as the rule:

```text
2026-12-11 14:03:51  ceiling  ahsoka  scene  2      ceiling 3 -> 2      1 OOM kill in the kernel while 3 clusters ran
```

## The table

The number of slots is a pure function of the readings (`decide` in the script): the same readings always give the same number, the tests give it readings and check the number, and no model takes part. The cores give the base, each other reading says the most slots it allows, and the number is the lowest of them. The last row is not a number: it holds a new grant back after the last one ([the settle time](#the-settle-time)). `heavy-run --table` prints this table from the constants the functions use, and a test fails when the two differ:

| Reading | How it is read | Value | Slots |
| --- | --- | --- | --- |
| cores | the machine's CPUs | known | base: 1 per 4 cores, at least 1 |
|  |  | unknown | base 1 |
| memory available | `MemAvailable` over `MemTotal` in `/proc/meminfo` | under 10% | pause |
|  |  | under 25% | at most 1 |
|  |  | 25% or more | no limit |
|  |  | unknown | at most 1 |
| cpu pressure | `some avg10` of `/proc/pressure/cpu` | 40% or more | at most 1 |
|  |  | 20% or more | at most 2 |
|  |  | under 20% | no limit |
|  |  | unknown | at most 1 |
| memory pressure | `some avg10` of `/proc/pressure/memory` | 30% or more | pause |
|  |  | 10% or more | at most 1 |
|  |  | under 10% | no limit |
|  |  | unknown | at most 1 |
| memory full pressure | `full avg10` of `/proc/pressure/memory` | 5% or more | pause |
|  |  | under 5% | no limit |
|  |  | unknown | at most 1 |
| io pressure | `some avg10` of `/proc/pressure/io` | 40% or more | at most 1 |
|  |  | under 40% | no limit |
|  |  | unknown | at most 1 |
| cluster ceiling | the most scene clusters the scenes' runs have shown the machine holds, kept in the state folder (`cluster-ceiling.json`): one step down per incident with an OOM kill of the machine (the kernel's, less a cgroup's at its own memory.max, or systemd-oomd's) or a memory pause while a scene ran, or a scene at it that ran 1h30m or more, one step up after 3 clean runs at it, 6 hours or more after its last change; a run at it 2x or more its command's median alone (5 runs or more) is slow and does not count | 1 to 5 | the cluster limit's top |
|  |  | a number of clusters that overloaded 3 times in a row, with no run free of overload at it between (never 1) | banned: the limit stays under it until `heavy-run --unban <n>`, and `--status` warns |
|  |  | never learned (no file) | 3 |
|  |  | unknown (a file it cannot read) | 1 |
| cluster limit | the lowest of the clusters running plus those the memory over 20% of `MemTotal` fits, each the larger of 4 GiB and the running ones' average (their containers' cgroups: `memory.current` less `inactive_file`), and the cluster ceiling | known | that number, at least 1 |
|  |  | memory pressure 5% or more, cpu pressure 40% or more, or one of them unknown | the clusters running, at least 1 |
|  |  | the running clusters' memory unknown | the clusters running, at least 1 |
|  |  | memory or ceiling unknown | 1 |
| clusters | the running k3d clusters named `nereus-scn-*`, the scenes' throwaway ones (`docker ps`), less the orphans whose test has ended (getnereus/nereus#2640), or the scenes holding a slot when they are more (a cluster shows only once its scene brings it up) | the cluster limit or more | pause for a scene, no limit for the rest |
|  |  | under the cluster limit | no limit |
|  |  | unknown | at most 1 for a scene, no limit for the rest |
| weight | the command | `make test`, `make checks`, `make test-integration-browser` | counts as 2 slots, or as all of them while there are fewer |
|  |  | any other run in a slot | counts as 1 |
| small commands | the class of the command: neither a scene nor a suite | small | no slot: at most 2 at a time, held by the memory rows, the reserved one included, and by cpu pressure: 20% or more allows 1, 40% or more none |
|  |  | small, still running after 120 seconds, with no run inside it that holds a slot or waits for one | counts as a slot, and leaves its place to the next small one |
| memory reserved | `MemAvailable` less the memory reserved by the slots granted in the last 10 minutes and by the run that asks: a scene 4 GiB, a suite 2 GiB, anything else 0.5 GiB | under 20% of `MemTotal` | no new slot |
|  |  | 20% of `MemTotal` or more | no limit |
|  |  | unknown | no limit |
| last grant | the time of the last grant whose run still holds its slot: `last-grant` in the state folder, or the newest grant among the held slots (their own records) once that run has ended | under 30 seconds ago, with a slot held | no new slot |
|  |  | 30 seconds ago or more, or no slot held | no limit |
|  |  | unknown with a slot held (no time on record, or a slot held by a plain `flock`) | no new slot |

- **An unknown reading never raises the number.** A machine reading that cannot be read allows one slot.
- **The machine alone decides** (owner, 2026-12-22, smsilva/linux#390). An audio call, the load average and Claude's two usage windows took part until then. In 19 hours of the log, a call that could not be read held the machine at one slot for about 300 minutes with someone waiting, at a median cpu pressure of 1.3%, and the load per core held it for about 430 more, where cpu pressure had a median of 9.3% at two slots. The usage windows are Claude's budget, not the machine's: the rule that a session reads `claude-usage-5h` before spawning subagents stays (`claude/rules/workflow.md`).
- **The lowest level is a pause, and only memory reaches it** (and the clusters, for a scene alone). A machine short of processor time slows down evenly, and one run at a time was enough on 2026-12-03, so the cpu and io pressure never go under one slot: a session's work still moves. A machine short of memory does not slow down evenly: one more suite sends it into swap or to the kernel's OOM killer, which costs every session more than the wait. Under 10% of memory available, with 30% of memory pressure (`some avg10`) or with 5% of full memory pressure (`full avg10`), no new run starts until the reading recovers; the runs already started go on. A paused run says so, and `--max-wait` bounds the wait.
- **The number is read when a run asks for a slot,** every 5 seconds while it waits (`--poll`) and when a settle time ends. A lower number never stops a run that already holds a slot.

## The readings

- **Cpu pressure** is the only processor signal, in two steps: 20% or more allows two slots, 40% or more one. The load average counts the tasks in line, those waiting on the disk included, and says nothing of how long they wait.
- **Pressure stall information** is the reading picked beyond CPU and memory: the kernel's own measure of the share of the last 10 seconds in which some task waited for the processor, for memory or for the disk. It is what "the machine is slow" means, it moves within seconds where the load average takes a minute, and it tells a machine waiting on the disk from one waiting on the processor, which the load average adds together.
- **Memory pressure is read two ways** (smsilva/linux#344): `some avg10` (some task waited on memory) and `full avg10` (every task waited at once: the machine does no work while it lasts). `full avg10` at 5% pauses before `some avg10` reaches 30%. A third, `some avg60`, measured the same over a minute, and went on 2026-12-22 (smsilva/linux#390).
- **The clusters** are the running k3d clusters named `nereus-scn-*`, the throwaway ones Nereus's scenes bring up, counted by their server containers' labels (`docker ps --no-trunc --filter label=app=k3d`, at most 5 seconds; unknown when `docker` is missing or fails). A scene's cluster grows for minutes after the settle time (3.3 GiB in its first 2 minutes on 2026-12-07, and still growing), so with the [cluster limit](#the-cluster-limit) of them running no new scene starts; the other commands still do. An unknown count lets one scene run at a time. The kept cluster (`nereus`, 5 to 10 GB) is not counted: it is there all day.
- **An orphan is never counted** (getnereus/nereus#2640): a scene killed with SIGKILL runs no trap and leaves its cluster. Nereus's `test/lib/cluster` writes each test's reservation, `nereus-scene-reservations/<cluster>` in `XDG_RUNTIME_DIR` (else the state folder), as `<pid> <start time>`; a cluster whose reservation names a process that no longer runs, or a pid now with another start time, is an orphan, left out of the clusters and the cluster memory, and Nereus's next end-to-end test deletes it. A cluster with no reservation is counted. When a run has paused on clusters for 5 minutes (`CLUSTER_NOTICE`), heavy-run says once which clusters it counts and which orphans it leaves out, so the session reading its log asks the owner instead of waiting in silence (on 2026-12-20 a run waited 4 hours on four orphans).
- **The cluster memory** is what the scene clusters' containers hold, read from their cgroups (`memory.current` less `inactive_file` of `memory.stat` under `/sys/fs/cgroup/system.slice/docker-<id>.scope`, as `docker stats` counts it), with no `docker stats` call: the same `docker ps` gives the ids. Unknown when a container's cgroup cannot be read.
- **The class of a command** comes from its words (`classify`, the patterns in `CLASSES` at the top of the script): a scene is Nereus's `make test-e2e`, `make test-e2e-*` and `make test-contract`, the scripts behind them run directly (`test/core`, `test/e2e/<name>`), or `k3d cluster create` (getnereus/nereus#3465, 2026-12-20: the old `make scene`, `make scene-*`, `test/scene` and `test/scene-*` became these; `make scene` and `make scene-*` now only print a hint, so they are small); a suite is `make` with `test`, `test-<name>`, `checks`, `deck-test` or `shellcheck`, a `pytest`, a `unittest discover` or a `docker build`; anything else is small, `make lint` and `make docs-build` included (see "The small commands"). The slot file records it, and `heavy-run --status -- <command>` shows the readings for that command's class.
- **Not read:** the power source and the temperature. Neither took part in the incident, and a processor slowed down by heat already shows as pressure.

The 40% of cpu and io pressure come from the machine on 2026-12-03 (8 cores, 32 GB). With one suite running under the agreed lock, over 3 minutes: load 21.6 to 28.9 (2.7 to 3.6 per core), cpu pressure 46% to 62%, io pressure 12% to 26%. With no run under the lock, over 20 seconds: load 3.3 to 4.0 (0.41 to 0.50 per core), cpu pressure 2% to 5%, io pressure 1% to 2%. Memory pressure stayed at 0% and the memory available between 59% and 64% in both. So one heavy suite on 8 cores passes 40% of cpu pressure, and while it does the next one waits. The step of 20% for two slots is the owner's, of 2026-12-22, on 16 cores: over 19 hours, cpu pressure had a p90 of 18% and a maximum of 62%. They are constants at the top of the script.

That overload (smsilva/linux#344) is what the reservations, the clusters, the earlier memory pressure rows and the process group come from. The load average reached about 530 on the 16-core, 31 GB machine, with the journal logging memory pressure from 10:53 to 11:02, while until 10:50 the load had stayed at 0.4 to 1.1 per core: the queue was tasks waiting on memory and swap, not on the processor. Five slots were held at 10:42, under every threshold, with the kept cluster (5 to 10 GB) and throwaway scene clusters growing after their grants, which the instant readings counted only against new grants; and a `make scene-presentations` whose heavy-run had been killed kept running, with its cluster, in no slot.

## The cluster limit

The number of scene clusters a new scene may join follows the machine (`cluster_limit` in the script, pure as `decide` is, which calls it). Until 2026-12-11 it was a constant, 2 and then 3; a scene had waited an hour behind two others with memory to spare, and three clusters on a busy day may be one too many. The clusters it counts are the larger of those `docker ps` shows and the scenes holding a slot (`scenes` in the readings; `--status` shows `0, 2 scenes held`): a scene's cluster shows only once the scene has brought it up, so two scenes granted minutes apart would both read the same count, as the log showed on 2026-12-10 (grants 94 seconds and 3 minutes apart both read one cluster). The limit is the lowest of:

- **The memory:** the clusters running plus those that fit in the memory over the floor (`MemAvailable` less 20% of `MemTotal`, the reservations' floor), each new one counted at the larger of 4 GiB (a scene's reservation) and the running clusters' average. Three clusters holding 18 GiB count 6 GiB each; a young cluster still counts 4. With clusters running and their memory unknown (a cgroup it cannot read), no new cluster: counting them at 4 GiB could raise the limit.
- **The pressure:** with `some avg10` of memory pressure at 5% or more (half of the row that holds one slot) or cpu pressure at 40% or more, or either unknown, no new cluster: the limit is the clusters running.
- **The [cluster ceiling](#the-cluster-ceiling),** learned from the scenes' runs.

It is never under 1, so a scene on a machine with no scene cluster is held only by the rows every run meets (the memory available, the memory reserved). An unknown memory or ceiling allows 1. `--status` shows the limit with each part in the row `cluster limit`, and when the clusters pause a scene the rows `cluster limit` and, when it gave the limit, `cluster ceiling` decide with them, on stderr and in the events log.

## The cluster ceiling

The memory says how many clusters fit now, not how many the machine holds once they have grown and the suites around them run. The ceiling is that second number, learned from what the scenes' runs show: it goes down when a run overloads memory and back up, slowly, when runs at it end clean (`judge` and `learn` in the script, both pure). It is a reading of `decide`, like the others: the state is in `cluster-ceiling.json` in the state folder, written under the gate when a scene releases its slot.

- **While a scene runs,** heavy-run reads, every 10 seconds (`SAMPLE_SECONDS`) and once more at its end, the memory rows that pause, the clusters and the OOM kills since its grant: the kernel's (`oom_kill` of `/proc/vmstat`) and systemd-oomd's, which the kernel's count leaves out (its journal lines that start with `Killed`, `journalctl --unit systemd-oomd`, no root needed; systemd-oomd runs on this machine). The clusters of the run are the most it saw, at least the clusters at its grant plus its own; the clusters of an overload are those when it first showed, the larger of that sample's and the one before (a scene's own cluster may be gone by its last sample). A scene of 4 hours with 3 clusters in its first hour and an OOM kill in its fourth, with 1, is judged by 1.
- **A container's own OOM is not the machine's** (smsilva/linux#355): the kernel's `oom_kill` counts every OOM kill, a cgroup that reached its own `memory.max` included (a pod with a low limit inside a scene's cluster), which says nothing about how many clusters the machine holds. The kubelet keeps the two apart (a container's OOM, the node's memory pressure), and so does heavy-run: the `oom` of each top cgroup's `memory.events` (`system.slice`, `user.slice`, ...; hierarchical, so each limit reached counts once) moves only when a cgroup reaches its own limit, never in a global OOM. The machine's OOM kills are the kernel's less those, never under 0; the release's cause names the container's (`exit 1 with 1 container OOM kill (a cgroup at its own memory.max) and no machine OOM kill nor memory pause: an ordinary failure`). A container's OOM with memory at its pause is an overload all the same, by the pause. Cgroups it cannot read count every kernel OOM kill as the machine's, as before; a cgroup's OOM that killed nothing (memory freed in time) hides one of the machine's, which the memory pause still shows.
- **An overload** is an OOM kill of the machine or a memory reading at its pause (memory available under 10%, `some avg10` at 30% or more, `full avg10` at 5% or more) while the scene ran, whatever its exit: memory ran short. The ceiling goes one step down, never under 1, and a `ceiling` event records the move and its cause. **One incident lowers it once** (TCP NewReno's one reduction per loss event): every scene running through an OOM kill sees it, so a scene granted before the last lowering changes nothing; without that, one OOM kill with 3 scenes running took the ceiling from 3 to 1 and banned 3 (smsilva/linux#351's first version, found in review). One step whatever the clusters: an overload with fewer clusters than the ceiling more likely came from something else (a browser, a suite), and with as many N-1 is one step anyway.
- **Kills it cannot count** (no `oom_kill` line, `journalctl` failing) teach nothing: the release's `outcome` says `unknown`. A heavy-run killed by SIGKILL teaches nothing either, as nothing of it runs at the release.
- **An ordinary failure** is a non-zero exit with neither: a test that failed, which says nothing about the machine and teaches nothing. A `137` (SIGKILL) alone is one too, since anyone may send it. The exit code alone could not tell the two apart; the kernel's counter and the pressure can, and neither needs root (`journalctl -k` would, in its grep, and the cluster's containers are gone by the time a scene's trap has deleted them, so `docker inspect` cannot see their `OOMKilled`).
- **A scene's duration** (smsilva/linux#355): its usual one is the median of the last 20 runs of the same command line that ended clean with one cluster (`release` events in the log, `SLOW_WINDOW`), once there are 5 of them (`SLOW_RUNS`). At the ceiling, a run of 1h30m or more (`SCENE_BUDGET`, from its grant, the owner's budget for a scene) is an overload whatever its exit, lowered once per incident like an OOM kill; a run with exit 0 that took twice its usual or more (`SLOW_FACTOR`) is `slow`: free of overload, but it does not count toward the climb. A command line with no usual duration, as a gameday's of 2 or 4 hours, long by design and its own, is judged by neither. Duration is no early signal (it is known only at the end) and a slow scene is more often the processor than memory, which the cluster limit's pressure already reads: it is the measure of whether that many clusters are worth it. Netflix's concurrency-limits lowers a limit on latency much the same way, with a tolerance of 1.5 to 2 times the base.
- **A clean run at the ceiling** (exit 0, with as many clusters as the ceiling) counts. After 3 of them (`CLIMB_RUNS`), 6 hours or more after the ceiling's last change, a climb or a lowering (`CLIMB_HOURS`), the ceiling climbs one step, up to 5 (`CLUSTERS_MAX`), and a `ceiling` event records it. A clean run under the ceiling says nothing: the ceiling was not tried.
- **Never learned** (no file), the ceiling is 3, the owner's fixed limit until then. A file it cannot read is unknown: the limit is 1 for as long as it lasts, and the next scene's release writes a valid one, starting from 1. A ceiling out of bounds is held to them.
- **A number of clusters that overloads 3 times in a row is banned** (`BAN_FAILURES`): in a row means with no run free of overload at that number between (a clean run, or one exiting 0 under the ceiling, clears its count; an ordinary failure does not). The ceiling never climbs to a banned number again, and the cluster limit stays under the lowest one (`banned from 4 (3)` in its row, `4 or more banned` in the ceiling's), whatever the memory. A `ban` event records it with the last overload, and `--status` warns on its second line until the owner lifts it:

  ```text
  Warning: 4 scene clusters banned since 2026-12-11 14:03 after 3 overloads in a row: the cluster limit stays under 4 (heavy-run --unban 4 to try it again)
  ```

  `heavy-run --unban 4` takes it off, with its count, and records an `unban` event; the ceiling then climbs to it by the usual rule. One cluster is never banned, as the limit is never under 1.
- **A suite or a small command** never teaches it: only a scene brings up a cluster.

## The base

One slot per 4 cores (`CORES_PER_SLOT`), so 4 on a machine with 16. One per 3 cores, so 5 slots, was tried on 2026-12-23 from 06:34 to 07:42 and taken back by the rule set before it (a second opinion from Fable while the owner was away, getnereus/nereus#3840): the p90 of cpu pressure over 60 busy minutes stays under 40%.

| 2026-12-23, with the weights below | cpu pressure, median | p90 | runs waiting, on average |
| --- | --- | --- | --- |
| 05:30 to 06:30, 4 slots | 11% | 25% | 2.8 |
| 06:40 to 07:40, 5 slots | 20% | 44% | 2.7 |

The fifth slot raised the pressure and shortened no wait.

## The weight

`make test`, `make checks` and `make test-integration-browser` count as 2 slots (`HEAVY` and `HEAVY_WEIGHT`), any other run in a slot as 1 (2026-12-23, a second opinion from Fable while the owner was away, getnereus/nereus#3840). The base stands for 4 cores a slot, and these use more: `make test` keeps its 6 workers busy and the browser suite used 4.2 to 4.7 cores, while a scene's cluster used 0.2 to 5.4, the most only while it starts. The `some avg10` of cpu pressure had a p90 of 45% over an hour, 60% with the browser suite beside three scenes, and 40% to 42% with `make checks` beside the browser suite and one scene: neither can happen now, since each of them passes the 4 slots.

- **With fewer slots than a run counts as, it needs all of them:** on a machine that allows one, `make checks` runs alone, and never waits for a number that may not come (`fits`).
- **A run that needs one slot passes it while one is free,** for 10 minutes from when it first asked; after that the free slot is kept for it, as with the memory reserved (`ahead`).
- `--status` counts the slots, not the runs (`Slots: 4 now, 3 held` may be two runs), and shows `counts as 2 slots` on such a run.

## The settle time

After a slot is granted, no other slot is granted for 30 seconds while that run holds its slot. The readings lag behind a run that has just started: `some avg10` is an average over the last 10 seconds, and a suite starts with its lightest step. Without the settle time, runs that start within the same few seconds all read a calm machine and all get a slot, and suites started together are what the incident of 2026-12-03 was.

- **A run on an idle machine never waits for it.** With no slot held nothing is settling: the first run starts at once, and so does the next one after it ends.
- **30 seconds is the owner's, of 2026-12-22** (90 until then): three times the 10 seconds of the reading. The one start measured, on 2026-12-03 (`make lint test deck-test docs-build shellcheck`, alone, 8 cores), passed 40% of cpu pressure only 62 s in, since its linter runs first, so two suites may start together before the pressure shows the first. If the p90 of cpu pressure shows it, raise the settle time, not the thresholds (smsilva/linux#390).
- **It is deterministic.** The time of the last grant is in `last-grant` in the state folder (epoch seconds) and each held slot's own in its record, written and read under the gate, and what it says is a pure function (`settle` in the script) of the slots held, the seconds since that grant and the settle time. `--settle <seconds>` gives another settle time, for tests (0 is none), and a test places the clock by writing `last-grant`, or a held slot's record, in its own state folder.
- **Unknown never raises here either.** With a slot held and no time on record (the file is missing, or is not a time), no new slot is granted until the slots are free. A lock taken with a plain `flock` on a linked slot file records no time, so while it holds its slot no other slot is granted.
- **It counts from the last grant whose run still holds its slot** (until 2026-12-22, from the last grant, whether or not that run was still going). The settle time is there because the readings lag behind a run that has just started; a run that has ended has nothing left to show, and what it added to the pressure only falls from then on, so the readings err on the high side. When the last grant's run is gone, the newest grant among the held slots counts, from each slot's own record: no slot is ever granted within 30 seconds of the grant of a run still going, which is what stops runs started together. Before, each short run that got a slot (a `pytest` on one file) held everyone back for the whole settle time after it ended. A held slot with no time in its record leaves the last grant as it is.
- **It does not cover a command that turns heavy later** than 30 seconds after its start (a build behind a long download, a suite behind a long first step). From then on the readings hold the next run, as they do for the whole of a run.

## The reservations

The readings are instant ones: a run's memory shows in `MemAvailable` only as it grows, and a scene's cluster grows for minutes after its start. So each grant reserves the memory its command's class is expected to take ([the class](#the-readings): a scene 4 GiB, a suite 2 GiB, anything else 0.5 GiB), recorded in its slot file, and a slot is granted only while `MemAvailable`, less the reservations of the slots granted in the last 10 minutes and less the run's own, stays at 20% of `MemTotal` or more. It holds a grant back as the settle time does (`admit` and `reserved` in the script, both pure), and a run held by it says so, with the sum:

```text
heavy-run: waiting: 1 of 2 slots held by pid 4242 (make test-e2e-tenancy, 1m3s); no new slot because memory reserved 4.0 GiB (12.8 GiB available - 4.0 reserved - 4.0 for a scene = 4.8 GiB, under the floor of 6.4: no new slot)
```

- **The sizes:** 4 GiB for a scene is what a scene's cluster reached in its first 2 minutes on 2026-12-07 (3.3 GiB, still growing); 2 GiB for a suite and 0.5 GiB for the rest are the estimates the owner accepted in smsilva/linux#344, still to be measured. They are constants at the top of the script (`RESERVE_GIB`).
- **10 minutes** (`RESERVE_MINUTES`): by then a scene has brought its cluster up and its use shows in `MemAvailable` itself, so its reservation would count twice. Until then it counts in full, on top of what it already shows: the error is on the safe side.
- **The floor, 20% of `MemTotal`** (`MEMORY_FLOOR`): about 6 GiB on the 31 GB machine, above the 10% where the memory available pauses everything, so the reservations stop a scene before the machine reaches that pause.
- **Only held slots reserve.** A run that ended frees its memory, so its reservation goes with its slot. A slot held by a plain `flock`, or by an older heavy-run whose record has no reservation, counts as a suite.
- **An unknown memory never holds:** the memory available, unknown, already allows one slot.
- `heavy-run --status` shows each slot's class and reservation and, in the row `memory reserved`, the sum for a small command, or for the class of the command given after `--` (`heavy-run --status -- make test-e2e-tenancy`).

## The queue

A run that cannot start at once takes a ticket, the next number, and from then on yields to each run with a lower ticket that could take a slot now. Before it, a waiting run that read first took a freed slot, and each grant started the settle time again for everyone: on 2026-12-22 a `make docs-build` waited 15 minutes on an idle machine (load per core 0.3, 1 or 2 of 4 slots held) while another session's short runs, each asked later, took the free slot one after the other.

- **In order of arrival, among the runs that could go.** A run yields to an earlier one that asked within the last 60 seconds past its poll (`QUEUE_STALE`), whose own readings leave a slot free and whose reservation fits the memory. It is a pure function (`ahead` in the script) of the line, the slots held, the memory and the clock. A run that arrives with others waiting is behind all of them, so it gets a slot at once only when none of them could take it.
- **A run that cannot go for a reason of its own is passed.** A scene over the cluster limit reads 0 slots, and the runs behind it take the slots it cannot. It keeps its ticket, so it comes first again as soon as it could go. The runs that pass a scene held by the cluster limit bring up no cluster, so they are not what keeps it waiting.
- **A run waits for its worktree first** (smsilva/linux#392): while a suite or a scene holds a slot in a git worktree, another one of the same worktree takes no slot and is passed, as a scene over the cluster limit is (`busy` in the script). Nereus records one check at a time per worktree, and that wait used to happen inside the slot: on 2026-12-22 a browser suite held one for 12 minutes doing nothing. The worktree is the one that holds the folder the run starts in, or the folder its `-C` or `--directory` names, kept in the run's record. A small command neither waits for a worktree nor holds one. A main clone does not count: sessions start in it whatever worktree their command works in. A `cd` inside a script or a quoted `sh -c` is not seen. The run says `no new slot because worktree nereus-3836-user-identities (taken by slot 4: no slot until that run ends)`, and `--status` ends its place with `waits for its worktree (slot 4)`.
- **A reservation that does not fit is passed for 10 minutes** (`PASS_SECONDS`, the life of a reservation), then the held slots' reservations no longer count against it: the runs behind it wait while their reservations alone would keep it out, and go on while the memory in use keeps it out even with nothing reserved. So a stream of small runs never keeps a scene out with their reservations, and a scene the machine has no memory for never stops the line.
- **Each waiting run says what it read:** at each reading it writes in its file when it first asked, when it last asked, its poll, its class and the slots its own readings gave. A run in line is judged by its own readings, since they depend on its class and on when it read: a run never waits for one that, by what it reads, could not start.
- **A place is an `flock`,** on `queue-<ticket>.lock` in the state folder, as a slot is: the kernel drops it when the run dies, and the next run that asks removes the file. A run leaves the line with its slot or when `--max-wait` passes. A process that is stopped keeps its lock and stops asking, so after 60 seconds past its poll it holds no place until it asks again.
- **Inside a heavy run,** another `heavy-run` runs at once, before any line.
- **At most 8 levels deep** (`MAX_DEPTH`, counted in `HEAVY_RUN_DEPTH`): one more `heavy-run` inside is refused with exit code 78, whatever its class. On 2026-12-30 a script that ran itself through `heavy-run` was small each time, so it ran at once each time: 1857 processes and 24 GiB in 9 minutes. To put a script's heavy part in a slot, write `heavy-run` before that command, never before the script itself.
- **`heavy-run --cancel <entry>` takes a run out of the line.** The entry is the ticket, which `--status` shows next to each place and which names one run while it waits or holds a slot. The run is out of the line at once, so the ones behind it move up; its process reads the cancel at its next reading (within its `--poll`, 5 seconds), says `heavy-run: cancelled by enkidu after waiting 2m10s (entry 3); the command did not run` and exits 79 without starting its command. `--cancel` prints `Cancelled entry 3: enkidu, pid 4242, make docs-build (/home/user/git/repo), waited 2m10s; it ends at its next reading, within 5s` and exits 0, or says why on stderr and exits 1.
- **Only the agent that queued a run cancels it:** the caller's name (`AGENT_NAME`, else the tmux window's agent) must be the one in the entry's record, and with no name on either side (the owner's own terminal) the entry is the caller's. Another's entry is refused with whose it is: `entry 3 is enkidu's (make docs-build), not yours (gilgamesh): only the agent that queued a run cancels it`. It is a check against a mistake, not against intent: the name is an environment variable or a window's name, and every session runs as the same user, who can end any process.
- **Only a run that still waits is cancelled,** decided under the gate, where a run also gets its slot: an entry still in line has no slot, and its run reads the cancel under the same gate before it could take one. A run that already has its slot is refused and keeps running (`entry 3 already holds slot 2 (make docs-build): it keeps running`), and an entry that is not there says so (`no entry 3 in line: ...`). A run of an older `heavy-run` has no entry, so it cannot be cancelled this way.
- **The settle time still holds everyone:** the first in line waits for it as any run does, and the ones behind wait for the settle time of its grant while its run lasts.
- **An older `heavy-run`** (one started before the queue, still waiting) takes no ticket: it takes a free slot when it reads first, as before, and the runs in line do not wait for it. The files are the same but for `queue-*.lock`, which it does not read, and a `place` in the events.

## The small commands

A command that is neither a scene nor a suite takes no slot (owner, 2026-12-22, smsilva/linux#391): it starts at once, at most 2 at a time (`SMALL_AT_ONCE`), held by the memory rows of the table, the reserved one included, and by cpu pressure (`SMALL_CPU`): 20% or more allows one, 40% or more none. The cpu rows came an hour after the rest (2026-12-22, a second opinion from Fable while the owner was away, smsilva/linux#390): five small commands had started at 42% to 67%, most of them scripts with suites inside, and the pressure reached 76%. In the log of that day small commands ran for a median of 39 seconds and one in four waited over 5 minutes behind suites of 15.

- **`make lint` and `make docs-build` are small** (2026-12-23, getnereus/nereus#3840): the longest of 80 runs took 38 seconds, and they waited 8 to 10 minutes for a slot. With a heavier target in the same command (`make lint test`) it is a suite, and past 2 minutes it counts as a slot like any other.
- **They stand in line among themselves.** With 2 running, a third waits for one of them; a suite in line never holds a small command, nor the other way round. A small command waits for no grant to settle, and its own settles nothing. Its 0.5 GiB counts in the memory reserved for everyone.
- **A small command still running after 2 minutes counts as a slot** (`SMALL_SECONDS`), and leaves its place to the next small one. The class comes from the words of the command, which say nothing of what a script does: that day 15 of 75 small commands were agents' scripts of 5 to 16 minutes with suites inside, 2.3 of the 2.8 hours. It goes on running and says once `still running after 2m0s, so it counts as a slot from now on; start each suite inside it with heavy-run, and it takes a slot of its own`; the log has a `long` event. It is what an operating system does with a job of unknown length: it starts in the quick queue and moves down when its quantum ends (the multilevel feedback queue of CTSS, Corbató, 1962). Long ones past the base take the places of the short ones, so they never pile up.
- **A suite started with `heavy-run` inside a small command takes a slot of its own,** and while it holds one or waits for one the script around it does not count: two such scripts would otherwise wait for each other for ever. A small `heavy-run` inside a small one runs at once.
- `--status` lists them after the slots (`Small: 1 running in no slot, at most 2`), a long one among the slots as `counts as a slot`; `--history` shows `2 small` in their `SLOTS` column.

## The slots

A slot is an exclusive `flock` on `${XDG_STATE_HOME:-~/.local/state}/heavy-run/slot-<n>.lock`, the kernel's lock that `flock(1)` takes: the kernel drops it when the holder dies, so a killed run never leaves a slot taken. `gate.lock`, next to them, lets one process at a time count the held slots and take one, so two runs never take the last slot together, and `last-grant` keeps the time a slot was last granted.

- **The holder** writes its process id, its session's name (`AGENT_NAME`; without it, as in a tmux window an agent opened, the agent in session whose name starts the window's: `ellie-merge-queue` is `ellie`'s), its command, its folder, its class and its reservation in its slot file, which is what `--status` and a waiting run show.
- **The command** runs under a leader, a child that does not inherit the lock, so a process it leaves behind never keeps the slot; `SIGINT`, `SIGTERM` and `SIGHUP` are passed on to it, one that arrives while it starts included.
- **The command dies with heavy-run** (smsilva/linux#344). The leader (`heavy-run --lead`, the same script) starts a session and a process group of its own, and the command runs in it; a signal heavy-run passes on goes to the whole group, background processes included (a scene's `checks record` and its `test/e2e/<name>`). The kernel sends the leader `SIGTERM` when heavy-run dies (`PR_SET_PDEATHSIG`, Linux), `SIGKILL` included, which no handler sees; the leader then sends the group `SIGTERM` and, 30 seconds later (`LEAD_GRACE`, time for a scene's trap to delete its cluster), `SIGKILL`. The leader is there because the kernel's signal reaches only the direct child: a `make` would die alone and leave its children running. On 2026-12-07 a killed heavy-run left a `make scene-presentations` running with its cluster in no slot.
- **Not on Ctrl-C's terminal group:** the command is in a session of its own, so a Ctrl-C reaches heavy-run, which passes it on to the group.
- **Inside a heavy run,** another `heavy-run` runs at once (`HEAVY_RUN_SLOT` is set for the command): a Makefile that calls it does not wait for its own parent.
- **A lock taken with `flock`:** a slot file may be a symbolic link to an older lock file. A plain `flock <that file> <command>` then holds that slot, and a run in that slot holds the old lock, so sessions move from the old lock to `heavy-run` one at a time: `ln --symbolic <old lock> ~/.local/state/heavy-run/slot-1.lock`, removed once no session uses the old lock. While a plain `flock` holds that slot, `heavy-run` grants no other one (the settle time).

Exit codes: the command's own; 75 when `--max-wait` passed with no slot, 79 when the run was cancelled in the line (`heavy-run --cancel`), 73 when the state folder cannot be written and 78 when it is 8 levels deep, and in all four the command did not run. A command may exit with any of these itself; the line on stderr (`gave up after`, `cancelled by`) is heavy-run's own.

## The scope

A command that is granted a slot, or a small command's place, runs in a systemd scope of its own (`heavyrun-<pid>-<time>.scope`), all of them in the slice `heavyrun.slice` of the user's systemd. On 2026-12-30 a script that called itself through `heavy-run` took 24 GiB in 1857 processes and froze the desktop: the limit of 8 levels stops that one case; the slice stops any other at 60% of the memory, 18.6 GiB there, with about 10 GiB in use by the rest.

- **The slice holds all heavy runs together** to 60% of the memory and 1 GiB of swap (`SLICE_LIMITS`; the largest merge round measured took 12.1 GiB). Past it the kernel ends a process of a heavy run, never one of the desktop, and systemd ends the rest of that scope. What the commands start in Docker (a k3d cluster) is Docker's and is not in the slice.
- **One scope holds one command** to 4096 tasks (`TASKS_MAX`; the largest merge round measured had 1380).
- **The kernel picks a heavy command first** when the whole machine is short of memory: `oom_score_adj` 500 (`OOM_SCORE`), which the command inherits. Only with a scope: without one the command runs as before.
- **It says why.** The caller sees only 143, 137 or a `make`'s 2, so the leader reads the scope's `memory.events` and `pids.events` and says `out of memory` or `too many processes` on stderr.
- **The leader enters the scope by itself,** and starts the command there. When the user manager is not there or refuses, the command runs as before, without a scope, and the `release` event says why (`scope.missing`).
- **What outlives heavy-run dies in the scope:** when heavy-run is killed, the `SIGKILL` after the grace goes to the whole scope (`cgroup.kill`), a process with a session of its own included, also when the command itself ended at the `SIGTERM`. A command that ends by itself may still leave a process behind, as before.
- **No scope of its own:** a `heavy-run` inside another that holds a slot, which stays in that one's; and a `heavy-run` started under a memory limit of the caller's (`MemoryMax` or `MemoryHigh`, as in `systemd-run --user --scope -p MemoryMax=8G heavy-run ...`, in the slice or out of it), since the move would lift that limit. A limit on the user's manager or above holds either way and does not count.
- **What each command took** goes in its `release` event, as `scope`: `memory_peak` (the page cache included), `anon_peak` (sampled every second), `tasks_peak`, `oom_kills` and `tasks_refused`. A limit of memory for each command comes later, chosen from about a week of these numbers on each machine.
- **Off:** `HEAVY_RUN_SCOPE=off` in the environment, as heavy-run's own tests do.

```bash
# The heavy runs now, with their memory and tasks
systemctl --user status heavyrun.slice

# The anonymous memory of the largest runs recorded, in GiB
jq --raw-output 'select(.scope.anon_peak) | [.scope.anon_peak / 1073741824, .scope.tasks_peak, .command] | @tsv' ~/.local/state/heavy-run/events.jsonl{.1,} | sort --general-numeric-sort --reverse | head
```

## The guard

`claude-guard-heavy-run` (`scripts/bin/claude-guard-heavy-run`, a `PreToolUse` hook on `Bash` in `claude/settings.json`) refuses a heavy command started outside `heavy-run` and names what it matched. The heavy commands are in one place, [`commands`](commands): one regular expression per line, searched in each simple command of the call, with quoted text and heredoc bodies left out. To add one, add its line, and the commands it must refuse and must let run to `scripts/tests/test_heavy_run_guard.py`.

- One test file is not heavy: `pytest` is refused only with no test file named.
- A command that only names a heavy one (`git log --grep`, a search) runs with the name quoted.
- It cannot see a heavy command inside a script, a Makefile target or a quoted `sh -c`; those call `heavy-run` themselves.
- It runs where `~/.claude/settings.json` carries the entry of the repository's `claude/settings.json` (`claude-settings-sync sync`, [`claude/settings-sync/README.md`](../settings-sync/README.md)). Claude Code normally picks up an edit to a settings file's hooks in the sessions already running, so the guard can start refusing in them as soon as the entry is there.

## What it reuses

The lock is `flock(2)` and the readings are the kernel's (`/proc/meminfo`, `/proc/pressure`): what `heavy-run` adds is the table and the wait. GNU parallel's `sem` and task-spooler (`tsp`) give a fixed number of slots and are not installed on this machine; `parallel --load` and `--memfree` hold a start on the load and the memory, with no table to test. The limits of a run are systemd's transient scopes ([the scope](#the-scope)); `CPUWeight` there would change how much of the processor a run gets, a later step.

## Machine effects

- `~/.local/state/heavy-run/` holds `gate.lock`, `last-grant`, `cluster-ceiling.json` (once a scene has taught it), one `slot-<n>.lock` per slot ever taken and the events log (`events.jsonl`, at most 10 MiB, and `events.jsonl.1`), created by the first run; `--status`, `--table` and `--history` write nothing. To undo, with no run in progress: `rm --recursive ~/.local/state/heavy-run`.
- The hook is one entry of `claude/settings.json`, in force once `~/.claude/settings.json` has it; to undo, remove it.
- `heavyrun.slice` in the user's systemd, with its limits in `/run/user/<uid>/systemd/user.control/`, made by the first run and gone at the next boot. To undo now, with no run in progress: `systemctl --user stop heavyrun.slice && systemctl --user revert heavyrun.slice`.
- No timer, no service and no package.

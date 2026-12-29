# Runs

One line per autonomous run, measured with `scripts/numbers` and the session's logs, so that the limits in the skill follow evidence. "Lost rounds" are rounds of the merge queue that ended red or were stopped. With more than one machine or account, a limit, a slot or a line of tests is written with the machine it was read on, never added up.

| Run | Hours | Coordinators | PRs merged | Issues closed / opened | Journeys moved | Batches green / rounds lost | Deploys | Subagents (one machine) | Weekly limit |
|---|---|---|---|---|---|---|---|---|---|
| Nereus, 2026-12-25 21:58 to 2026-12-26 12:06 | 14 | 2, on two machines and two accounts | 58 | 41 / 29 | 5 | 5 / 5 | 5 | 61: 31 Opus, 22 Fable, 8 Sonnet | 52% at 00:00, 60% at 11:12 |
| Nereus, the same run extended to 2026-12-28 09:00 (the row above is its first part) | 59 | 2, on two machines and two accounts | 180 | 132 / 139 | 9 | 26 / 11 | 25 | 188: 115 Opus, 55 Fable, 14 Sonnet, 4 Haiku | 5% at the end, after its reset on 2026-12-28 at 01:00 |
| Nereus, 2026-12-29 10:40 to 20:04, four deliveries to finish and then a stop | 9.4 | 2, on two machines and two accounts | 17, 7 of them this coordinator's | 13 / 17 | 2 | 9 / 1 | on the other machine, not counted | 9: 4 Opus, 5 Fable (aruru's) | 66% at the end, the day's goal |

## What the runs taught

- **2026-12-26:** batches of 8 to 16 pull requests took about an hour of queue each, whatever their size: a full batch is the cheapest one. One round was red on a test the trial had not run in the queue's environment (a variable only the queue sets), and one because the trial had skipped a suite.
- **2026-12-26:** deciding with Fable instead of waiting kept every step moving; the owner's comments came on something that already ran.
- **2026-12-26:** the deploy was the one step that kept waiting for the owner, which is why the standing go exists.
- **2026-12-28:** a merge round of the short form cost as much to lose as to win: its three real reds were tests no branch had run (`scripts/checks/tests` and the browser file that lists every sheet), which `make static` leaves out. Before the label, search the whole tree for the callers and stand-ins of each changed signature, and for the tests that list what a branch adds (a module, a route, a sheet).
- **2026-12-28:** an alert built as `log | grep -m1` stayed silent for 11 minutes, because `grep` buffers what it writes to a pipe, and another fired on a branch name that ended in "red". A wait is a script that polls the file, tried once on a line it must catch and on one it must not.
- **2026-12-28:** two test clusters, a deploy, `make checks` and an agent's load test at once ran the machine out of memory for 10 minutes. A brief limits the copies of a test, not only the cores.
- **2026-12-28:** on one of the two machines (aruru's, 8 cores), the tests' slots were the bottleneck, not the subagents: one slot most of the night, eleven runs in line at the end, three changes unfinished with the 5-hour limit at 12%. Fewer implementers and shorter runs (the changed files whole, one case per function of the rest) deliver more than a fifth branch.
- **2026-12-28:** a branch waited an hour for `make static` and was red on a ratchet that takes seconds by itself: run the cheap checks bare first.
- **2026-12-28:** a rebase with no conflict broke a branch's own test (a module it copies had a new import), found by the other coordinator's review after the push.
- **2026-12-29:** an end-to-end test with the real tools, run on the owner's word, found a bug that two reviews and every suite had missed: through the API a refusal carries no HTTP status, and the command looked at the status. When a change's proof is a test the queue does not run, say so and ask for it before the label; a test of a command also covers the way through the API, not only the direct one.
- **2026-12-29:** that test was first refused by the machine (helm 3 where 4 is needed, a port held by an old container). Check what the test needs before asking for the owner's word.
- **2026-12-29:** a red round came from a test already known to fail (a string the content policy refuses). The proof that the change was innocent was the same file, alone, at the same commit, with and without the fix: minutes, and the change went back with no edit.

# Runs

One line per autonomous run, measured with `scripts/numbers` and the session's logs, so that the limits in the skill follow evidence. "Lost rounds" are rounds of the merge queue that ended red or were stopped.

| Run | Hours | Coordinators | PRs merged | Issues closed / opened | Journeys moved | Batches green / rounds lost | Deploys | Subagents (one machine) | Weekly limit |
|---|---|---|---|---|---|---|---|---|---|
| Nereus, 2026-12-25 21:58 to 2026-12-26 12:06 | 14 | 2, on two machines and two accounts | 58 | 41 / 29 | 5 | 5 / 5 | 5 | 61: 31 Opus, 22 Fable, 8 Sonnet | 52% at 00:00, 60% at 11:12 |

## What the runs taught

- **2026-12-26:** batches of 8 to 16 pull requests took about an hour of queue each, whatever their size: a full batch is the cheapest one. One round was red on a test the trial had not run in the queue's environment (a variable only the queue sets), and one because the trial had skipped a suite.
- **2026-12-26:** deciding with Fable instead of waiting kept every step moving; the owner's comments came on something that already ran.
- **2026-12-26:** the deploy was the one step that kept waiting for the owner, which is why the standing go exists.

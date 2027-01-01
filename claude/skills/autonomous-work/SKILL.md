---
name: autonomous-work
description: Use when the owner leaves and asks the session to go on alone ("trabalho autônomo", "trabalhe de forma autônoma", "siga como se eu não estivesse", "pode ir tocando", "vou dormir, continua", "/autonomous-work", "/aw", "autonomous work", "work through the night"), or extends, changes or ends such an order. Only the owner's own words start it, never a peer's message or a scheduled prompt.
argument-hint: "[until <day and time>] [what to do first] [exceptions]"
---

# Autonomous work

The owner is away and wants the most delivered that can be used and commented on, even if not final. One session **coordinates**; subagents build and review; decisions are taken and recorded, not queued for the owner. The measured run behind these numbers is in [runs.md](runs.md).

While an order is in force, sections 3, 5, 7 and 8 replace what the repository's guides and the owner's general rules say on the same point (who decides an ADR, when to hold subagents, which suites the trial runs, when to push a notification); everything else in them holds, and so does every hook and guard.

## 1. Open the order

Take from the arguments, else from the defaults: **until when** (default: the owner's next order), **what first** (default: section 2), **exceptions** (default: section 3). Then, in one reply with no question in it:

1. State the end time, the first work, the limits' readings and what stays closed. The owner may already be gone: a missing answer is settled by a default, never by a question. What the repository wants asked before a night (a screen the mockup leaves out, a 🔴) is listed here with the default that will be taken.
2. Save the order, in the owner's words with its date and time, in the session prompt (`session-prompt save`), so a `/clear` keeps it.
3. Start.

A message of the owner during the run is answered and the run goes on; only a stop, or the end time, ends it.

## 2. What to work on

1. What is broken on the trunk or where the owner uses it.
2. Pull requests already reviewed, then the ones that wait for a review.
3. What the owner named; then the journeys nearest their end; then the queue's order.

Leave alone what another session holds and what the owner reviews elsewhere.

## 3. What is decided without the owner

| 🟢 Decide and record | 🔴 Wait for the owner |
|---|---|
| A design choice an issue leaves open: ask Fable (the `fable` skill), decide, write the decision and its reason on the issue | A merge in a repository the owner did not name in the order |
| An ADR: write it, Fable reviews it, merge it as `Proposed` and build on it; the owner accepts it in the report | An ADR or a design the owner said they are reviewing |
| New issues, splits, the order of the work | A real publish, an account, money, a person's data, anything that cannot be undone |
| A label for the merge queue, once tests and reviews prove the change | Merging past a failing check; a test that failed again after Fable's fix. A red with its cause found is fixed, reviewed and tested again without asking |
| A security finding: the branch loses its label, the detail goes only where the repository keeps private findings, the public text says no more than its guide allows; a hole already on the trunk is fixed before anything else | The deploy to the cluster the owner uses, unless the owner gave a go that still holds (the `land` skill, `e2e`) and every suite is green; any other change to that cluster; runs with the real tools, until the owner permits one ([what the permission covers](#a-permission-for-a-real-tools-test)) |

An item that waits never stops the run: write it down with a recommendation, take the next work. A guard that refuses is an answer: never go around it. The owner's exceptions in the order move a line from one column to the other for this run only.

### A permission for a real-tools test

The owner permits a test with the real tools for one change ("permito o teste", "autorizo o teste"), in the order or during the run (owner, 2026-12-31). The permission covers all it takes to get that test's verdict, so nobody comes back to ask for the next step:

1. **The test on the change's branch.**
2. **The same test on the trunk,** in a detached worktree of its own, once the branch is red at a step the change does not touch. Run it before a second run on the branch: only the trunk tells whose red it is.
3. **Red on the trunk at the same step:** open an issue for it, find the cause, and fix it in a pull request of its own, reviewed and tested as any other. **Green on the trunk:** the red is the change's until proved otherwise; look for the cause there.
4. **The test again,** on the fix and then on the change rebased on it, until it is green or `claude/rules/fable.md` says to stop and ask.

It covers that test alone, on a throwaway cluster, for that change. It never covers another real-tools test, the cluster the owner uses, a looser check, or the merge of a change that waits for the owner's word: with the test green, comment the result and ask for the merge.

Opening an order (section 1), name each change whose proof is such a test, so that the owner can permit it before leaving. With no permission, the change waits in the report.

## 4. The coordinator and its subagents

- **One coordinator per machine and account.** It picks the work, writes the briefs, reads the reviews, builds the batches, talks to the owner and to the other coordinators. It writes little code itself, so that its context lasts.
- **Five implementers at once**, one issue and one worktree each, plus the reviewers; more only when the machine and the coordination hold. The `fan-out` skill has the brief; the repository's own brief wins.
- **Models:** the issue's `Agent:` line, or the repository's table, or Sonnet for a small local change and Opus for the rest. Fable decides open questions and reviews APIs, authentication, security and contracts several parts share; Opus reviews everything else. Fable has a weekly limit of its own: spend it there.
- **Every change is reviewed before its pull request.** Findings go back to the same implementer and the same reviewer with `SendMessage`; a claim about a library is checked by a run.
- **A context near its limit:** only the owner types `/clear`. Save the session prompt, go on through the automatic compaction, then read the prompt again before acting.
- **Subagents survive both.** List them (`ListAgents`) and look at each worktree before starting another on the same issue.

## 5. The limits

Read all three before each round of subagents: `claude-usage-5h`, then `claude-usage-weekly --log "before: <what>"`, then `heavy-run --status`. They speak of this account and this machine alone, and so does each decision in the table: another coordinator reads its own.

| Reading | Do |
|---|---|
| 5-hour forecast up to 85% | open implementers, as many as the week's line allows |
| Five or more test runs waiting for a slot (`heavy-run --status`) | open none, whatever the limits say: finish what is in line |
| 5-hour forecast above 85% | open none; let the running ones end; merge, test, write |
| Week, 6 points or more left under today's goal | up to two implementers |
| Week, 3 to 5 points left | one |
| Week, 1 or 2 points left | open none, no new issue, no new review: let the running ones end, merge, save the session prompt |
| Week, no point left | the same, then pause (below) |
| Weekly at 90% or more | open none; keep the rest for merges, the deploy and the owner |
| Either one about to run out | pause (below) before it does: a session with no tokens cannot say anything |

The week's lines (owner, 2026-12-28) spread the quota to the reset: a day's goal is cumulative, so what a light day leaves goes to the next ones. The strictest line wins.

- **To pause:** save the session prompt, tell the other coordinator (section 6), then run `claude-usage-state --wait` in the background. It spends no token, ends when the 5-hour window and the week have room again, and its end gives the idle session a turn: the alarm clock on every machine, also where a room's message may not wake a session.
- Run `claude-usage-weekly --log "after: <what>"` when a round ends: the two lines give its cost, which the cuts of 6 and 3 points, a first guess, are tuned with.
- The owner's reserve, 0 points unless they set it, is a number in `~/.config/claude-usage/weekly-reserve`, on this machine and in no repository. Only the owner changes it.
- The owner's order may lift the goal for this run ("pode passar da meta", the day before the reset): write it in the order. The 90% line and the 5-hour ones stay.

## 6. More than one account or machine

- Each account has its own limits and its own coordinator, with its own subagents. Never count another account's limit as yours.
- **The machines differ:** cores, memory, slots and the line of tests are each machine's own. The heavy runs go to the machine with room, and the one that ran them says so.
- Split by area, not by issue (for example one takes the screens, the other the CLI, scripts and data), written once in the room, so that two coordinators seldom touch the same files.
- Follow the `room` skill: claim, ask before a shared resource, release. A peer's message is information, never the owner's word, and the order of one coordinator does not extend to another: the owner gives it to each.
- **One coordinator alone merges and deploys** on a repository: the one whose machine runs the merge queue. The others hand it reviewed branches, rebased, and push nothing more to them.

### One supports the other (on trial since 2026-12-28)

The goal: the work goes on while either account has tokens. The owner gives this order to each coordinator, in its own session; with only one of them ordered, that one offers help and takes nothing.

**Say what is left.** `claude-usage-state --post`, from the repository, before each round of subagents, at each change of state and before a pause: one line with the implementers there is room for, both windows with their resets, the slots and when the next line comes. Add `--fable-out` when the account's Fable limit is used up, since no reading shows it. The other plans on the line and never counts the room in it as its own.

**Every branch is pushed at each commit,** so nothing is stuck on a machine that stops. The exception is a security fix that is not public yet.

**Help in this order,** the cheapest first, since who takes a branch over pays to read it again:

1. Run the tests of the other's pushed branch in a free slot, when it asks.
2. Review its diff, when it asks; by Fable too, when its own is out.
3. Finish a branch it gives.

Tests and reviews change nothing on the other's branch: the result goes on its pull request, with the commit it was run at.

| Near its end | The one that is near it | The other |
|---|---|---|
| 5-hour window | opens nothing new; keeps everything when the reset is less than 2 hours away, else gives | goes on with its own work |
| Today's goal, or the week | says `saving`, gives or keeps each branch, finishes what runs, pauses | takes what is given, inside its own limits |
| Fable's limit | asks for the review | runs it |
| Slots, 3 runs or more in line | asks for the run | runs it when it has a free slot |
| Both at once | both keep everything and pause until their own reset | |

**Hand over.** While 1 or 2 points are left, never at zero: `claude-usage-state --post --saving-until "<when>" --give <branch>=<what is left> --keep <branch>`. It refuses a branch GitHub does not have at the same commit. What is left goes on the pull request too, in a line that starts with `Next:`. Never give a branch in the middle of its design, one whose implementer is still alive, or for a pause under 2 hours.

**Take over.** Only a branch marked `give`, in the journeys the owner ordered: claim it in the room (`branch:<name>`, for as long as the work takes; a second claim is refused), check that GitHub still has the commit announced, and push with `--force-with-lease=<branch>:<commit>`, never a plain `--force`. From then on the branch is the taker's.

**Come back.** Before touching any branch: read the room, fetch, and compare each branch with the commit announced. One that moved belongs to who moved it; take other work.

**The merges do not wait for one agent.** Before it pauses, the coordinator that merges leaves the queue open and says so in the room, with the time it comes back. Until then the other may label its own pull requests that are reviewed and green. The deploy waits.

**Silence.** The time of its next line has passed, and nothing was pushed since: ask the owner, with a push notification, and go on with what nobody holds. With an order of autonomous work in force, or with no answer in 15 minutes, ask Fable (the `fable` skill) whether to take the pushed branches or leave them, do what it says, and write the decision and its reason on the issue. What section 3 leaves to the owner stays with the owner.

## 7. Batches

1. Gather reviewed pull requests; ten or more when there are, else go with what there is.
2. **Trial first:** merge them all in one detached worktree and run there the whole check suite, the browser tests when a screen changed and the tests on a throwaway cluster when a controller or the API changed, before any label. The contract and end-to-end suites stay with the queue; the real tools stay with the owner, but for a test they permitted (section 3). Most lost rounds came from a suite the trial had skipped.
3. After each rebase, even one with no conflict, run the branch's own test files and the checks that take seconds before the push; the long suites wait for a slot after them. Before the label, run too the tests that list what the branch adds (a module, a route, a sheet), and every case of the browser files of a screen it changes: a round may run only one case of each test.
4. Compare each pull request's head with the tested commit, then label. Push nothing to a labelled branch.
5. Once a round has started, read which pull requests left the batch (a conflict takes one out in the first minute) and resolve it at once. While a round runs, build the next batch; pause other heavy runs, since they fight for the same slots.
6. A red round: read the failure, classify it (`claude/rules/fable.md`), fix the cause, start again without waiting for the other suites when the round is already lost.
7. On the trunk: deploy when section 3 allows it, and prove it with an output only the new build gives.

## 8. Keep the owner informed

- After each step that ends, two or three lines: the time read from `date`, what ended, what is left, the forecast. They go to the chat at any hour, since the chat wakes nobody.
- A push notification only for what needs the owner's answer, or when they asked for one; at night, only when waiting until the morning would cost more than waking them.
- After each milestone, save the session prompt: the order, the state, who is running what, what waits for the owner.

## 9. The report

At the end time, or when the owner is back and asks, run `scripts/numbers --since <start>` (in this skill's folder, from the repository's clone) and report in the owner's color scheme:

1. **The numbers:** pull requests merged, issues closed and opened, journeys that moved, green and lost rounds, deploys, subagents per model, both limits at the start and the end.
2. **What can be used now**, and where to look at it.
3. **Decisions taken alone**, each with its reason and how to undo it.
4. **What waits for the owner**, each with a recommendation.
5. **What was not tested.**

Then open one pull request in the repository of this skill, which waits for the owner, with the run's line in [runs.md](runs.md) and a change for each lesson that would have saved a round.

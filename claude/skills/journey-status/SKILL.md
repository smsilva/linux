---
name: journey-status
description: Use when the owner asks which journeys are open and how far each one is ("quais são as jornadas abertas", "status das jornadas", "progresso das jornadas", "como estão as jornadas", "/journey-status", "journey status"). Lists the repository's open issues labelled `journey` with the progress `journey-status` computes from GitHub's sub-issue counts, and adds one short pt-BR description per journey; a project that opts into Jira with `.claude/journey-status.local.yaml` gets its epics from the Atlassian MCP instead. Read-only.
---

# Journey status

A journey is an open issue labelled `journey` whose sub-issues are its steps (getnereus/nereus `docs/agent/journeys.md`). Its progress is the closed sub-issues over all of them, which `journey-status` reads from the summary GitHub keeps on the parent issue: the agent never counts on its own, it only writes the description.

GitHub is the default and stays so. A project that tracks its work in Jira opts in with a local, unversioned file at its root, `.claude/journey-status.local.yaml` (see "Jira projects"); without that file, nothing below it applies.

## Steps

1. From the repository, run `journey-status --json` (add `--repo <owner/name>` when the session is elsewhere). A failing `gh` is reported as is; nothing is guessed.
2. Write one short pt-BR description per journey from its title (a few words of the goal, never the whole title); read the issue body only when the title is not enough.
3. Answer with one block per journey, most advanced first, laid out for a phone (owner, 2026-11-24: a code block wraps mid-line there, and bold lines with blank paragraphs run together): a bold number, a ten-cell bar (`▰` per tenth done, rounded, `▱` for the rest) and the whole percentage, the line ending in a backslash (a hard line break); on the very next line the description with the count in parentheses; one blank line between journeys (owner, 2026-12-01: an H3 heading leaves a blank line under it in the terminal, and a plain line break runs the two lines together on the phone). No code block.

   ```markdown
   **#1725** ▰▰▰▰▰▰▱▱▱▱ 60%\
   Apresentações: papéis e direitos, depois o perfil de palestras (3/5)
   ```

   A journey with no sub-issues says `sem passos` instead of the bar and the count. Close, after a `---` rule, with one line: how many are open against the soft limit of about three active journeys, and which journey is a step of another.

## Jira projects

When `.claude/journey-status.local.yaml` exists at the repository root, a journey is an epic and its steps are the epic's items, read through the Atlassian MCP (owner, 2026-12-01). The file is the project's opt-in and holds its searches:

```yaml
# journey-status reads Jira here (the Atlassian MCP), not GitHub
source: jira
cloud_id: example.atlassian.net
# the journeys: the epics of the person running it
epics_jql: project = PROJ AND parent = PROJ-100 AND issuetype = Epic AND assignee = currentUser() ORDER BY Rank ASC
# their items; {epics} becomes the epic keys, comma-separated
items_jql: project = PROJ AND parent in ({epics}) AND issuetype not in (Epic, Initiative) ORDER BY Rank ASC
```

It must stay out of git: check with `git check-ignore .claude/journey-status.local.yaml`, and when it is not ignored, add it to `.git/info/exclude` (local) and say so.

1. Run both searches with `searchJiraIssuesUsingJql` (the file's `cloud_id`), `view: "full"`, `fields: ["summary", "status", "issuetype", "parent"]`, `maxResults: 100`, every page by `nextPageToken`. Save each page as it came, as JSON, in the scratch directory; a result the MCP already saved to a file is used as it is.
2. Run `journey-status --jira <epics.json> --jira <items-1.json> ...` (`--json` for the fields): it counts done items over all of them per epic (Cancelled count in neither), and lists an item whose epic is not among the epics under that epic, marked `borrowed`. Never count on your own.
3. Answer as in step 3 above, the first line with the key (`**PROJ-12** ▰▰▰▰▱▱▱▱▱▱ 40%\`) and the description with the count and what is left (`(16/40, faltam 24)`); the person's epics first, most advanced first, then the borrowed ones under a line "Itens seus em outros épicos". An epic with no items says `sem itens`. Close, after a `---` rule, with one line: the total done over all of the person's own epics and its percentage.

## Rules

- Read-only: never claim, comment, label or change the board here (GitHub or Jira).
- The detail per step (which sub-issue is open, who owns it) only when the owner asks for it: `gh issue view <n>` and the parent's sub-issues.

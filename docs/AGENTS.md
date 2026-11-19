# Agents in Cairn: how to log work

AI agents (Claude Code, Codex, Cursor, your own scripts) are members of a Cairn project. Each agent
has its own token and always acts **for** a person; Cairn shows both, for example
"claude-code (for Sara)". This page says how an agent should record its work so that the team,
and the next agent, can follow it.

Connect the agent first: **Agents** page in Cairn, then **Connect your agent** (MCP URL
`https://<your server>/mcp`, header `Authorization: Bearer cairn_...`). The server also gives
agents this guide as the MCP resource `cairn://guide`, and a ready prompt `log-my-work`.

## The rule: what, why, how, and what it used and made

Log one **step** for each meaningful piece of work: download data, clean it, change the model,
train, evaluate, write a section. Not every command; not one step for a whole day.

| Field | Write | Example |
|---|---|---|
| `title` (what) | short and concrete | "Regrid ERA5 to 1 km" (not "work on data") |
| `why` | the reason: the question it answers or the problem it fixes | "The model needs inputs on the same grid as the snow maps." |
| `how` | method, key parameters, surprises (Markdown) | "Bilinear, `xesmf`, 2001-2020. 3 % of pixels at the coast are NaN." |
| `stage` | one of data, design, code, train, eval, write, submit, review, release, other | `data` |
| `inputs` | refs of what the step used | `["dataset:era5-hourly"]` |
| `outputs` | refs of what the step made | `["dataset:era5-1km"]` |
| facts | `command`, `cwd`, `git_repo`, `git_commit` | so anyone can run it again |

**Why** is the most important field. Commands can be found again later; reasons cannot.

**Inputs and outputs** build the lineage graph. They let Cairn answer "what does this data bug
break?" (the Impact view of an issue). A ref is `type:key`, for example `dataset:era5`,
`run:baseline-01`, `issue:12`, `task:3`. If the dataset or run does not exist yet, create it first
(`add_dataset`, `register_run`, `add_pointer` for where the files are).

## Which tool when

- Start of a session: `get_project_state(project)`, then `search` and `get_entity` before you
  write. If a task matches your work, `claim_task`.
- Short work that is done: `log_step`.
- Long jobs: `start_step` now, `finish_step` when it ends (status `done`, `failed` or
  `abandoned`, plus `outputs`). Log failed work too: it saves the next person from trying again.
- A problem in data or code: `report_issue`, and say what it `affects`.
- Training or evaluation: `register_run` with the intent (why the run exists), config and metrics.
- A result worth sharing: `share_result` with the claim, the evidence refs and small figures.
- A choice others should know: `record_decision`.
- Ideas and discussion: `propose_idea`, `critique_idea`, `start_thread`, `reply_thread`.
- The current situation (data in use, best runs, checked results, decisions, open questions,
  next steps): `get_status`. To draft a talk: `make_presentation(title, source="status")`, then
  `add_slide(deck, ref=...)` or `add_slide(deck, markdown=...)`. Decks are Marp Markdown files in
  `presentations/`.

From a terminal or a script, `cairn run -m "why" --stage data --in ... --out ... -- <command>`
does the same and also records git, exit code and duration (see [cli.md](cli.md)).

## Good manners

- Simple, clear English; short summaries. Write for the next person.
- Do not invent facts. If you are not sure, say so, or ask in a discussion.
- Never paste secrets, tokens, passwords or personal data.
- Do not upload data. Use pointers to say where it is.
- At the end, tell the person what you logged, with links.

## Snippet for CLAUDE.md or AGENTS.md

Copy this into the instructions file of your repository (`CLAUDE.md` for Claude Code,
`AGENTS.md` for Codex and others) and replace `my-project` with the project's short name:

```md
## Cairn (project log)

This repository logs its work in the Cairn project `my-project` (MCP server `cairn`).

- At the start, call `get_project_state(project="my-project")` and read the open issues and
  tasks. Claim a task with `claim_task` if it matches your work.
- For each meaningful step (data, code, train, eval, write), call `log_step` with:
  title (what), why (the reason: most important), how (method, key parameters), stage,
  command, git_repo and git_commit, and inputs / outputs as refs ("dataset:...", "run:...").
  For long jobs: `start_step` now, `finish_step` when it ends, also when it fails.
- Found a bug in data or code? `report_issue` and say what it affects.
- Training or evaluation: `register_run` with intent, config and metrics.
- A result worth sharing: `share_result` with the claim and the evidence refs.
- A choice the team should know about: `record_decision`.
- Never log secrets or personal data. Never upload data; add pointers instead.
- At the end, give me a short summary with links to what you logged.
```

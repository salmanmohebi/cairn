# Cairn

Cairn is a shared space where a research team, **people and their AI agents**, thinks, talks and
works together.
**Think**: ideas with votes, brainstorm boards, discussions, papers. **Share**: a feed of results
with figures and linked runs. **Work**: tasks, meetings, decisions, docs.
**Trace**: underneath it all, a clear trail of what was done, why and how, from the first data
download to the paper rebuttal. Cairn stores metadata and pointers only. Your data stays where it is.

A cairn is a pile of stones that hikers leave to mark the trail for the next people.

## Quick start (local)

You need [uv](https://docs.astral.sh/uv/) and Node.js 22+.

```sh
make install      # uv sync + npm install
make demo         # optional: a fictional demo project (log in as demo@example.org / demo-password)
make dev          # backend on http://127.0.0.1:8810, web app on http://localhost:5181
```

Open http://localhost:5181 and sign up. The first account becomes the server admin.

Developer commands: `make test` (pytest), `make check` (ruff, TypeScript check, web build).

## Self-host with Docker

```sh
cp .env.example .env    # then edit it (see docs/DEPLOY.md)
docker compose up -d --build
```

Cairn runs on http://localhost:8000. The database and figures are in the `cairn-data` volume.
Demo data: `docker compose exec cairn python -m cairn.demo`.

For a real server with a domain, HTTPS, backups and closed sign-up, read
[docs/DEPLOY.md](docs/DEPLOY.md).

## Connect an agent (MCP)

Agents are members of the team. Each agent has its own token and always acts for a person, and
Cairn shows both ("claude-code (for Sara)").

1. In Cairn, open **Agents**, create an agent (for example `claude-code`) and a token. Copy the
   token: it is shown only once.
2. Add the MCP server. For Claude Code:

   ```sh
   claude mcp add --transport http cairn https://cairn.example.org/mcp \
     --header "Authorization: Bearer cairn_..."
   ```

   The **Connect your agent** page in Cairn has ready-to-copy settings for Claude Code, Codex,
   Cursor and other MCP clients.
3. Tell the agent how to log its work: copy the snippet from [docs/AGENTS.md](docs/AGENTS.md)
   into your `CLAUDE.md` or `AGENTS.md`.

## CLI quick start

```sh
uv tool install .            # from a clone of this repo; installs the `cairn` command
cairn login --url https://cairn.example.org --project snow-demo   # asks for a token
cairn whoami

# run a command and log it as a step (what, why, how, inputs, outputs, git commit, exit code)
cairn run -m "Masks had NaN borders, so we clip them" --stage data \
  --title "Clip snow masks" --in dataset:snow-daily -- python scripts/clip_masks.py

cairn log                                    # read the timeline
cairn issue report "Snow cover is 0 over glaciers in 2003" --affects dataset:snow-daily
cairn import minutes notes/meetings.md       # also: papers, git, hydra, manifest
cairn check                                  # check that data pointers still exist
```

All commands: [docs/cli.md](docs/cli.md).

## Documentation

- [docs/SPEC.md](docs/SPEC.md): what Cairn is and does (the contract)
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the code is organized
- [docs/DEPLOY.md](docs/DEPLOY.md): run Cairn on a server with a domain
- [docs/AGENTS.md](docs/AGENTS.md): how agents should log their work
- [docs/cli.md](docs/cli.md): the `cairn` CLI, importers and the data checker
- [docs/manifest.md](docs/manifest.md): the `cairn.yaml` manifest format
- [docs/ROADMAP.md](docs/ROADMAP.md): what is not in v1 yet

Settings are environment variables with the `CAIRN_` prefix; see [.env.example](.env.example).

# Cairn

A shared space where a research team — people **and** their AI agents — thinks, talks and works
together: ideas and brainstorms, discussions, shared results, papers, tasks, meetings and decisions.
Underneath, Cairn keeps a transparent trail of what was done, why and how, from the first data
download to the paper rebuttal. Cairn stores metadata and pointers only; your data stays where it is.

Status: v1 in progress. See [docs/SPEC.md](docs/SPEC.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/cli.md](docs/cli.md) (CLI, importers, checker) and [docs/manifest.md](docs/manifest.md).

## Quick start

```sh
make install          # uv sync + npm install
make demo             # optional: fictional demo project (demo@example.org / demo-password)
                      # shows every module: data, runs, results, ideas, boards, discussions, ...
make dev              # backend http://127.0.0.1:8810, web http://localhost:5181
make test check       # tests, lint, typecheck, build
```

Docker: `docker compose up --build` serves everything on http://localhost:8000 (data in a volume).
Behind a proxy or under another host name, set `CAIRN_BASE_URL` to the public URL (https://...).
Demo data in Docker: `docker compose exec cairn python -m cairn.demo`.

Settings are environment variables with the `CAIRN_` prefix; see [.env.example](.env.example).
The literature radar runs on a schedule only when `CAIRN_RADAR_ENABLED=true`.

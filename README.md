# Cairn

A shared space where a research team — people **and** their AI agents — thinks, talks and works
together: ideas and brainstorms, discussions, shared results, papers, tasks, meetings and decisions.
Underneath, Cairn keeps a transparent trail of what was done, why and how, from the first data
download to the paper rebuttal. Cairn stores metadata and pointers only; your data stays where it is.

Status: under construction. See [docs/SPEC.md](docs/SPEC.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

```sh
make install          # uv sync + npm install
make demo             # optional: fictional demo project (demo@example.org / demo-password)
make dev              # backend http://127.0.0.1:8810, web http://localhost:5181
make test check       # tests, lint, typecheck, build
```

Docker: `docker compose up --build` serves everything on http://localhost:8000 (data in a volume).

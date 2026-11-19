# Deploy Cairn on a server

This guide runs Cairn on one Linux server (a VPS, a lab machine, a VM) with your own domain and
HTTPS. Cairn is one Docker image: the Python backend serves the API, the MCP endpoint (`/mcp`)
and the web app. By default it uses SQLite, which is enough for a team.

You need:

- a server with Docker and the Docker Compose plugin (1 CPU and 1 GB RAM are enough to start)
- a domain name, for example `cairn.example.org`, with a DNS `A` (or `AAAA`) record that points
  to the server
- ports 80 and 443 open (for HTTPS)

## 1. Get the code and set the environment

```sh
git clone <your copy of the cairn repository> cairn
cd cairn
cp .env.example .env
```

Edit `.env`. The important settings:

| Variable | Set it to | Why |
|---|---|---|
| `CAIRN_BASE_URL` | `https://cairn.example.org` | Public URL. Used for links in agent (MCP) results and the Connect page. With `https://`, login cookies are marked Secure. |
| `CAIRN_SECRET_KEY` | a long random string (`openssl rand -hex 32`) | Encrypts the GitHub and W&B tokens that people save. **Keep it and back it up**: with a new key, saved tokens cannot be read and people must paste them again. |
| `CAIRN_ALLOW_SIGNUP` | `true` at first, then `false` | See "First admin" and "Close sign-up" below. |
| `CAIRN_RADAR_ENABLED` | `true` or `false` | Literature radar on a schedule (see below). |
| `CAIRN_MAX_ATTACHMENT_MB` | `10` (default) | Largest figure or PDF people can attach. |
| `CAIRN_ATTACHMENTS_ENABLED` | `true` (default) | `false` turns off figure uploads. |
| `CAIRN_CORS` | empty | Only needed if another web site must call the API from a browser. |

Settings for v2 features (all optional):

| Variable | Default | What it does |
|---|---|---|
| `CAIRN_VAULT_GIT` | `true` | Keep each project folder in git (History, Restore, Push now). The image has git. |
| `CAIRN_VAULT_GIT_COMMIT_SECONDS` | `3` | Cairn waits this long after a change and makes one commit for a burst of changes (at most 60 s). |
| `CAIRN_VAULT_WATCH` | `true` | Read edits that people make in the folder outside Cairn (useful when the folder is shared, for example over a git remote or a mounted disk). |
| `CAIRN_GITHUB_SYNC_MINUTES` | `10` | How often connected GitHub repos are synced in the background (`0` = only "Sync now"). Needs `CAIRN_BACKGROUND_JOBS=true` and outgoing access to `api.github.com`. |
| `CAIRN_GITHUB_API_URL` | `https://api.github.com` | Change only for GitHub Enterprise. |
| `CAIRN_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM`, `_TLS` | empty | E-mail for invites and the weekly digest. With an empty host Cairn sends no e-mail: people copy invite links by hand, and the digest is only in the app. |

Do not change `CAIRN_DATABASE_URL`, `CAIRN_ATTACHMENTS_DIR` and `CAIRN_VAULT_DIR` in `.env` for
Docker: `docker-compose.yml` sets them to the `/data` volume. For Postgres instead of SQLite, set
`CAIRN_DATABASE_URL=postgresql+psycopg://user:password@host/cairn` in the `environment:` section
of `docker-compose.yml` (the image does not include a Postgres driver yet; see the roadmap).

Never commit `.env`: it holds your settings and secrets.

## 2. Docker Compose with Caddy (HTTPS)

[Caddy](https://caddyserver.com) gets and renews the HTTPS certificate for you. Create a file
`docker-compose.override.yml` next to `docker-compose.yml`:

```yaml
services:
  cairn:
    # only Caddy talks to Cairn; do not publish port 8000 to the internet
    ports: !reset []
    expose:
      - "8000"
    environment:
      # trust the X-Forwarded-* headers from Caddy (it is the only client of this container)
      FORWARDED_ALLOW_IPS: "*"

  caddy:
    image: caddy:2
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
      - caddy-config:/config
    depends_on:
      - cairn

volumes:
  caddy-data:
  caddy-config:
```

And a `Caddyfile`:

```caddyfile
cairn.example.org {
	encode gzip
	# imports and figures are limited inside Cairn too; this is an outer limit
	request_body {
		max_size 20MB
	}
	reverse_proxy cairn:8000 {
		# the live activity feed uses server-sent events: do not buffer
		flush_interval -1
	}
}
```

Start everything:

```sh
docker compose up -d --build
docker compose logs -f cairn     # wait for "Application startup complete"
```

Open https://cairn.example.org. The health check is at `/api/health`.

`!reset` needs Docker Compose 2.24 or newer. With an older version, remove the `ports:` lines
from `docker-compose.yml` instead.

**Other proxies.** Any reverse proxy works (nginx, Traefik, a university proxy). Forward all
paths to port 8000, keep the `Host` header, send `X-Forwarded-Proto`, turn off response
buffering for `/api/projects/*/activity/stream` (server-sent events), and allow request bodies of
at least 16 MB. For nginx: `proxy_buffering off;` and `client_max_body_size 16m;`.

## 3. First admin

The **first account** that signs up becomes the server admin. Sign up right after the first start,
before you share the address.

## 4. Close sign-up

When you do not want strangers to create accounts, set in `.env`:

```sh
CAIRN_ALLOW_SIGNUP=false
```

and apply it with `docker compose up -d` (this restarts Cairn with the new setting).

With sign-up closed, create accounts on the server:

```sh
docker compose exec cairn python -m cairn.manage add-user ada@example.org --name "Ada Lovelace"
# asks for the password; then a project owner adds ada@example.org in Settings > Members
docker compose exec cairn python -m cairn.manage set-password ada@example.org   # reset a password
docker compose exec cairn python -m cairn.manage set-email old@example.org new@example.org
```

`set-email` also gives a placeholder account back to its person: after a rebuild into a new
database, people who were not on the server get accounts with the email
`<id>@restored.cairn.local` (see docs/VAULT.md).

## 5. Literature radar

The radar runs saved paper searches (arXiv, OpenAlex) on a schedule and puts new papers into each
project's suggestion queue. It is off by default because it calls outside services. To turn it on:

```sh
CAIRN_BACKGROUND_JOBS=true
CAIRN_RADAR_ENABLED=true
CAIRN_RADAR_TICK_SECONDS=3600   # how often Cairn looks for queries that are due
```

Then `docker compose up -d`. Each radar query has its own interval in days (set in the
Radar page under Literature). The server needs outgoing internet access to `export.arxiv.org`
and `api.openalex.org`. **Run now** on the Radar page works even when the schedule is off.

## 6. Project folders, git and backups

Each project is a folder of Markdown files in `/data/vault/<project-slug>/`, and each folder is a
git repository. Cairn commits every change with the person (or agent) as the author. People can
read the history in the app (**History** on any file). An owner can also add a **git remote**
(for example a private GitHub repo) in **Settings → Project folder** and press **Push now**;
pushes use the owner's GitHub token. Auto-push is off.

To read or edit the files of a server by hand, use a remote: clone it on your laptop, edit,
push, and on the server pull into the folder (Cairn reads the change). Do not put
`/data/vault` in a sync tool (Dropbox, iCloud, OneDrive): Cairn refuses to start there.

### Backups

Everything is in the `cairn-data` volume:

- the **project folders** in `/data/vault` (one folder per project, each a git repository). They
  are the source of truth: every item is a Markdown file there, and free notes exist only there.
- the SQLite database `/data/cairn.db` (users, sessions, tokens, invites and share links, and an
  index of the folders),
- the figures in `/data/attachments`.

Back up **all three**, and keep your `.env` (with `CAIRN_SECRET_KEY`) in a safe place too. The
folders hold the project content; the database holds what is not in the folders: accounts and
passwords, API tokens of agents, invites and share links, notifications, and the encrypted
GitHub and W&B tokens. With only the folders you can rebuild the content, but people need new
accounts (see "Restore from the folders only" below).

The database runs in WAL mode, so **do not just copy the file** while Cairn runs. Use SQLite's
online backup instead:

```sh
mkdir -p backups
docker compose exec -T cairn python -c "
import sqlite3
src = sqlite3.connect('/data/cairn.db')
dst = sqlite3.connect('/data/backup.db')
src.backup(dst)
dst.close()
"
docker compose cp cairn:/data/backup.db "backups/cairn-$(date +%F).db"
docker compose exec -T cairn tar -czf - -C /data attachments > "backups/attachments-$(date +%F).tar.gz"
docker compose exec -T cairn tar -czf - -C /data vault > "backups/vault-$(date +%F).tar.gz"
```

Run this every night with cron and copy `backups/` to another machine (for example with `rsync`
or `restic`). Test a restore now and then.

**Restore:**

```sh
docker compose stop cairn
docker compose cp backups/cairn-2026-11-18.db cairn:/data/cairn.db
docker compose run --rm -T cairn sh -c "rm -f /data/cairn.db-wal /data/cairn.db-shm"
docker compose start cairn
```

Restore the figures the same way (unpack the tar file into `/data/attachments`). Keep the
project folders as they are when you restore only the database: they are newer than the backup.

On start, Cairn compares every project folder with the database. Files that changed while the
server was stopped (or after the backup was made) are read again, items made after the backup come
back with their numbers, and events in `.cairn/events.jsonl` that are newer than the backup are
added back to the database. If many files are missing at once, Cairn does not delete their items;
Settings → Vault shows a problem instead. To make the database match a folder completely, run
`cairn vault rebuild --project <slug>` (with the server stopped).

**Restore from the folders only** (the database is lost): start Cairn with an empty database
and the folders in `/data/vault`, then run, with the server stopped:

```sh
docker compose run --rm cairn cairn vault rebuild
```

It reads every folder, also the ones whose project is not in the database. People are not in the
files, so Cairn makes a placeholder account for each person the folders name. An admin gives each
one back to its person with `python -m cairn.manage set-email` and `set-password` (see
docs/VAULT.md). Share links, invites and agent tokens must be made again.

The event log is hash-chained. To check a restored project, open
`https://cairn.example.org/api/projects/<slug>/events/verify` while logged in: it checks the
whole chain of that project.

## 7. Upgrade

```sh
# 1. back up first (section 6)
git pull
docker compose up -d --build
docker compose logs -f cairn
```

Database migrations run on start (`CAIRN_DB_INIT=migrate` in the image). If something goes
wrong, check out the previous version, restore the backup and start again.

The project folders are on the `/data` volume (`CAIRN_VAULT_DIR=/data/vault` in the image), so
`--build` keeps them. If you run an image older than this guide, the folders were in
`/app/data/vault` inside the container: copy them out before the upgrade with
`docker compose cp cairn:/app/data/vault ./vault-old`, then copy them to `/data/vault` after it.

## 8. Checklist

- [ ] DNS points to the server; https://cairn.example.org opens with a valid certificate
- [ ] `CAIRN_BASE_URL` is the https URL
- [ ] you signed up first and are the admin
- [ ] `CAIRN_ALLOW_SIGNUP=false` (unless you want open sign-up)
- [ ] nightly backup of the database, the attachments and the project folders (`/data/vault`),
      copied off the server
- [ ] `CAIRN_SECRET_KEY` is set to a random value and saved outside the server
- [ ] the radar is on or off on purpose
- [ ] e-mail (`CAIRN_SMTP_*`) is set, or you know that invite links are copied by hand
- [ ] optional: a private git remote per project folder, pushed with **Push now**
- [ ] agents connect with `https://cairn.example.org/mcp` (see the Connect page)

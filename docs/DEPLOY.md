# Deploy Cairn on a server

This guide runs Cairn on one Linux server (a VPS, a lab machine, a VM) for a **small, closed
group**: people join with invite links, HTTPS comes from Caddy, and a backup is made every day.

Cairn is one Docker image. The Python backend serves the API, the MCP endpoint (`/mcp`) and the
web app. The data is SQLite plus the project folders (Markdown files in git), all on one Docker
volume.

You need:

- a server with Docker and the Docker Compose plugin (2.24 or newer). 1 CPU and 1 GB RAM are
  enough to start.
- a domain name, for example `cairn.example.org`, with a DNS `A` (or `AAAA`) record that points
  to the server
- ports 80 and 443 open (for HTTPS)
- a password manager (for `CAIRN_SECRET_KEY`) and a second machine or storage for backups

The files:

| File | What it is |
|---|---|
| `Dockerfile` | The image. Runs as user `cairn` (uid 10001), production mode, migrations on start, one worker, a health check. |
| `docker-compose.yml` | Cairn on `127.0.0.1:8000` (not reachable from outside) and a `backup` service (one backup per day into `./backups`). |
| `deploy/docker-compose.caddy.yml` + `deploy/Caddyfile` | Caddy in front: HTTPS, compression, caching of web assets, access logs that hide share and invite tokens. |
| `.env.example` | The settings you must fill in. Copy it to `.env`. |
| `deploy/smoke-test.sh` | A check of the image: user, health, demo, backup and restore (`make docker-smoke`). |

## 1. Set up, in this order

The order matters: the admin account exists before the server is reachable from the internet.

### 1.1 Get the code and set the secrets

```sh
git clone <your copy of the cairn repository> cairn
cd cairn
cp .env.example .env
openssl rand -base64 48        # copy the output into CAIRN_SECRET_KEY in .env
```

Edit `.env`:

| Variable | Set it to | Why |
|---|---|---|
| `CAIRN_SECRET_KEY` | the random string from `openssl rand -base64 48` | Encrypts the GitHub and W&B tokens that people save. **Store it in your password manager, not next to the backups.** With a new key, saved tokens cannot be read and people must paste them again. |
| `CAIRN_BASE_URL` | `https://cairn.example.org` | Public URL: links in agent (MCP) results, invites, secure cookies. |
| `CAIRN_DOMAIN` | `cairn.example.org` | The domain Caddy gets a certificate for. |
| `CAIRN_ADMIN_EMAIL` | your e-mail (optional) | While there are no users, only this e-mail may register, and it becomes admin. You can also create the admin with the command in 1.3 (recommended). |
| `CAIRN_SMTP_*` | your mail server (optional) | E-mail for invites and password reset. Empty host = no e-mail: people copy invite links by hand. |

`.env` is read by Docker as-is: one `KEY=value` per line, no quotes, comments on their own lines.
Never commit `.env`.

The image runs in **production mode** (`CAIRN_ENV=production`). Cairn then refuses to start, with
one line per problem, when:

- `CAIRN_SECRET_KEY` is a known default (`change-me`, ...) or shorter than 32 characters,
- `CAIRN_BASE_URL` is empty or does not start with `https://`,
- `CAIRN_DB_INIT` is not `migrate`,
- `CAIRN_CORS` contains `*`.

Read the message with `docker compose logs cairn`, fix `.env`, and start again.

### 1.2 Make the backup folder

The backup service writes as uid 10001:

```sh
sudo install -d -o 10001 -g 10001 -m 700 backups
```

### 1.3 Build the image and create the admin

```sh
docker compose build
docker compose run --rm cairn python -m cairn.manage add-user you@example.org --name "Your Name" --admin
```

The command asks for the password. It also creates the database (migrations run first).

### 1.4 Start Cairn (still without Caddy)

```sh
docker compose up -d
docker compose ps                                  # cairn: "healthy"
curl -fsS http://127.0.0.1:8000/api/health         # {"status":"ok", ...}
```

`docker compose up -d` starts Cairn and the backup service. The first backup is made right away
(`ls backups/`).

### 1.5 Test one restore

Do this now, before you invite people. It takes two minutes and proves that the backups work.
See section 5.3 ("Test a restore without touching the server").

### 1.6 Start Caddy (HTTPS)

Uncomment this line in `.env`, so every `docker compose` command includes Caddy:

```sh
COMPOSE_FILE=docker-compose.yml:deploy/docker-compose.caddy.yml
```

Then:

```sh
docker compose up -d
docker compose logs -f caddy      # wait for "certificate obtained successfully"
```

Open https://cairn.example.org and log in as the admin.

### 1.7 Invite people

Sign-up is closed in production: nobody can create an account without an invite. In a project,
open **Settings › Members and sharing** and create an invite. Send the link to the person; they create their
account with it. Without SMTP, copy the link by hand.

### 1.8 E-mail with Brevo (optional)

Cairn sends invites, password resets and Inbox e-mails over SMTP. Any SMTP service works; these
are the steps for [Brevo](https://www.brevo.com) (the free plan sends 300 e-mails a day).

1. **Create a Brevo account.** A new account may need to be checked by Brevo before it can send.
2. **Authenticate your domain** (for example `cairnlab.dev`): in Brevo, *Senders, Domains &
   Dedicated IPs › Domains › Add a domain*. Brevo shows some DNS records (a `brevo-code` TXT,
   DKIM, DMARC). Add each one in Cloudflare (*DNS › Records*) with the proxy status **DNS only**
   (grey cloud), then click *Authenticate* in Brevo. A domain has only one SPF record: if it has
   one already, add Brevo's `include:` to it.
3. **Add the sender**: *Senders › Add a sender*, name `Cairn`, address `noreply@cairnlab.dev`.
4. **Create an SMTP key**: *SMTP & API › SMTP › Generate a new SMTP key*. Copy it into your
   password manager (Brevo shows it once). The same page shows your SMTP login
   (`xxxxxxx@smtp-brevo.com`). The key is not your Brevo account password.
5. **Put the six values into `.env` on the server** (never in git; no quotes):

   ```sh
   CAIRN_SMTP_HOST=smtp-relay.brevo.com
   CAIRN_SMTP_PORT=587
   CAIRN_SMTP_TLS=true
   CAIRN_SMTP_USER=xxxxxxx@smtp-brevo.com
   CAIRN_SMTP_PASSWORD=<the SMTP key>
   CAIRN_SMTP_FROM=Cairn <noreply@cairnlab.dev>
   ```

   Port 587 uses STARTTLS; port 465 also works (TLS from the start). Links in e-mails use
   `CAIRN_BASE_URL`; when `CAIRN_ADMIN_EMAIL` is set, replies go to it (`Reply-To`).
6. **Restart and test:**

   ```sh
   docker compose up -d
   docker compose exec cairn python -m cairn.manage test-mail you@example.org
   ```

   The command prints the settings it uses (never the password) and either `Sent: ...` or the
   exact SMTP error. Common errors: `Login failed (535 ...)`: wrong login or SMTP key.
   `The server refused the sender`: the sender or the domain is not verified in Brevo.
   `No answer from ...`: the server cannot reach port 587 (a firewall); try port 465.

If sending fails later, the app still works: an invite shows its link to copy, and the server
log has one line with the reason (`docker compose logs cairn | grep "mail:"`).

## 2. How it runs

**One worker, SQLite.** The image runs exactly one uvicorn worker. The write gate (it keeps
SQLite writes in order) and the project-folder committer live inside that one process. Never
add `--workers` or run two Cairn containers on the same volume. SQLite with WAL handles a team
well (measured: about 80 writes per second, 50 open live feeds). Move to Postgres only when you
need more than one process or server, the database grows past a few GB, or the logs show long
waits for the write gate. Postgres is on the roadmap; the image has no Postgres driver yet.

**Network.** Port 8000 is published on `127.0.0.1` only. Caddy reaches Cairn over the compose
network `cairn_net` (`172.30.0.0/24`). uvicorn trusts the `X-Forwarded-*` headers (client IP and
https) only from that network (`FORWARDED_ALLOW_IPS=172.30.0.0/24` in the image). Caddy has no
`trusted_proxies`: it is the edge, so it ignores forwarded headers that clients send and passes
on the real client IP. Rate limits use that IP.

**Logs.** Docker keeps at most 5 × 10 MB of logs per container (`driver: local`). Caddy writes
access logs to stdout; the path segment after `/s/`, `/invite/`, `/api/share/`, `/api/invites/`
and similar secret links, and `?token=` / `?invite=` values, are replaced with `REDACTED`.
`Cookie` and `Authorization` headers are never logged.

**Health.** `/api/health` checks that the database answers and that the attachments and project
folders are writable (503 when not). Docker runs it every 30 s (`docker compose ps` shows
`healthy`). The backup service and Caddy wait for it.

**Concurrency.** uvicorn accepts at most 200 open connections (`--limit-concurrency 200`); each
open page with a live feed holds one. On stop, open requests get 10 seconds to finish.

## 3. Settings

All settings are environment variables with the `CAIRN_` prefix, set in `.env`. The paths
(`CAIRN_DATABASE_URL`, `CAIRN_ATTACHMENTS_DIR`, `CAIRN_VAULT_DIR`) and `CAIRN_DB_INIT=migrate` are
fixed by `docker-compose.yml`, so a value in `.env` cannot move the data off the volume.

| Variable | Default | What it does |
|---|---|---|
| `CAIRN_SIGNUP_MODE` | `closed` in production | `closed`: accounts only with an invite link (or the admin bootstrap). `open`: anyone can sign up. The old `CAIRN_ALLOW_SIGNUP=true/false` still works. |
| `CAIRN_ADMIN_EMAIL` | empty | The first admin (see 1.1). |
| `CAIRN_MAX_PROJECT_STORAGE_MB`, `CAIRN_MAX_USER_STORAGE_MB` | `500`, `2000` | Storage limits for attachments and project folders (0 = no limit). |
| `CAIRN_MAX_ATTACHMENT_MB` | `10` | Largest figure or PDF people can attach. |
| `CAIRN_MAX_BODY_MB` | `2` | Largest normal request body. Imports and attachments have their own limits. |
| `CAIRN_BACKUP_KEEP`, `CAIRN_BACKUP_EVERY_HOURS` | `14`, `24` | The backup service: how many backups to keep, and how often. |
| `CAIRN_GITHUB_SYNC_MINUTES` | `10` | Background sync of connected GitHub repos (`0` = only "Sync now"). Needs outgoing access to `api.github.com`. |
| `CAIRN_GITHUB_API_URL` | `https://api.github.com` | Change only for GitHub Enterprise. |
| `CAIRN_VAULT_GIT` | `true` | Keep each project folder in git (History, Restore, Push now). |
| `CAIRN_VAULT_GIT_COMMIT_SECONDS` | `3` | Wait this long after a change, then one commit for the burst (at most 60 s). |
| `CAIRN_VAULT_WATCH` | `true` | Read edits made in the folders outside Cairn. |
| `CAIRN_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM`, `_TLS` | empty | E-mail (see 1.8). |
| `CAIRN_CORS` | empty | Extra browser origins that may call the API. Never `*`. |
| `CAIRN_SECRET_KEY_PREVIOUS` | empty | The old key while you change `CAIRN_SECRET_KEY` (section 6). |
| `CAIRN_PRIVACY_MD`, `CAIRN_TERMS_MD` | empty | Text of the privacy and terms pages (Markdown). |
| `CAIRN_PORT` | `8000` | The local port on `127.0.0.1` (compose only). |

## 4. Accounts (admin commands)

Run them on the server:

```sh
docker compose exec cairn python -m cairn.manage list-users
docker compose exec cairn python -m cairn.manage add-user ada@example.org --name "Ada Lovelace"
docker compose exec cairn python -m cairn.manage set-password ada@example.org   # also ends sessions, revokes tokens
docker compose exec cairn python -m cairn.manage disable-user ada@example.org   # blocks login, tokens and MCP
docker compose exec cairn python -m cairn.manage enable-user ada@example.org
docker compose exec cairn python -m cairn.manage revoke-sessions ada@example.org
docker compose exec cairn python -m cairn.manage set-email old@example.org new@example.org
```

`set-email` also gives a placeholder account back to its person: after a rebuild from the
folders, people get accounts with the email `<id>@restored.cairn.local` (see docs/VAULT.md).

## 5. Backups and restore

### 5.1 What is backed up

Everything is in the `cairn-data` volume:

- the **project folders** in `/data/vault` (one folder per project, each a git repository with
  its history). They are the source of truth: every item is a Markdown file there.
- the **database** `/data/cairn.db`: users and passwords, sessions, agent tokens, invites, share
  links, notifications, the encrypted GitHub/W&B tokens, and an index of the folders.
- the **attachments** in `/data/attachments`.

The `backup` service makes one backup every 24 hours into `./backups` on the host and keeps the
last 14. Each backup is a folder `cairn-backup-<UTC time>/` with:

- `cairn.db`: a copy made with SQLite `VACUUM INTO` (safe while Cairn runs) and checked with
  `PRAGMA integrity_check`,
- `attachments.tar.gz` and `vault.tar.gz` (with `.git`),
- `manifest.json` with a SHA-256 for each file.

A backup is written to a hidden `.partial` folder first and renamed when it is complete. The
service needs no network and gets no secrets.

```sh
ls backups/
docker compose logs backup                                                 # "backup done: ..."
docker compose run --rm --no-deps backup python -m cairn.backup run /backups   # one more, now
docker compose run --rm --no-deps backup python -m cairn.backup list /backups
```

(`python -m cairn.manage backup /backups` does the same as `cairn.backup run`.)

**The backups are not safe until they are on another machine.** They contain password hashes
and the encrypted tokens, so keep them private. `CAIRN_SECRET_KEY` is **not** in the backups:
keep it in your password manager. Never store the key next to the backups.

Copy them off the server every day, after the backup. With [restic](https://restic.net)
(encrypted, keeps history):

```sh
# once
restic -r sftp:backup@backup-host:/srv/restic/cairn init
# every day (cron), e.g. at 03:30
restic -r sftp:backup@backup-host:/srv/restic/cairn backup /srv/cairn/backups
restic -r sftp:backup@backup-host:/srv/restic/cairn forget --keep-daily 14 --keep-weekly 8 --prune
```

Or with rsync to a machine you trust:

```sh
rsync -a --delete /srv/cairn/backups/ backup@backup-host:/srv/backups/cairn/
```

With Postgres instead of SQLite, `cairn.backup` refuses the database: use `pg_dump` for it and
back up the volume's `attachments` and `vault` folders with `tar`.

### 5.2 Restore

Stop Cairn and the backup service, restore, start again:

```sh
docker compose stop cairn backup
docker compose run --rm --no-deps backup python -m cairn.backup restore /backups/cairn-backup-20261118T020000Z --force
docker compose up -d
```

Without a backup name, the newest backup in `/backups` is used. `--force` is needed when the
volume already has data: the current database, attachments and folders are **moved aside** (to
`/data/<name>.before-restore-<time>`), not deleted. When the restored server works, delete them:

```sh
docker compose run --rm --no-deps backup sh -c 'rm -rf /data/*.before-restore-*'
```

The restore checks the SHA-256 of every file and the database integrity, and refuses unsafe
archive entries. Git lock files left from the moment of the backup are removed.

On start, Cairn compares every project folder with the database. If many files are missing at
once, Cairn does not delete their items; Settings › Advanced › Project folder shows a problem instead. To make the
database match a folder completely, run `cairn vault rebuild --project <slug>` with the server
stopped.

### 5.3 Test a restore without touching the server

This restores the newest backup into a **new, separate volume** and starts a second Cairn on
`127.0.0.1:8001`. The live server keeps running.

```sh
docker volume create cairn-restore-test
docker run --rm --network none -v cairn-restore-test:/data -v "$PWD/backups:/backups:ro" \
  cairn:latest python -m cairn.backup restore /backups
docker run -d --name cairn-restore-test -p 127.0.0.1:8001:8000 -v cairn-restore-test:/data \
  --env-file .env -e CAIRN_BACKGROUND_JOBS=false -e CAIRN_SMTP_HOST= cairn:latest
sleep 20 && docker inspect -f '{{.State.Health.Status}}' cairn-restore-test   # healthy
curl -fsS http://127.0.0.1:8001/api/health
```

(`CAIRN_BACKGROUND_JOBS=false` and an empty SMTP host stop the copy from sending e-mails or
syncing.) To look at it in a browser, open an ssh tunnel (`ssh -L 8001:127.0.0.1:8001 server`)
and open http://localhost:8001. Then remove the test copy:

```sh
docker rm -f cairn-restore-test
docker volume rm cairn-restore-test
```

`make docker-smoke` (or `deploy/smoke-test.sh`) does the same automatically with the fictional
demo project, on any machine with Docker.

### 5.4 Restore from the folders only

If the database is lost but the project folders exist: start Cairn with an empty database and
the folders in `/data/vault`, then, with the server stopped:

```sh
docker compose run --rm cairn cairn vault rebuild
```

It reads every folder. People are not in the files, so Cairn makes a placeholder account for each
person the folders name. An admin gives each one back to its person with `manage set-email` and
`set-password` (section 4). Share links, invites and agent tokens must be made again.

The event log of each project is hash-chained in the database. To check a restored project, open
`https://cairn.example.org/api/projects/<slug>/events/verify` while logged in as an editor.

## 6. Upgrade

```sh
docker compose run --rm --no-deps backup python -m cairn.backup run /backups   # 1. back up
git pull                                                                         # 2. new code
docker compose up -d --build                                                     # 3. rebuild, restart
docker compose logs -f cairn
```

Migrations run on start. If something goes wrong: check out the previous version, restore the
backup (5.2) and start again.

**Small servers (2 GB RAM or less): build on your own machine.** Building the image needs more
memory than running it. Keep the deploy folder on the server (`/srv/cairn` with `.env`), and run
from your clone on a machine with Docker:

```sh
CAIRN_HOST=ubuntu@<server-ip> deploy/push-update.sh
```

It refuses to run with uncommitted changes, builds `linux/amd64`, makes a backup on the server,
copies the compose and deploy files (never `.env`), sends the image over ssh, restarts, waits for
"healthy" and removes old images (it keeps the current and the previous one). Start the first
deploy with `docker compose up -d --no-build`, so the server never tries to build.

**Backups to your own machine.** `CAIRN_HOST=ubuntu@<server-ip> deploy/pull-backups.sh` copies
`backups/` to `~/Backups/cairn` (or `CAIRN_BACKUP_DEST`). It never deletes local copies. Run it
daily from cron, or on macOS from a launch agent with `StartCalendarInterval` (it runs after the
Mac wakes up if it slept at that time).

**Project folders from before 2026-11-19** (the file format of [VAULT.md](VAULT.md) is frozen
since then): Cairn still reads them, but move them to the new format once, after the backup:

```sh
docker compose stop cairn
docker compose run --rm --no-deps cairn cairn vault migrate-format   # all projects, one commit each
docker compose up -d
```

It also adds `.gitattributes` and `.obsidian/` settings to folders that have none. Running it
again changes nothing.

**Volumes from before this version.** The image now runs as uid 10001, not root. An old volume
belongs to root, so Cairn cannot write to it (the health check fails). Fix it once:

```sh
docker compose run --rm --no-deps -u 0 cairn chown -R 10001:10001 /data
```

If you run an image older than v2, the project folders were in `/app/data/vault` inside the
container: copy them out before the upgrade with `docker compose cp cairn:/app/data/vault
./vault-old`, then copy them to `/data/vault` after it and run the `chown` above.

### Releases and versions

Cairn uses semantic versioning (`MAJOR.MINOR.PATCH`, see [CHANGELOG.md](../CHANGELOG.md)): a PATCH
release has bug fixes only and no migration; a MINOR release adds features or an (add-only)
migration. Every deploy to a shared server is a release:

1. Bump the version in three places: `pyproject.toml` (`version`), `src/cairn/__init__.py`
   (`__version__`) and `web/package.json` (`version`); then the two lock files follow
   (`uv lock` and `npm --prefix web install --package-lock-only`, or edit the `cairn` entries).
2. Move the "Unreleased" notes in `CHANGELOG.md` under a new `## [X.Y.Z] - YYYY-MM-DD` heading
   and update the compare links at the end.
3. `make test`, `make check` (and `make e2e` for a MINOR release); commit "Release X.Y.Z".
4. `git tag -a vX.Y.Z -m "Cairn X.Y.Z"`, then `git push origin main vX.Y.Z`.
5. Deploy that commit (`deploy/push-update.sh`). `/api/health` then reports `"version": "X.Y.Z"`.

To go back to a release: `git checkout vX.Y.Z` and deploy it (restore the backup first if a later
release ran a migration).

**Change the secret key.** Put the old key in `CAIRN_SECRET_KEY_PREVIOUS`, a new one in
`CAIRN_SECRET_KEY`, restart, then run `docker compose exec cairn python -m cairn.manage
rotate-secrets` (it encrypts the saved tokens with the new key). Then remove
`CAIRN_SECRET_KEY_PREVIOUS`.

## 7. Project folders and git

Each project is a folder of Markdown files in `/data/vault/<project-slug>/`, and each folder is a
git repository. Cairn commits every change with the person (or agent) as the author. An owner can
add a **git remote** (a private GitHub repo) in **Settings › Advanced › Project folder** and press **Push
now**. Auto-push is off.

To edit the files by hand, use a remote: clone it on your laptop (or open the clone in
Obsidian), edit, commit and push. The server gets the pushed changes by itself every 5 minutes
(`CAIRN_VAULT_PULL_MINUTES`, 0 = off; it needs `CAIRN_BACKGROUND_JOBS=true`). Owners and editors
can also press **Pull now** in Settings › Advanced › Project folder. Cairn merges per key and never writes
conflict markers; when the same text changed on both sides, Vault health names the file. For a
private GitHub remote, the background pull uses the GitHub token of a project owner (Account settings ›
Connections). Push the server's own commits with **Push now**, so your clone gets them too. **Never put `/data/vault` (or any copy that Cairn writes) in iCloud Drive, Dropbox,
OneDrive or Google Drive**: sync tools and git in one folder break files, and Cairn refuses to
start there.

The folders must belong to the `cairn` user (uid 10001). Cairn's own git commands ignore the
system git config, so `safe.directory` does not help them (it only helps when an admin runs git
by hand in the container).

The literature radar was removed in 2026-11; `CAIRN_RADAR_ENABLED` and
`CAIRN_RADAR_TICK_SECONDS` have no effect any more and can be deleted from `.env`.

## 8. Other proxies

Any reverse proxy works (nginx, Traefik, a university proxy) instead of Caddy:

- forward all paths to port 8000 and keep the `Host` header; send `X-Forwarded-For` and
  `X-Forwarded-Proto`;
- set `FORWARDED_ALLOW_IPS` (in the `environment:` of the `cairn` service) to the proxy's
  address. Never `*` while port 8000 can be reached by anyone other than the proxy;
- turn off response buffering (the live feed uses server-sent events) and allow request bodies
  of at least 16 MB. For nginx: `proxy_buffering off;` and `client_max_body_size 16m;`;
- do not log the secret part of `/s/<token>`, `/invite/<token>` and `/api/share/<token>`.

## 9. Try it on your laptop

Production mode needs https. For a quick local try, put this in `.env` instead:

```sh
CAIRN_ENV=dev
CAIRN_SECRET_KEY=any-local-value-of-at-least-32-characters
CAIRN_BASE_URL=
```

Then `docker compose up -d --build`, open http://localhost:8000 and sign up (in dev mode sign-up
is open). Fictional demo data: `docker compose exec cairn python -m cairn.demo`.

## 10. Checklist

- [ ] `CAIRN_SECRET_KEY` is random (48 bytes) and saved in a password manager, not with the backups
- [ ] `CAIRN_BASE_URL` is the https URL, `CAIRN_DOMAIN` is set, DNS points to the server
- [ ] the admin was created with `manage add-user --admin` before Caddy started
- [ ] `docker compose ps` shows `cairn` as healthy; https://cairn.example.org has a valid certificate
- [ ] `./backups` gets a new backup every day, and it is copied off the server (restic or rsync)
- [ ] one restore was tested (5.3) before people were invited
- [ ] sign-up is closed (`CAIRN_SIGNUP_MODE` not set, or `closed`); people join with invite links
- [ ] e-mail (`CAIRN_SMTP_*`) is set and `manage test-mail` sends (1.8), or you know that invite links are copied by hand
- [ ] agents connect with `https://cairn.example.org/mcp` (see the Connect page)

#!/usr/bin/env bash
# End-to-end check of the Docker image (PLAN A1/A2 "Done when"):
#   1. the image builds and runs as uid 10001
#   2. production mode refuses a weak secret key (needs the startup checks in app.py)
#   3. with a strong key it starts with migrations (alembic_version) and becomes "healthy"
#   4. it serves the fictional demo project
#   5. a backup made while it runs, restored into a FRESH volume, gives a working server with the
#      same data and the git history of the project folders
#
#   deploy/smoke-test.sh                 # or: make docker-smoke
#
# Settings (environment): SMOKE_PORT (default 18000, bound to 127.0.0.1), SMOKE_IMAGE (use this
# image, do not build), SMOKE_KEEP_IMAGE=1 (keep the built image), SMOKE_SKIP_PROD_CHECK=1 (only
# warn when step 2 fails).
#
# It creates containers and volumes named cairn-smoke-<id>-* and removes exactly those at the
# end. It never prunes anything.
set -euo pipefail

cd "$(dirname "$0")/.."

ID="${SMOKE_ID:-$$}"
PORT="${SMOKE_PORT:-18000}"
P="cairn-smoke-${ID}"
IMAGE="${SMOKE_IMAGE:-cairn:smoke-${ID}}"
BUILT=0
SECRET="$(head -c 48 /dev/urandom | base64 | tr -d '\n/+=' | head -c 56)"
BASE="https://cairn.invalid"
SLUG="alpine-snow-demo"
CONTAINERS=("$P-bad" "$P-app" "$P-app2")
VOLUMES=("$P-bad" "$P-data" "$P-backups" "$P-restored")

say() { printf '\n== %s\n' "$*"; }
ok() { printf '   ok: %s\n' "$*"; }
fail() { printf '   FAIL: %s\n' "$*" >&2; exit 1; }

cleanup() {
  for c in "${CONTAINERS[@]}"; do docker rm -f "$c" >/dev/null 2>&1 || true; done
  for v in "${VOLUMES[@]}"; do docker volume rm "$v" >/dev/null 2>&1 || true; done
  if [ "$BUILT" = 1 ] && [ "${SMOKE_KEEP_IMAGE:-0}" != 1 ]; then
    docker image rm "$IMAGE" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

wait_healthy() {  # container, seconds
  local s
  for _ in $(seq "$2"); do
    s="$(docker inspect -f '{{.State.Health.Status}}' "$1" 2>/dev/null || echo gone)"
    [ "$s" = healthy ] && return 0
    [ "$s" = gone ] && break
    if [ "$(docker inspect -f '{{.State.Running}}' "$1")" != true ]; then break; fi
    sleep 1
  done
  docker logs --tail 40 "$1" >&2 || true
  fail "$1 did not become healthy (status: ${s:-?})"
}

counts() {  # container -> "table=n ..." for a few tables
  docker exec "$1" python -c "
import sqlite3
c = sqlite3.connect('file:/data/cairn.db?mode=ro', uri=True)
print(' '.join(f'{t}={c.execute(f\"select count(*) from {t}\").fetchone()[0]}'
               for t in ('users', 'projects', 'steps', 'findings', 'issues', 'ideas', 'docs')))
"
}

if [ -z "${SMOKE_IMAGE:-}" ]; then
  say "build $IMAGE"
  docker build -q -t "$IMAGE" . >/dev/null
  BUILT=1
  ok "built"
fi

say "1. image user"
uid="$(docker run --rm --network none "$IMAGE" id -u)"
[ "$uid" = 10001 ] || fail "runs as uid $uid, not 10001"
ok "uid 10001"

say "2. production refuses a weak secret key"
docker run -d --name "$P-bad" -v "$P-bad:/data" -e CAIRN_SECRET_KEY=change-me \
  -e CAIRN_BASE_URL="$BASE" "$IMAGE" >/dev/null
for _ in $(seq 30); do
  [ "$(docker inspect -f '{{.State.Running}}' "$P-bad")" = true ] || break
  sleep 1
done
if [ "$(docker inspect -f '{{.State.Running}}' "$P-bad")" = true ]; then
  msg="the server started with CAIRN_SECRET_KEY=change-me in production"
  if [ "${SMOKE_SKIP_PROD_CHECK:-0}" = 1 ]; then echo "   WARN: $msg"; else fail "$msg"; fi
else
  code="$(docker inspect -f '{{.State.ExitCode}}' "$P-bad")"
  [ "$code" != 0 ] || fail "exited with code 0"
  # read the logs first: `docker logs | grep -q` can fail under pipefail (grep closes the pipe)
  bad_logs="$(docker logs "$P-bad" 2>&1 || true)"
  grep -i "secret" >/dev/null <<<"$bad_logs" || fail "the error does not mention the secret key"
  ok "refused to start (exit $code): $(grep -i secret <<<"$bad_logs" | head -1)"
fi
docker rm -f "$P-bad" >/dev/null

say "3. seed the fictional demo, start in production mode"
docker run --rm -v "$P-data:/data" -e CAIRN_ENV=dev -e CAIRN_SECRET_KEY="$SECRET" \
  "$IMAGE" python -m cairn.demo >/dev/null \
  || fail "seeding the demo failed (python -m cairn.demo; see the error above)"
docker run -d --name "$P-app" -p "127.0.0.1:$PORT:8000" -v "$P-data:/data" \
  -e CAIRN_SECRET_KEY="$SECRET" -e CAIRN_BASE_URL="$BASE" "$IMAGE" >/dev/null
wait_healthy "$P-app" 120
ok "healthy (docker inspect)"
[ "$(docker exec "$P-app" id -u)" = 10001 ] || fail "server process is not uid 10001"
ok "server runs as uid 10001"
rev="$(docker exec "$P-app" python -c "import sqlite3; print(sqlite3.connect('/data/cairn.db').execute('select version_num from alembic_version').fetchone()[0])")"
ok "migrations ran (alembic_version $rev)"

say "4. serves the demo"
curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null || fail "/api/health"
curl -fsS "http://127.0.0.1:$PORT/api/projects/$SLUG" | grep "\"$SLUG\"" >/dev/null || fail "demo project"
curl -fsS "http://127.0.0.1:$PORT/" | grep -i "<html" >/dev/null || fail "web app"
before="$(counts "$P-app")"
ok "demo project and web app ($before)"

say "5. backup while running, restore into a fresh volume"
docker run --rm --network none -v "$P-data:/data" -v "$P-backups:/backups" "$IMAGE" \
  python -m cairn.backup run /backups
docker stop "$P-app" >/dev/null
docker run --rm --network none -v "$P-restored:/data" -v "$P-backups:/backups:ro" "$IMAGE" \
  python -m cairn.backup restore /backups
docker run -d --name "$P-app2" -p "127.0.0.1:$PORT:8000" -v "$P-restored:/data" \
  -e CAIRN_SECRET_KEY="$SECRET" -e CAIRN_BASE_URL="$BASE" "$IMAGE" >/dev/null
wait_healthy "$P-app2" 120
curl -fsS "http://127.0.0.1:$PORT/api/projects/$SLUG" | grep "\"$SLUG\"" >/dev/null \
  || fail "restored server does not serve the demo"
after="$(counts "$P-app2")"
[ "$before" = "$after" ] || fail "data differs after restore: $before vs $after"
docker exec "$P-app2" git -C "/data/vault/$SLUG" log --oneline -1 >/dev/null \
  || fail "git history of the project folder is not usable"
docker exec "$P-app2" sh -c "test -z \"\$(git -C /data/vault/$SLUG status --porcelain)\"" \
  || echo "   note: the restored project folder has uncommitted files (as in the backup)"
ok "restored server is healthy and serves the demo ($after), git history ok"

say "PASS"

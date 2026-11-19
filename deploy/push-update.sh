#!/bin/sh
# Update a small server without building on it: build the image here, send it, restart.
#
#   CAIRN_HOST=ubuntu@203.0.113.7 deploy/push-update.sh
#
# Use it when the server has too little memory to build (for example 2 GB). It needs Docker
# with buildx here, and on the server a deploy as in docs/DEPLOY.md (folder CAIRN_DIR with .env).
# Steps: check the repo is clean, build linux/amd64, back up on the server, copy the compose and
# deploy files (never .env), load the image, restart, wait for "healthy", remove old images.
set -eu

HOST=${CAIRN_HOST:?Set CAIRN_HOST, for example ubuntu@203.0.113.7}
DIR=${CAIRN_DIR:-/srv/cairn}
PLATFORM=${CAIRN_PLATFORM:-linux/amd64}

cd "$(dirname "$0")/.."
if [ -n "$(git status --porcelain)" ]; then
  echo "The repository has uncommitted changes. Commit them first, so the server runs a known version." >&2
  exit 1
fi
REV=$(git rev-parse --short HEAD)
echo "== build cairn:$REV for $PLATFORM"
docker buildx build --platform "$PLATFORM" -t cairn:latest -t "cairn:$REV" --load .

echo "== backup on the server"
ssh "$HOST" "cd $DIR && docker compose run --rm --no-deps backup python -m cairn.backup run /backups"

echo "== copy compose and deploy files"
git archive --format=tar HEAD docker-compose.yml deploy .env.example docs/DEPLOY.md | ssh "$HOST" "tar -x -C $DIR"

echo "== send the image"
docker save --platform "$PLATFORM" "cairn:$REV" cairn:latest | gzip -1 | ssh "$HOST" 'gunzip | docker load'

echo "== restart"
ssh "$HOST" "cd $DIR && docker compose up -d --no-build && \
  for i in \$(seq 1 40); do s=\$(docker inspect -f '{{.State.Health.Status}}' \$(docker compose ps -q cairn)); \
    [ \"\$s\" = healthy ] && break; sleep 3; done; echo \"cairn: \$s\"; [ \"\$s\" = healthy ]"

echo "== remove old images (keeps latest, $REV and the one before)"
ssh "$HOST" "docker image ls cairn --format '{{.Tag}} {{.CreatedAt}}' | sort -k2 -r | awk '{print \$1}' \
  | grep -vE '^(latest|$REV)\$' | tail -n +2 | xargs -r -I{} docker rmi cairn:{} >/dev/null; docker image ls cairn"

echo "Done: the server runs cairn:$REV."

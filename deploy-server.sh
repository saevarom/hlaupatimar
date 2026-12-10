#!/usr/bin/env bash

set -euo pipefail

DEPLOY_USER="${DEPLOY_USER:-saevar}"
DEPLOY_HOST="${DEPLOY_HOST:-46.224.209.26}"
DEPLOY_PORT="${DEPLOY_PORT:-2222}"
DEPLOY_KEY="${DEPLOY_KEY:-$HOME/.ssh/id_rsa}"
DEPLOY_DIR="${DEPLOY_DIR:-/home/saevar/apps/hlaupatimar}"
DEPLOY_BRANCH="${DEPLOY_BRANCH:-main}"
HEALTH_PATH="${HEALTH_PATH:-/api/races/scrape/supported-types}"
# Checked on the server itself. Points at the frontend container's published port:
# plain http://localhost only answers with the reverse proxy's redirect to HTTPS.
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8080${HEALTH_PATH}}"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-90}"
PUSH_FIRST="false"

usage() {
  cat <<'EOF'
Usage: ./deploy-server.sh [--push] [--help]

Options:
  --push   Push local branch to origin before deploying
  --help   Show this help

Environment overrides:
  DEPLOY_USER, DEPLOY_HOST, DEPLOY_PORT, DEPLOY_KEY
  DEPLOY_DIR, DEPLOY_BRANCH, HEALTH_PATH
  HEALTH_URL (default http://127.0.0.1:8080$HEALTH_PATH, requested on the server)
  HEALTH_TIMEOUT (seconds to wait for a 200, default 90)
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --push)
      PUSH_FIRST="true"
      shift
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage
      exit 1
      ;;
  esac
done

if [[ ! -f "$DEPLOY_KEY" ]]; then
  echo "SSH key not found: $DEPLOY_KEY" >&2
  exit 1
fi

if [[ "$PUSH_FIRST" == "true" ]]; then
  echo "Pushing local branch to origin/$DEPLOY_BRANCH..."
  git push origin "$DEPLOY_BRANCH"
fi

echo "Deploying to ${DEPLOY_USER}@${DEPLOY_HOST}:${DEPLOY_PORT}..."

ssh -p "$DEPLOY_PORT" -i "$DEPLOY_KEY" "${DEPLOY_USER}@${DEPLOY_HOST}" \
  "DEPLOY_DIR='$DEPLOY_DIR' DEPLOY_BRANCH='$DEPLOY_BRANCH' HEALTH_URL='$HEALTH_URL' HEALTH_TIMEOUT='$HEALTH_TIMEOUT' bash -se" <<'EOF'
set -euo pipefail

cd "$DEPLOY_DIR"

git fetch origin
git checkout "$DEPLOY_BRANCH"
git reset --hard "origin/$DEPLOY_BRANCH"

sudo docker compose --env-file .env.server -f docker-compose.server.yml up -d --build
sudo docker compose --env-file .env.server -f docker-compose.server.yml ps

# The web container migrates and collects static files before it serves requests,
# so wait for it. Only a 200 with a body counts: redirects and error pages do not.
echo "Waiting for $HEALTH_URL (up to ${HEALTH_TIMEOUT}s)..."
deadline=$((SECONDS + HEALTH_TIMEOUT))
status="000"
while true; do
  status="$(curl -sS -o /tmp/hlaupatimar-health.json -w '%{http_code}' --max-time 10 "$HEALTH_URL" 2>/dev/null || true)"
  if [[ "$status" == "200" && -s /tmp/hlaupatimar-health.json ]]; then
    break
  fi
  if (( SECONDS >= deadline )); then
    echo "Health check FAILED: last status ${status:-000} from $HEALTH_URL" >&2
    head -c 300 /tmp/hlaupatimar-health.json >&2 2>/dev/null || true
    echo >&2
    sudo docker compose --env-file .env.server -f docker-compose.server.yml logs --tail 30 web >&2 || true
    exit 1
  fi
  sleep 3
done

echo "Health OK (200):"
head -c 300 /tmp/hlaupatimar-health.json
echo
EOF

echo "Deploy complete."

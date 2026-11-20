#!/usr/bin/env bash
# Ephemeral Postgres 17 for tests, one container per agent.
#   test_db.sh start <name> <port>
#   test_db.sh stop|status <name> [<port>]
# <name> must match ^wm-[a-z0-9-]+$ (exit 2 otherwise), so this script can only
# ever touch containers of this repo.
#   start  - run/resume the container, wait for readiness
#   stop   - remove the container and its volumes
#   status - print running | stopped | absent
# DSN: postgresql://postgres:test@127.0.0.1:<port>/postgres
set -euo pipefail

IMAGE=postgres:17
ACTION="${1:-}"
CONTAINER="${2:-}"
PORT="${3:-}"

usage() {
  echo "usage: $(basename "$0") start <name> <port> | stop|status <name> [<port>]" >&2
  exit 2
}

case "$ACTION" in start|stop|status) ;; *) usage ;; esac
[[ "$CONTAINER" =~ ^wm-[a-z0-9-]+$ ]] || { echo "bad container name: '$CONTAINER'" >&2; exit 2; }
# The port is needed only to publish a new container; stop and status find it by name.
if [[ "$ACTION" == start || -n "$PORT" ]]; then
  [[ "$PORT" =~ ^[0-9]+$ ]] || usage
fi

exists()  { docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER"; }
running() { docker ps    --format '{{.Names}}' | grep -qx "$CONTAINER"; }

start() {
  if running; then
    echo "already running on port $PORT"
    return 0
  fi
  if exists; then
    docker start "$CONTAINER" >/dev/null
  else
    docker run -d --name "$CONTAINER" \
      -e POSTGRES_PASSWORD=test -p "127.0.0.1:$PORT:5432" \
      --tmpfs /var/lib/postgresql/data "$IMAGE" >/dev/null
  fi
  for _ in $(seq 1 30); do
    # -h 127.0.0.1 -p 5432: probe TCP, not the unix socket the postgres init server also binds.
    if docker exec "$CONTAINER" pg_isready -h 127.0.0.1 -p 5432 -U postgres >/dev/null 2>&1; then
      echo "ready on port $PORT"
      return 0
    fi
    sleep 1
  done
  echo "timed out waiting for postgres" >&2
  return 1
}

stop() {
  if exists; then
    docker rm -fv "$CONTAINER" >/dev/null
    echo "removed"
  else
    echo "not present"
  fi
}

status() {
  if running; then
    echo "running"
  elif exists; then
    echo "stopped"
  else
    echo "absent"
  fi
}

"$ACTION"

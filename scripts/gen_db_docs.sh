#!/usr/bin/env bash
# Generate schema docs for the tenant and app schemas into the active use-case pack (USECASE, or the only pack):
#   usecases/<name>/docs/db/index.html      interactive ERD explorer (offline, single file)
#   usecases/<name>/docs/db/<schema>/       Markdown + SVG reference pages (tbls; configs in usecases/<name>/.tbls/)
#
#   scripts/gen_db_docs.sh          # regenerate docs
#   scripts/gen_db_docs.sh diff     # exit non-zero if docs are out of date with the live DB
#
# Uses a local `tbls` binary if installed, otherwise the official Docker image.
set -euo pipefail
cd "$(dirname "$0")/.."

set -a; [ -f .env ] && source .env; set +a
: "${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in .env}"
if [ -n "${USECASE:-}" ]; then PACK="usecases/${USECASE}"; else
  packs=(usecases/*/usecase.yaml); [ ${#packs[@]} -eq 1 ] || { echo "set USECASE" >&2; exit 2; }
  PACK="$(dirname "${packs[0]}")"; fi
ROOT="$PWD"; cd "$PACK"
HOST="${POSTGRES_HOST:-localhost}"
PORT="${POSTGRES_PORT:-5433}"
DB="${POSTGRES_DB:-insights_copilot}"
USER_="${POSTGRES_USER:-copilot_admin}"

cmd="${1:-doc}"
case "$cmd" in
  doc)  args=(doc --rm-dist) ;;
  diff) args=(diff) ;;
  *) echo "usage: $0 [doc|diff]" >&2; exit 2 ;;
esac

run_tbls() {
  local host="$1"; shift
  local dsn="postgres://${USER_}:${POSTGRES_PASSWORD}@${host}:${PORT}/${DB}?sslmode=disable"
  if command -v tbls >/dev/null 2>&1; then
    TBLS_DSN="$dsn" tbls "$@"
  else
    # Inside the container, "localhost" is the container itself; reach the host's port instead.
    [ "$host" = "localhost" ] || [ "$host" = "127.0.0.1" ] && dsn="${dsn/@${host}:/@host.docker.internal:}"
    docker run --rm -u "$(id -u):$(id -g)" -v "$PWD:/work" -w /work \
      --add-host=host.docker.internal:host-gateway \
      -e TBLS_DSN="$dsn" ghcr.io/k1low/tbls:latest "$@"
  fi
}

for schema in tenant app; do
  echo "==> ${schema}"
  run_tbls "$HOST" "${args[@]}" -c ".tbls/${schema}.yml"
done

if [ "$cmd" = doc ]; then
  python3 "$ROOT/scripts/erd/build_erd.py" "$PWD" "$DB"
fi

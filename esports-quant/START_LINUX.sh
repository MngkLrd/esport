#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -f frontend/out/index.html ]; then
  (cd frontend && bun install --frozen-lockfile && bun run typecheck && bun run build)
fi
exec python3 -m esports_quant.webui

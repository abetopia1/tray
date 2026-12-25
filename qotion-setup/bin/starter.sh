#!/bin/sh
# Build the starter workspace in your Private section: a home page, a notes inbox and a task database.
# Running it again finds the existing home page and changes nothing.
set -eu
. "$(dirname "$0")/lib.sh"
need_install
need_docker

HERMES_ENV="${HERMES_HOME:-$HOME/.hermes}/.env"
if [ -z "${QOTION_API_TOKEN:-}" ]; then QOTION_API_TOKEN="$(key_get "$HERMES_ENV" MCP_QOTION_API_KEY)"; fi
ask_token "Paste a Qotion API token with Read and write (input hidden): "
printf '%s' "$TOKEN" | mcp_run starter

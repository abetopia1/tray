#!/bin/sh
# Remove the setup and keep your data.
#   undo.sh [--yes]
# It stops Qotion, removes the Tailscale address, the nightly backup and the AI app entries.
# The database, the uploaded files, the backups and .env stay. install.sh brings everything back.
set -eu
. "$(dirname "$0")/lib.sh"
need_install

if [ "${1:-}" != --yes ]; then
  say "This stops Qotion and disconnects your devices and AI apps. Your pages and backups stay."
  printf 'Type undo to go ahead: '
  read -r answer
  [ "$answer" = undo ] || die "stopped. Nothing was changed."
fi
need_docker
STAMP="$(date +%Y%m%d-%H%M%S)"

if app_ready; then
  step "Last backup"
  sh "$QOTION_HOME/bin/backup.sh"
fi

step "Nightly backup"
sh "$QOTION_HOME/bin/backup.sh" --unschedule
say "removed"

https_port="$(conf_get HTTPS_PORT)"
if [ -n "$https_port" ] && find_tailscale; then
  step "Tailscale address"
  # Only Qotion's own entry goes. Anything else Tailscale serves stays.
  if [ "$(ts_state | node_run tailscale.mjs verify "$(app_port)" "$https_port")" = ok ]; then
    ts serve "--https=$https_port" off
    say "removed port $https_port"
  else
    say "port $https_port does not belong to Qotion, left alone"
  fi
fi

step "AI apps"
if command -v claude >/dev/null 2>&1 && claude mcp get qotion >/dev/null 2>&1; then
  claude mcp remove --scope user qotion
fi
desktop="$HOME/Library/Application Support/Claude/claude_desktop_config.json"
if [ -f "$desktop" ] && grep -q '"qotion"' "$desktop"; then
  if updated="$(node_run desktop-config.mjs remove < "$desktop")"; then
    cp "$desktop" "$desktop.before-undo-$STAMP"
    printf '%s\n' "$updated" > "$desktop"
    say "removed from Claude Desktop"
  fi
fi
hermes_home="${HERMES_HOME:-$HOME/.hermes}"
if [ -n "$(key_get "$hermes_home/.env" MCP_QOTION_API_KEY)" ]; then
  if command -v hermes >/dev/null 2>&1; then
    printf '\n' | HERMES_HOME="$hermes_home" hermes mcp remove qotion || true
  fi
  key_unset "$hermes_home/.env" MCP_QOTION_API_KEY
  say "removed from Hermes"
fi

step "Qotion"
dc down
say "stopped. Your data is still here:"
say "  pages and files   Docker volumes qotion_pgdata and qotion_files"
say "  backups           $BACKUP_ROOT"
say "To bring it back, run install.sh again."

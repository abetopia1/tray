#!/bin/sh
# Connect AI apps on this Mac to Qotion.
#   connect.sh                  # all of the below that are installed
#   connect.sh claude-code
#   connect.sh claude-desktop
#   connect.sh hermes           # HERMES_HOME=~/.hermes/profiles/<name> targets a profile
#
# Every file it changes is copied first.
set -eu
. "$(dirname "$0")/lib.sh"
need_install
need_docker

URL="$(app_url)/mcp"
STAMP="$(date +%Y%m%d-%H%M%S)"
DESKTOP_DIR="$HOME/Library/Application Support/Claude"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"

claude_code() {
  step "Claude Code"
  if ! command -v claude >/dev/null 2>&1; then say "not installed here, skipped"; return; fi
  if claude mcp get qotion >/dev/null 2>&1; then
    say "already connected"
  else
    claude mcp add --scope user --transport http qotion "$URL"
  fi
  say "Your step: open Claude Code, type /mcp, choose qotion, then Authenticate."
}

claude_desktop() {
  step "Claude Desktop"
  if [ ! -d "$DESKTOP_DIR" ]; then say "not installed here, skipped"; return; fi
  if ! command -v npx >/dev/null 2>&1; then
    say "Node.js is not installed, so use the extension instead."
    say "Your step: open $(app_url), go to Settings > Connections > Claude Desktop, and install it from there."
    return
  fi
  config="$DESKTOP_DIR/claude_desktop_config.json"
  [ -f "$config" ] || printf '{}\n' > "$config"
  updated="$(node_run desktop-config.mjs add "$URL" < "$config")" ||
    die "$config is not valid JSON, so it was left alone"
  if [ "$updated" = "$(cat "$config")" ]; then
    say "already connected"
  else
    cp "$config" "$config.before-qotion-$STAMP"
    printf '%s\n' "$updated" > "$config"
    say "added. The old file is $config.before-qotion-$STAMP"
  fi
  say "Your step: quit Claude Desktop fully and open it again. The first use opens a sign-in page."
}

hermes_agent() {
  step "Hermes"
  if ! command -v hermes >/dev/null 2>&1 || [ ! -f "$HERMES_HOME/config.yaml" ]; then
    say "not set up here, skipped"
    return
  fi
  say "Hermes gets its own token, so you can cut it off without touching anything else."
  say "In Qotion: Settings > API tokens > New token. Name it Hermes and choose Read and write."
  ask_token "Paste the token (input hidden): "
  names="$(printf '%s' "$TOKEN" | mcp_run check)" || die "Qotion refused that token. Nothing was changed."
  say "token works for: $names"

  saved="$HERMES_HOME/backups/qotion-setup/$STAMP"
  mkdir -p "$saved"
  cp "$HERMES_HOME/config.yaml" "$saved/"
  if [ -f "$HERMES_HOME/.env" ]; then cp "$HERMES_HOME/.env" "$saved/env"; chmod 600 "$saved/env"; fi

  # Hermes reads this name for a server called qotion, and its config only refers to it.
  key_set "$HERMES_HOME/.env" MCP_QOTION_API_KEY "$TOKEN"
  chmod 600 "$HERMES_HOME/.env"

  # Hermes runs on this Mac, so the loopback address keeps working when Tailscale is off.
  hermes_url="http://127.0.0.1:$(app_port)/mcp"
  export HERMES_HOME
  if grep -q '^  qotion:' "$HERMES_HOME/config.yaml"; then printf '\n' | hermes mcp remove qotion >/dev/null 2>&1 || true; fi
  # Blank lines accept Hermes's own defaults: use the saved token, enable every tool.
  printf '\n\n\n' | hermes mcp add qotion --url "$hermes_url" --auth header || true
  if grep -q '^  qotion:' "$HERMES_HOME/config.yaml"; then
    say "added. The old config is in $saved"
  else
    say "Hermes did not save the server. Run this and accept the defaults:"
    say "  HERMES_HOME=\"$HERMES_HOME\" hermes mcp add qotion --url $hermes_url --auth header"
    return 1
  fi
}

case "${1:-all}" in
  claude-code) claude_code ;;
  claude-desktop) claude_desktop ;;
  hermes) hermes_agent ;;
  all) claude_code; claude_desktop; hermes_agent ;;
  *) die "usage: connect.sh [claude-code|claude-desktop|hermes]" ;;
esac

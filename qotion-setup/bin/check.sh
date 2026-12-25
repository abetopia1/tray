#!/bin/sh
# Test every part of the setup and print pass, fail or to do. Changes nothing.
#   check.sh
# Exit code 1 means at least one FAIL.
set -eu
. "$(dirname "$0")/lib.sh"
need_install

FAILS=0
TODOS=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n      fix: %s\n' "$1" "$2"; FAILS=$((FAILS + 1)); }
todo() { printf 'TODO  %s\n      how: %s\n' "$1" "$2"; TODOS=$((TODOS + 1)); }

finish() {
  printf '\n'
  if [ "$FAILS" -gt 0 ]; then say "$FAILS failed. Start with the first FAIL above."; exit 1; fi
  if [ "$TODOS" -gt 0 ]; then say "Nothing failed. $TODOS left to do."; else say "Everything passed."; fi
  exit 0
}

PORT="$(app_port)"
URL="$(app_url)"
HTTPS_PORT="$(conf_get HTTPS_PORT)"

step "This Mac"
if ! docker_up; then
  fail "Docker is running" "open Docker and wait until it says it is running, then run this again"
  finish
fi
pass "Docker is running"

if app_ready; then
  pass "Qotion is healthy"
else
  fail "Qotion is healthy" "$CMD start, and if that fails, $CMD logs"
  finish
fi

running="$(docker inspect --format '{{.Config.Image}}' "$(dc ps -q app)")"
if [ "$running" = "$(image_ref)" ]; then
  pass "running the pinned image ($(key_get "$QOTION_HOME/release.conf" QOTION_VERSION))"
else
  fail "running the pinned image" "$CMD start"
fi

bound="$(dc port app 3000 2>/dev/null || true)"
case "$bound" in
  127.0.0.1:*) pass "only this Mac can reach it directly" ;;
  *) fail "only this Mac can reach it directly (it listens on ${bound:-nothing})" "run install.sh again" ;;
esac

if is_mac; then
  sleep_minutes="$(pmset -g 2>/dev/null | awk '$1 == "sleep" {print $2; exit}')"
  if [ "${sleep_minutes:-0}" = 0 ]; then
    pass "this Mac stays awake"
  else
    todo "this Mac sleeps after $sleep_minutes minutes, and Qotion is unreachable while it sleeps" \
         "System Settings > Energy (on a laptop: Battery > Options), turn on 'Prevent automatic sleeping when the display is off'"
  fi
fi

step "Sign-in"
if [ "$(dc exec -T app printenv SIGNUP_MODE < /dev/null)" = invite-only ]; then
  pass "sign-ups are locked"
else
  fail "sign-ups are locked" "sign in once, then run: $CMD lock"
fi

# Google answers a wrong client or address with a redirect to its error page, and names the error there.
auth_url="$(curl -fsS --max-time 10 -X POST "http://127.0.0.1:$PORT/api/v1/accounts/google" \
  -H "Origin: $URL" -H 'Content-Type: application/json' -d '{"next":"/"}' 2>/dev/null | node_run google-client.mjs --url || true)"
case "$auth_url" in
  https://accounts.google.com/*)
    landing="$(curl -s -o /dev/null -w '%{redirect_url}' --max-time 15 "$auth_url" || true)"
    case "$landing" in
      "") todo "Google accepts this address (Google did not answer)" "check the internet connection and run this again" ;;
      */oauth/error*)
        problem="$(printf '%s' "$landing" | node_run google-client.mjs --error)"
        case "$problem" in
          redirect_uri_mismatch) fail "Google accepts this address" "add $URL/api/auth/callback/google to the client's redirect URIs in the Google console" ;;
          invalid_client) fail "Google knows this client" "download the client JSON again, then: sh install.sh --google <file>" ;;
          *) fail "Google accepts this sign-in ($problem)" "compare the client with docs/google-sign-in.md" ;;
        esac ;;
      *) pass "Google accepts this address" ;;
    esac ;;
  *) fail "Google sign-in is set up" "run install.sh again with the client JSON in Downloads" ;;
esac

if [ "$(db_query "select count(*) from account where provider_id = 'google'")" != 0 ]; then
  pass "you have signed in with Google"
else
  todo "sign in with Google" "open $URL"
fi

step "Other devices"
if [ -z "$HTTPS_PORT" ]; then
  todo "Tailscale address (this install is for this Mac only)" "run install.sh without --local"
elif ! find_tailscale; then
  fail "Tailscale is installed" "https://tailscale.com/download"
else
  case "$(ts_state | node_run tailscale.mjs verify "$PORT" "$HTTPS_PORT")" in
    ok) pass "Tailscale serves $URL" ;;
    public) fail "Qotion is private: port $HTTPS_PORT is open to the internet" "tailscale funnel --https=$HTTPS_PORT off, then run install.sh again" ;;
    *) fail "Tailscale serves $URL" "run install.sh again" ;;
  esac
  if curl -fsS --max-time 10 "$URL/healthz" >/dev/null 2>&1; then
    pass "the https address answers"
  else
    fail "the https address answers" "open Tailscale and check that it is connected"
  fi
  if curl -fsS --max-time 10 "$URL/.well-known/oauth-protected-resource/mcp" 2>/dev/null | grep -q "\"$URL/mcp\""; then
    pass "AI apps are pointed at $URL/mcp"
  else
    fail "AI apps are pointed at $URL/mcp" "run install.sh again"
  fi
  if [ "$(db_query "select count(*) from session where user_agent ilike '%iphone%'")" != 0 ]; then
    pass "your iPhone has signed in"
  else
    todo "sign in on your iPhone" "turn on Tailscale there, then open $URL in Safari"
  fi
fi

step "AI apps"
if [ "$(db_query "select count(*) from mcp_grants")" != 0 ]; then
  pass "Claude has signed in"
else
  todo "sign in from Claude" "$CMD connect, then type /mcp in Claude Code"
fi
hermes_token="$(key_get "${HERMES_HOME:-$HOME/.hermes}/.env" MCP_QOTION_API_KEY)"
if [ -z "$hermes_token" ]; then
  todo "connect Hermes" "$CMD connect hermes"
elif names="$(printf '%s' "$hermes_token" | mcp_run check 2>/dev/null)"; then
  pass "the Hermes token works for: $names"
else
  fail "the Hermes token works" "make a new token in Settings > API tokens, then: $CMD connect hermes"
fi

step "Backups"
last="$(find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'qotion-[0-9]*-[0-9]*' ! -name '*.partial' | sort | tail -n 1)"
if [ -z "$last" ]; then
  fail "there is a backup" "$CMD backup"
elif [ -n "$(find "$last" -maxdepth 0 -mtime +1)" ]; then
  fail "the last backup is recent ($(basename "$last"))" "$CMD backup, then read $QOTION_HOME/logs/backup.log"
else
  pass "the last backup is recent ($(basename "$last"))"
fi
case "$(cat "$BACKUP_ROOT/last-run" 2>/dev/null)" in
  failed*) fail "the last backup run worked" "read $QOTION_HOME/logs/backup.log" ;;
esac
case "$(cat "$BACKUP_ROOT/last-cloud" 2>/dev/null)" in
  ok*) pass "it was copied to iCloud Drive" ;;
  failed*) fail "it was copied to iCloud Drive" "System Settings > Privacy & Security > Files and Folders, allow iCloud Drive, then: $CMD backup" ;;
  *) todo "iCloud copy (no iCloud Drive found)" "turn on iCloud Drive, or set CLOUD_DIR=/some/folder in $CONF_FILE" ;;
esac
if command -v launchctl >/dev/null 2>&1; then
  if launchctl print "gui/$(id -u)/$JOB_LABEL" >/dev/null 2>&1; then
    pass "the nightly backup is scheduled"
  else
    fail "the nightly backup is scheduled" "sh $QOTION_HOME/bin/backup.sh --schedule"
  fi
fi

finish

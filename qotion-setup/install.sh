#!/bin/sh
# Install Qotion on the Mac that hosts Hermes. Safe to run again at any time.
#
#   sh install.sh            # private https address through Tailscale
#   sh install.sh --local    # this Mac only, at http://localhost
#
# Options: --no-wait         finish without waiting for your first sign-in
#          --google FILE     use this Google client file instead of searching Downloads
# Env:     QOTION_HOME (default ~/qotion)
#          QOTION_PORTS (ports to try, first free one wins)
#          QOTION_TEST_IMAGE (a locally built image, for the tests)
set -eu

PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=bin/lib.sh
. "$PKG_DIR/bin/lib.sh"

LOCAL=0
WAIT=1
CLIENT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --local) LOCAL=1 ;;
    --no-wait) WAIT=0 ;;
    --google) CLIENT="${2:-}"; [ -n "$CLIENT" ] || die "--google needs a file"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

step "Docker"
need_docker 180
say "running"

step "Files in $QOTION_HOME"
if [ -d "$QOTION_HOME" ] && [ ! -f "$QOTION_HOME/.qotion-setup" ] && [ -n "$(ls -A "$QOTION_HOME")" ]; then
  die "$QOTION_HOME already holds something else. Move it, or choose another folder with QOTION_HOME=/path sh install.sh"
fi
umask 077
mkdir -p "$QOTION_HOME/bin" "$QOTION_HOME/js" "$QOTION_HOME/logs" "$BACKUP_ROOT"
: > "$QOTION_HOME/.qotion-setup"
cp "$PKG_DIR"/bin/*.sh "$QOTION_HOME/bin/"
cp "$PKG_DIR"/js/*.mjs "$QOTION_HOME/js/"
cp "$PKG_DIR/qotion" "$QOTION_HOME/qotion"
chmod 700 "$QOTION_HOME/qotion"

# An installed release stays as it is; upgrade.sh is the only way to change it.
if [ ! -f "$QOTION_HOME/compose.yaml" ]; then
  version="$(key_get "$PKG_DIR/release.conf" QOTION_VERSION)"
  curl -fsSL -o "$QOTION_HOME/compose.yaml.new" "$RELEASES/v$version/compose.yaml" || die "could not download Qotion $version"
  if [ "$(sha256 "$QOTION_HOME/compose.yaml.new")" != "$(key_get "$PKG_DIR/release.conf" QOTION_COMPOSE_SHA256)" ]; then
    rm -f "$QOTION_HOME/compose.yaml.new"
    die "the downloaded compose.yaml is not the reviewed one. Nothing was installed."
  fi
  cp "$PKG_DIR/release.conf" "$QOTION_HOME/release.conf"
  if [ -n "${QOTION_TEST_IMAGE:-}" ]; then key_set "$QOTION_HOME/release.conf" QOTION_IMAGE "$QOTION_TEST_IMAGE"; fi
  write_pin "$(image_ref)"
  mv "$QOTION_HOME/compose.yaml.new" "$QOTION_HOME/compose.yaml"
fi
say "Qotion $(key_get "$QOTION_HOME/release.conf" QOTION_VERSION), pinned to $(image_ref)"
docker image inspect "$(image_ref)" >/dev/null 2>&1 || docker pull "$(image_ref)"

step "Address"
port="$(env_get APP_PORT)"
if [ -z "$port" ]; then
  port=""
  for candidate in ${QOTION_PORTS:-3000 3080 3180 3280}; do
    if port_free "$candidate"; then port="$candidate"; break; fi
  done
  [ -n "$port" ] || die "ports ${QOTION_PORTS:-3000, 3080, 3180 and 3280} are all in use. Name a free one: QOTION_PORTS=3999 sh install.sh"
fi

https_port=""
url="http://localhost:$port"
if [ "$LOCAL" -eq 0 ]; then
  if find_tailscale; then
    plan="$(ts_state | node_run tailscale.mjs plan "$port" "$(conf_get HTTPS_PORT)")"
    case "$plan" in
      ERROR=*) die "${plan#ERROR=} To run without Tailscale: sh install.sh --local" ;;
    esac
    ts_host="$(printf '%s\n' "$plan" | sed -n 's/^HOST=//p')"
    https_port="$(printf '%s\n' "$plan" | sed -n 's/^PORT=//p')"
    url="https://$ts_host"
    if [ "$https_port" != 443 ]; then url="$url:$https_port"; fi
  else
    die "Tailscale is not installed. Get it from https://tailscale.com/download, or run: sh install.sh --local"
  fi
fi
say "$url (port $port on this Mac)"

step "Google sign-in"
redirect="$url/api/auth/callback/google"

# Downloads may hold client files of other projects, so only one that lists this address counts.
find_client() {
  for file in "$QOTION_HOME"/client_secret*.json "$HOME"/Downloads/client_secret*.json; do
    if [ -f "$file" ] && [ "$(node_run google-client.mjs "$redirect" < "$file")" = ok ]; then
      printf '%s\n' "$file"
      return
    fi
  done
}

if [ -n "$CLIENT" ]; then
  [ -f "$CLIENT" ] || die "$CLIENT does not exist"
  case "$(node_run google-client.mjs "$redirect" < "$CLIENT")" in
    ok) ;;
    missing-uri) say "note: this file does not list $redirect. Add it to the client in the Google console, or sign-in fails." ;;
    wrong-type) die "$CLIENT is not a 'Web application' client. Create one of that type." ;;
    *) die "$CLIENT is not readable JSON. Download it again." ;;
  esac
elif [ -n "$(env_get GOOGLE_CLIENT_ID)" ]; then
  say "already set. The client must list $redirect"
else
  CLIENT="$(find_client)"
  if [ -z "$CLIENT" ]; then
    say "Only you can do this step. The guide is docs/google-sign-in.md in this package."
    say "Paste this as the authorised redirect URI:"
    say ""
    say "    $redirect"
    say ""
    say "Then download the client JSON to your Downloads folder."
    if [ -t 0 ]; then
      if is_mac; then open "https://console.cloud.google.com/auth/clients" || true; fi
      printf 'Press Return when the JSON is in Downloads. '
      read -r _
      CLIENT="$(find_client)"
    fi
    if [ -z "$CLIENT" ]; then
      say "No client file in Downloads lists that address yet."
      say "Run install.sh again once it does, or name the file yourself: sh install.sh --google <file>"
      exit 3
    fi
  fi
fi
if [ -n "$CLIENT" ]; then
  say "using $CLIENT"
  cp "$CLIENT" "$QOTION_HOME/client_secret.json"
fi

had_env=0
if [ -f "$ENV_FILE" ]; then had_env=1; fi
if [ -f "$QOTION_HOME/client_secret.json" ]; then set -- /config/client_secret.json; else set --; fi
docker run --rm --network none --user "$(id -u):$(id -g)" -v "$QOTION_HOME:/config" \
  "$(image_ref)" node setup/scripts/setup-env.ts --dir /config "$@"
rm -f "$QOTION_HOME/client_secret.json"
if [ "$had_env" -eq 0 ]; then env_set SIGNUP_MODE open; fi
env_set APP_PORT "$port"
env_set APP_URL "$url"
conf_set HTTPS_PORT "$https_port"

step "Start"
dc up -d --wait --quiet-pull
say "healthy"

if [ -n "$https_port" ]; then
  step "Private https address"
  if [ ! -f "$BACKUP_ROOT/tailscale-serve-before.json" ]; then
    ts serve status --json > "$BACKUP_ROOT/tailscale-serve-before.json" 2>/dev/null || true
  fi
  if [ "$(ts_state | node_run tailscale.mjs verify "$port" "$https_port")" != ok ]; then
    ts serve --bg "--https=$https_port" "http://127.0.0.1:$port"
  fi
  verdict="$(ts_state | node_run tailscale.mjs verify "$port" "$https_port")"
  [ "$verdict" = ok ] || die "Tailscale is not serving Qotion on port $https_port ($verdict). Run: tailscale serve status"
  say "$url works on every device signed in to your tailnet, and nowhere else"
fi

step "Nightly backup"
sh "$QOTION_HOME/bin/backup.sh" --schedule

step "Sign-ups"
if [ "$(env_get SIGNUP_MODE)" = invite-only ]; then
  say "already locked"
elif [ "$WAIT" -eq 1 ]; then
  if is_mac; then open "$url" || true; fi
  say "Sign in at $url now. Sign-ups lock as soon as you are in."
  sh "$QOTION_HOME/bin/lock.sh" --wait
else
  say "still open. After you sign in, run: $CMD lock"
fi

# This waits until the lock has restarted the app, because a restart would break a running backup.
step "First backup"
sh "$QOTION_HOME/bin/backup.sh" --first

step "Done"
say "Next: $CMD connect"

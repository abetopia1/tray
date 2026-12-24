# shellcheck shell=sh
# Helpers shared by every script. POSIX sh, so macOS bash 3.2 and BSD tools are enough.

QOTION_HOME="${QOTION_HOME:-$HOME/qotion}"
ENV_FILE="$QOTION_HOME/.env"
CONF_FILE="$QOTION_HOME/setup.conf"
BACKUP_ROOT="$QOTION_HOME/backups"
JOB_LABEL="com.qotion-setup.backup"
# The tests point these two at a local copy.
RELEASES="${QOTION_RELEASES:-https://github.com/fastestdevalive/qotion/releases/download}"
IMAGE_REPO="${QOTION_IMAGE_REPO:-ghcr.io/fastestdevalive/qotion}"

# CMD is how messages name the qotion command, ready to paste into Terminal.
# shellcheck disable=SC2088
case "$QOTION_HOME" in
  "$HOME"/*) CMD="~/${QOTION_HOME#"$HOME"/}/qotion" ;;
  *) CMD="$QOTION_HOME/qotion" ;;
esac

# launchd starts jobs with a short PATH that misses Docker and Hermes.
for dir in /usr/local/bin /opt/homebrew/bin "$HOME/.docker/bin" "$HOME/.orbstack/bin" \
           "$HOME/.local/bin" /Applications/Docker.app/Contents/Resources/bin; do
  case ":$PATH:" in
    *":$dir:"*) ;;
    *) if [ -d "$dir" ]; then PATH="$PATH:$dir"; fi ;;
  esac
done
export PATH

# Compose prefers shell variables over .env, so stray ones must not leak in.
unset APP_PORT APP_URL POSTGRES_PASSWORD QOTION_NET QOTION_FILES_DIR COMPOSE_FILE
# Each test run gets its own Docker project and network, away from a real install.
export COMPOSE_PROJECT_NAME="${QOTION_TEST_PROJECT:-qotion}"
if [ -n "${QOTION_TEST_NET:-}" ]; then export QOTION_NET="$QOTION_TEST_NET"; fi

say()  { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }
is_mac() { [ "$(uname -s)" = Darwin ]; }

notify() {
  if command -v osascript >/dev/null 2>&1; then
    osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title "Qotion"' -e 'end run' \
      "$1" >/dev/null 2>&1 || true
  fi
}

sha256() {
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1"; else sha256sum "$1"; fi | awk '{print $1}'
}

# key_get FILE KEY prints the last value of KEY.
key_get() {
  if [ -f "$1" ]; then sed -n "s/^$2=//p" "$1" | tail -n 1; fi
}

# key_set FILE KEY VALUE replaces or appends one line and leaves the others alone.
key_set() {
  [ -f "$1" ] || ( umask 077; : > "$1" )
  key_tmp="$(mktemp "${TMPDIR:-/tmp}/qotion.XXXXXX")"
  KEY="$2" VALUE="$3" awk '
    BEGIN { k = ENVIRON["KEY"] "="; v = ENVIRON["VALUE"] }
    index($0, k) == 1 { if (!done) print k v; done = 1; next }
    { print }
    END { if (!done) print k v }
  ' "$1" > "$key_tmp"
  cat "$key_tmp" > "$1"
  rm -f "$key_tmp"
}

# key_unset FILE KEY removes the line.
key_unset() {
  if [ -f "$1" ]; then
    key_tmp="$(mktemp "${TMPDIR:-/tmp}/qotion.XXXXXX")"
    KEY="$2" awk 'index($0, ENVIRON["KEY"] "=") != 1' "$1" > "$key_tmp"
    cat "$key_tmp" > "$1"
    rm -f "$key_tmp"
  fi
}

env_get()  { key_get "$ENV_FILE" "$1"; }
env_set()  { key_set "$ENV_FILE" "$1" "$2"; }
conf_get() { key_get "$CONF_FILE" "$1"; }
conf_set() { key_set "$CONF_FILE" "$1" "$2"; }

need_install() {
  [ -f "$QOTION_HOME/compose.yaml" ] && [ -f "$ENV_FILE" ] || die "Qotion is not installed in $QOTION_HOME. Run install.sh first."
}

docker_up() { docker info >/dev/null 2>&1; }

# need_docker [SECONDS] starts Docker on a Mac when it is closed, then waits for it.
need_docker() {
  command -v docker >/dev/null 2>&1 || die "Docker is not installed. Get Docker Desktop from https://www.docker.com/products/docker-desktop/ and open it once."
  if ! docker_up; then
    if is_mac && [ "${1:-120}" -gt 0 ]; then
      say "Docker is closed. Opening it."
      open -ga Docker 2>/dev/null || open -ga OrbStack 2>/dev/null || true
    fi
    waited=0
    while ! docker_up; do
      [ "$waited" -lt "${1:-120}" ] || die "Docker is not running. Open Docker, wait until it says it is running, then try again."
      sleep 3
      waited=$((waited + 3))
    done
  fi
  docker compose version >/dev/null 2>&1 || die "This Docker has no 'docker compose'. Update Docker Desktop."
}

# write_pin IMAGE makes plain 'docker compose' commands use exactly this image.
write_pin() {
  printf 'services:\n  app:\n    image: %s\n' "$1" > "$QOTION_HOME/compose.override.yaml"
}

# port_free PORT is true when nothing answers on this computer.
port_free() {
  curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$1/" && return 1
  [ $? -eq 7 ]
}

dc() { ( cd "$QOTION_HOME" && docker compose "$@" ); }

image_ref() { key_get "$QOTION_HOME/release.conf" QOTION_IMAGE; }

db_query() { dc exec -T db psql -U tn -d tn -Atc "$1" < /dev/null; }

app_port() { p="$(env_get APP_PORT)"; printf '%s\n' "${p:-3000}"; }
app_url()  { u="$(env_get APP_URL)"; printf '%s\n' "${u:-http://localhost:$(app_port)}"; }

# app_ready is true when the app answers and its database is up to date.
app_ready() { curl -fsS -o /dev/null --max-time 5 "http://127.0.0.1:$(app_port)/readyz" 2>/dev/null; }

# node_run SCRIPT [ARGS] runs js/SCRIPT in the Qotion image with no network, so the Mac needs no Node.
node_run() {
  node_script="$1"; shift
  docker run --rm -i --network none --user "$(id -u):$(id -g)" -v "$QOTION_HOME/js:/js:ro" \
    --entrypoint node "$(image_ref)" "/js/$node_script" "$@"
}

# mcp_run MODE talks to Qotion's own MCP endpoint from inside the app container. The token comes on stdin.
mcp_run() {
  dc exec -T app node --input-type=module -e "$(cat "$QOTION_HOME/js/mcp.mjs")" -- "$@"
}

# ask_token prompts with hidden input and leaves the answer in TOKEN.
ask_token() {
  TOKEN="${QOTION_API_TOKEN:-}"
  if [ -z "$TOKEN" ]; then
    printf '%s' "$1"
    stty -echo 2>/dev/null || true
    read -r TOKEN || true
    stty echo 2>/dev/null || true
    printf '\n'
  fi
  case "$TOKEN" in
    tn_pat_*) ;;
    *) die "That is not a Qotion API token. It starts with tn_pat_." ;;
  esac
}

TS=""
find_tailscale() {
  if command -v tailscale >/dev/null 2>&1; then
    TS="$(command -v tailscale)"
  elif [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
    TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
  else
    return 1
  fi
}
ts() { TAILSCALE_BE_CLI=1 "$TS" "$@"; }

# ts_state prints Tailscale's status and serve settings as one JSON document.
ts_state() {
  ts_status="$(ts status --json --peers=false 2>/dev/null)" || ts_status=null
  ts_serve="$(ts serve status --json 2>/dev/null)" || ts_serve=null
  printf '{"status":%s,"serve":%s}\n' "${ts_status:-null}" "${ts_serve:-null}"
}

# The sign-in keys in the database only open with the secret they were made with.
secret_fingerprint() {
  fp_tmp="$(mktemp "${TMPDIR:-/tmp}/qotion.XXXXXX")"
  env_get BETTER_AUTH_SECRET > "$fp_tmp"
  sha256 "$fp_tmp"
  rm -f "$fp_tmp"
}

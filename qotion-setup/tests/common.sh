# shellcheck shell=bash
# Shared by the end-to-end tests. Each run has its own folder, Docker project and network.
# PROJECT, NET and PORTS are set by the test that sources this file.
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
PKG="$PWD"
RELEASE_IMAGE="${QOTION_TEST_IMAGE:?set it to the image to install}"
SOURCE_IMAGE="${QOTION_SRC_IMAGE:?set it to the source image}"
export QOTION_TEST_IMAGE="$RELEASE_IMAGE" QOTION_TEST_PROJECT="$PROJECT" QOTION_TEST_NET="$NET" QOTION_PORTS="$PORTS"
export COMPOSE_PROJECT_NAME="$PROJECT" QOTION_NET="$NET"
APP="$PROJECT-app-1" DB="$PROJECT-db-1" DEV="$PROJECT-dev" LABEL="label=com.docker.compose.project=$PROJECT"

ROOT="$(mktemp -d)"
export HOME="$ROOT/home" STUB_STATE="$ROOT/state" PATH="$PKG/tests/stubs:$PATH"
Q="$HOME/qotion"
CLOUD="$HOME/Library/Mobile Documents/com~apple~CloudDocs/Hermes Files"
HOST=mac.example-tailnet.ts.net
URL="https://$HOST:8443"
mkdir -p "$HOME/Downloads" "$STUB_STATE" "$CLOUD"
helpers=()
failed=0

cleanup() {
  for pid in "${helpers[@]}"; do kill "$pid" 2>/dev/null; done
  docker rm -f "$DEV" >/dev/null 2>&1
  if [ -f "$Q/compose.yaml" ]; then (cd "$Q" && docker compose down -v >/dev/null 2>&1); fi
  rm -rf "$ROOT"
}
trap cleanup EXIT

part() { printf '\n%s\n' "$1"; }
ok()   { printf '  ok    %s\n' "$1"; }
bad()  { printf '  FAIL  %s\n' "$1"; [ -z "${2:-}" ] || printf '%s\n' "$2" | tail -n 12 | sed 's/^/          /'; failed=$((failed + 1)); }
# has NAME WANTED TEXT
has()  { case "$3" in *"$2"*) ok "$1" ;; *) bad "$1 (wanted: $2)" "$3" ;; esac; }
hasnt() { case "$3" in *"$2"*) bad "$1 (found: $2)" "$3" ;; *) ok "$1" ;; esac; }
is()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (wanted: $2)" "$3"; fi; }
sql()  { docker exec "$DB" psql -U tn -d tn -Atc "$1"; }
mcp()  { QOTION_TOKEN="$1" node "$PKG/tests/mcp-client.mjs" "$PORT" "$2" "$3"; }
env_value() { sed -n "s/^$1=//p" "$Q/.env"; }

state_of() {
  (cd "$Q" && find . -type f ! -path './backups/*' ! -path './logs/*' -exec sha256sum {} + | sort -k 2
   stat -c '%a %n' .env qotion .)
  cat "$STUB_STATE/serve.json"
  docker ps --no-trunc --filter "$LABEL" --format '{{.ID}} {{.Image}} {{.Ports}}'
}

# The development server shares the install's database and secrets, and has a test-only sign-in.
dev_server() {
  docker rm -f "$DEV" >/dev/null 2>&1
  docker run -d --name "$DEV" --network "container:$APP" \
    -e NODE_ENV=development -e HOST=127.0.0.1 -e PORT=4319 -e APP_URL=http://localhost:4319 \
    -e TEST_AUTH=1 -e MAILER=memory -e PUSH=memory -e SIGNUP_MODE="$(env_value SIGNUP_MODE)" \
    -e DATABASE_URL="postgres://tn:$(env_value POSTGRES_PASSWORD)@db:5432/tn" \
    -e BETTER_AUTH_SECRET="$(env_value BETTER_AUTH_SECRET)" -e INVITE_SECRET="$(env_value INVITE_SECRET)" \
    "$SOURCE_IMAGE" pnpm dev:app >/dev/null
  for _ in $(seq 1 40); do
    docker exec "$APP" node -e 'fetch("http://127.0.0.1:4319/readyz").then(r=>process.exit(r.ok?0:1),()=>process.exit(1))' && return
    sleep 0.5
  done
  bad "the development server starts" "$(docker logs "$DEV" 2>&1)"
}
sign_in() { docker exec -i "$DEV" node --input-type=module - "$@" < "$PKG/tests/session.mjs"; }


google_client() {
  jq -n --arg u "$URL/api/auth/callback/google" --arg v "https://$HOST/api/auth/callback/google" \
    '{web: {client_id: "test-client.apps.googleusercontent.com", client_secret: "test-secret", redirect_uris: [$u, $v]}}' > "$HOME/Downloads/client_secret_qotion.json"
}
quiet() { "$@" >"$ROOT/last.log" 2>&1 </dev/null; }

# make_page signs in, makes two tokens and one page, and leaves WRITE, READ, TEXT and PAGE.
make_page() {
  dev_server
  session="$(sign_in me@test.local)"
  WRITE="$(jq -r .write <<< "$session")"
  READ="$(jq -r .read <<< "$session")"
  TEXT="Backup test $RANDOM: café, 日本語, and a \$dollar sign."
  made="$(mcp "$WRITE" create_pages "$(jq -n --arg t "$TEXT" '{parent: {private: true}, pages: [{title: "Round trip", content: $t}]}')")"
  PAGE="$(jq -r '.pages[0].id' <<< "$made")"
}
page_text() { mcp "$1" fetch "{\"id\":\"$PAGE\"}" | jq -r '.. | strings'; }
# The release accepts only Google, so the test marks its user as a Google one.
google_user() {
  sql "insert into account (id, account_id, provider_id, user_id, updated_at) select gen_random_uuid(), 'google-1', 'google', id, now() from \"user\" where email = 'me@test.local'" >/dev/null
}
result() {
  printf '\n'
  if [ "$failed" -eq 0 ]; then echo "every check passed"; else echo "$failed failed"; fi
  [ "$failed" -eq 0 ]
}

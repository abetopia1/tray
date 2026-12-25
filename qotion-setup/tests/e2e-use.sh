#!/bin/bash
# Install, MCP, sign-ups, check and undo. tests/run.sh starts it.
PROJECT=qotiontest-use NET=10.213.48 PORTS="3000 3080"
. "$(dirname "$0")/common.sh"

part "Install"
# Another app already owns 443 on the tailnet and port 3000 on this computer.
jq -n --arg h "$HOST:443" '{TCP: {"443": {HTTPS: true}}, Web: {($h): {Handlers: {"/": {Proxy: "http://127.0.0.1:8787"}}}}}' > "$STUB_STATE/serve.json"
node -e 'require("http").createServer((q, r) => r.end("busy")).listen(3000, "127.0.0.1")' & helpers+=($!)
echo '{"installed":{"client_id":"other-project","client_secret":"x"}}' > "$HOME/Downloads/client_secret_other.json"
for _ in $(seq 1 20); do curl -s -o /dev/null http://127.0.0.1:3000/ && break; sleep 0.1; done

out="$(STUB_TS_STATE=NeedsLogin sh install.sh --no-wait 2>&1 </dev/null)"; code=$?
is "Tailscale signed out: stops with an error" 1 "$code"
has "and names the fix" "--local" "$out"

out="$(sh install.sh --no-wait 2>&1 </dev/null)"; code=$?
is "no Google client: stops and asks for it" 3 "$code"
has "prints the exact redirect address" "https://$HOST:8443/api/auth/callback/google" "$out"
hasnt "ignores another project's client file" "other-project" "$out"
is "nothing is running yet" "" "$(docker ps -q --filter "$LABEL")"

google_client
out="$(sh install.sh --no-wait 2>&1 </dev/null)"; code=$?
is "installs from an empty folder" 0 "$code"
[ "$code" -eq 0 ] || { bad "cannot go on" "$out"; exit 1; }
PORT="$(env_value APP_PORT)"
is "port 3000 taken: uses 3080" 3080 "$PORT"
has "is healthy" '"ok":true' "$(curl -s "http://127.0.0.1:$PORT/healthz")"
is "ready check passes" 200 "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/readyz")"
is "listens on this computer only" "127.0.0.1:$PORT" "$(docker port "$APP" 3000)"
is "443 still belongs to the other app" http://127.0.0.1:8787 "$(jq -r --arg h "$HOST:443" '.Web[$h].Handlers["/"].Proxy' "$STUB_STATE/serve.json")"
is "Qotion is on 8443" "http://127.0.0.1:$PORT" "$(jq -r --arg h "$HOST:8443" '.Web[$h].Handlers["/"].Proxy' "$STUB_STATE/serve.json")"
is "the old Tailscale settings were saved" 1 "$(jq '.Web | length' "$Q/backups/tailscale-serve-before.json")"
is "only you can read the secrets" 600 "$(stat -c %a "$Q/.env")"

is "the first backup is asked for once" 1 "$(grep -c kickstart "$STUB_STATE/launchctl.log")"
has "the schedule file is valid" "'Hour': 3, 'Minute': 40" "$(python3 -c 'import plistlib,sys; print(plistlib.load(open(sys.argv[1],"rb")))' "$HOME/Library/LaunchAgents/com.qotion-setup.backup.plist")"

state_of > "$ROOT/before"
sh install.sh --no-wait >/dev/null 2>&1 </dev/null
state_of > "$ROOT/after"
is "a second run changes nothing" "" "$(diff "$ROOT/before" "$ROOT/after")"
is "and leaves the schedule alone" 1 "$(grep -c '^bootstrap' "$STUB_STATE/launchctl.log")"

part "MCP"
make_page
has "a page made through MCP reads back the same" "$TEXT" "$(page_text "$READ")"
out="$(mcp "$READ" create_pages '{"parent":{"private":true},"pages":[{"title":"Should not exist"}]}')"; code=$?
is "a read-only token cannot write" 1 "$code"
has "and is told why" FORBIDDEN "$out"
is "and no page was made" 0 "$(sql "select count(*) from pages where title = 'Should not exist'")"
has "a made-up token is refused" "nvalid" "$(mcp "tn_pat_$(printf '%043d' 0)" list_workspaces '{}')"
has "the starter workspace is built" "Built" "$(QOTION_API_TOKEN="$WRITE" "$Q/qotion" starter 2>&1 </dev/null)"
is "with table, board and calendar views" "board,calendar,table" "$(sql "select string_agg(distinct config->>'type', ',' order by config->>'type') from views")"
before="$(sql 'select count(*) from pages')"
has "a second run finds it" "already there" "$(QOTION_API_TOKEN="$WRITE" "$Q/qotion" starter 2>&1 </dev/null)"
is "and adds nothing" "$before" "$(sql 'select count(*) from pages')"

part "Sign-ups"
has "before the lock a stranger can join" allowed "$(sign_in first@test.local --sign-in)"
out="$("$Q/qotion" lock 2>&1 </dev/null)"; code=$?
is "the lock refuses while nobody has signed in with Google" 1 "$code"
google_user
out="$("$Q/qotion" lock 2>&1 </dev/null)"
has "the lock works after that" "Sign-ups are locked" "$out"
is "the running app has it" invite-only "$(docker exec "$APP" printenv SIGNUP_MODE)"
dev_server
has "a new account is refused" SIGNUP_CLOSED "$(sign_in stranger@test.local --sign-in)"
has "an existing account still gets in" allowed "$(sign_in first@test.local --sign-in)"
sh install.sh --no-wait >/dev/null 2>&1 </dev/null
is "running install again keeps the lock" invite-only "$(docker exec "$APP" printenv SIGNUP_MODE)"
docker rm -f "$DEV" >/dev/null

part "Check"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$HOST" -addext "subjectAltName=DNS:$HOST" \
  -keyout "$ROOT/key.pem" -out "$ROOT/cert.pem" 2>/dev/null
node tests/https-front.mjs 8443 "$PORT" "$ROOT/key.pem" "$ROOT/cert.pem" & helpers+=($!)
cat "${SSL_CERT_FILE:-/etc/ssl/certs/ca-certificates.crt}" "$ROOT/cert.pem" > "$ROOT/ca.pem"
printf 'resolve = "%s:8443:127.0.0.1"\nnoproxy = "%s,127.0.0.1"\ncacert = "%s"\n' "$HOST" "$HOST" "$ROOT/ca.pem" > "$HOME/.curlrc"
mkdir -p "$HOME/.hermes"; printf 'MCP_QOTION_API_KEY=%s\n' "$WRITE" > "$HOME/.hermes/.env"
"$Q/qotion" backup >/dev/null 2>&1 </dev/null
out="$("$Q/qotion" check 2>&1 </dev/null)"
printf '%s\n' "$out" | sed 's/^/    | /'
for line in "Qotion is healthy" "sign-ups are locked" "Tailscale serves" "the https address answers" "AI apps are pointed at" "the Hermes token works" "copied to iCloud"; do
  has "check passes: $line" "PASS  $line" "$(sed 's/PASS  it was copied/PASS  copied/' <<< "$out")"
done
has "check names what Google did not like" "FAIL  Google knows this client" "$out"
has "check asks for the iPhone sign-in" "TODO  sign in on your iPhone" "$out"
jq --arg h "$HOST:8443" '.AllowFunnel[$h] = true' "$STUB_STATE/serve.json" > "$ROOT/funnel" && cp "$ROOT/funnel" "$STUB_STATE/serve.json"
has "check fails when the port is public" "FAIL  Qotion is private" "$("$Q/qotion" check 2>&1 </dev/null)"
jq 'del(.AllowFunnel)' "$STUB_STATE/serve.json" > "$ROOT/funnel" && cp "$ROOT/funnel" "$STUB_STATE/serve.json"

part "A Mac with Docker closed"
STUB_DOCKER="$(command -v docker)"
export STUB_DOCKER
touch "$STUB_STATE/docker.closed"
out="$(PATH="$PKG/tests/stubs/mac:$PATH" "$Q/qotion" check 2>&1 </dev/null)"; code=$?
has "check says Docker is closed" "FAIL  Docker is running" "$out"
is "and reports failure" 1 "$code"
quiet env PATH="$PKG/tests/stubs/mac:$PATH" "$Q/qotion" start; code=$?
is "start opens Docker and waits for it" 0 "$code"
has "by opening the app" "-ga Docker" "$(cat "$STUB_STATE/open.log" 2>/dev/null)"
has "check warns when the Mac sleeps" "TODO  this Mac sleeps after 10 minutes" "$(PATH="$PKG/tests/stubs/mac:$PATH" "$Q/qotion" check 2>&1 </dev/null)"

part "Undo"
"$Q/qotion" undo --yes >"$ROOT/undo.log" 2>&1 </dev/null; code=$?
is "undo works" 0 "$code"
[ "$code" -eq 0 ] || bad "output" "$(cat "$ROOT/undo.log")"
is "nothing is running" "" "$(docker ps -aq --filter "$LABEL")"
is "only Qotion's Tailscale entry is gone" "$HOST:443" "$(jq -r '.Web | keys | join(",")' "$STUB_STATE/serve.json")"
is "the nightly backup is gone" "" "$(ls "$HOME/Library/LaunchAgents")"
is "the Hermes token is gone" "" "$(grep MCP_QOTION "$HOME/.hermes/.env")"
sh install.sh --no-wait >/dev/null 2>&1 </dev/null
has "installing again brings the page back" "$TEXT" "$(page_text "$WRITE")"

result

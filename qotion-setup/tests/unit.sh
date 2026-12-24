#!/bin/sh
# Fast checks of the JSON helpers. Needs Node; no Docker.
set -u
cd "$(dirname "$0")/../js" || exit 1
failed=0
expect() { # expect NAME WANTED GOT
  if [ "$2" = "$3" ]; then printf 'ok    %s\n' "$1"; else printf 'FAIL  %s\n      wanted: %s\n      got:    %s\n' "$1" "$2" "$3"; failed=1; fi
}

H=mac.example-tailnet.ts.net
UP="\"status\":{\"BackendState\":\"Running\",\"CertDomains\":[\"$H\"]}"
web() { printf '"TCP":{"%s":{"HTTPS":true}},"Web":{"%s:%s":{"Handlers":{"/":{"Proxy":"%s"}}}}' "$1" "$H" "$1" "$2"; }
plan() { printf '%s' "$1" | node tailscale.mjs plan 3000 "${2:-}" | tr '\n' ' ' | sed 's/ $//'; }
verify() { printf '%s' "$1" | node tailscale.mjs verify 3000 "$2"; }

expect "nothing served: 443"              "HOST=$H PORT=443"   "$(plan "{$UP,\"serve\":null}")"
expect "443 used by another app: 8443"    "HOST=$H PORT=8443"  "$(plan "{$UP,\"serve\":{$(web 443 http://127.0.0.1:8787)}}")"
expect "443 already ours: 443"            "HOST=$H PORT=443"   "$(plan "{$UP,\"serve\":{$(web 443 http://127.0.0.1:3000)}}")"
expect "8443 already ours: 8443"          "HOST=$H PORT=8443"  "$(plan "{$UP,\"serve\":{$(web 8443 http://127.0.0.1:3000)}}")"
expect "saved port wins when free"        "HOST=$H PORT=10000" "$(plan "{$UP,\"serve\":{}}" 10000)"
expect "a public port is never used"      "HOST=$H PORT=8443"  "$(plan "{$UP,\"serve\":{\"AllowFunnel\":{\"$H:443\":true}}}")"
expect "ours but public: moves off it"    "HOST=$H PORT=8443"  "$(plan "{$UP,\"serve\":{$(web 443 http://127.0.0.1:3000),\"AllowFunnel\":{\"$H:443\":true}}}")"
expect "foreground serve counts as used"  "HOST=$H PORT=8443"  "$(plan "{$UP,\"serve\":{\"Foreground\":{\"s1\":{$(web 443 http://127.0.0.1:9)}}}}")"
expect "signed out is an error"           "ERROR"              "$(plan '{"status":{"BackendState":"NeedsLogin"},"serve":null}' | cut -c1-5)"
expect "no certificates is an error"      "ERROR"              "$(plan '{"status":{"BackendState":"Running","CertDomains":null},"serve":null}' | cut -c1-5)"
expect "tailscale not answering"          "ERROR"              "$(plan '{"status":null,"serve":null}' | cut -c1-5)"
expect "verify ours"                      ok                   "$(verify "{$UP,\"serve\":{$(web 443 http://127.0.0.1:3000)}}" 443)"
expect "verify another app"               taken                "$(verify "{$UP,\"serve\":{$(web 443 http://127.0.0.1:1)}}" 443)"
expect "verify nothing"                   missing              "$(verify "{$UP,\"serve\":{}}" 443)"
expect "verify public"                    public               "$(verify "{$UP,\"serve\":{$(web 443 http://127.0.0.1:3000),\"AllowFunnel\":{\"$H:443\":true}}}" 443)"

URI=https://$H/api/auth/callback/google
google() { printf '%s' "$1" | node google-client.mjs "$URI"; }
expect "google: right address"   ok          "$(google "{\"web\":{\"client_id\":\"a\",\"client_secret\":\"b\",\"redirect_uris\":[\"$URI\"]}}")"
expect "google: other address"   missing-uri "$(google '{"web":{"client_id":"a","client_secret":"b","redirect_uris":["https://x"]}}')"
expect "google: no addresses"    missing-uri "$(google '{"web":{"client_id":"a","client_secret":"b"}}')"
expect "google: desktop client"  wrong-type  "$(google '{"installed":{"client_id":"a","client_secret":"b"}}')"
expect "google: not JSON"        unreadable  "$(google 'oops')"
expect "google: sign-in address"  https://a  "$(printf '{"url":"https://a"}' | node google-client.mjs --url)"
expect "google: no answer"        ""         "$(printf '' | node google-client.mjs --url)"
expect "google: names the error"  invalid_client "$(printf 'https://accounts.google.com/signin/oauth/error?authError=Cg5pbnZhbGlkX2NsaWVudBIfVGhlIE9BdXRoIGNsaWVudCB3YXMgbm90IGZvdW5kLiCRAw&x=1' | node google-client.mjs --error)"

U=https://$H/mcp
desk() { printf '%s' "$1" | node desktop-config.mjs "$2" "$U" 2>/dev/null | tr -d ' \n'; }
Q="\"qotion\":{\"command\":\"npx\",\"args\":[\"-y\",\"mcp-remote@0.17.4\",\"$U\"]}"
expect "desktop: empty file"            "{\"mcpServers\":{$Q}}"                             "$(desk '' add)"
expect "desktop: keeps other servers"   "{\"a\":1,\"mcpServers\":{\"x\":{\"command\":\"y\"},$Q}}" "$(desk '{"a":1,"mcpServers":{"x":{"command":"y"}}}' add)"
expect "desktop: remove keeps others"   '{"a":1,"mcpServers":{"x":{"command":"y"}}}'        "$(desk "{\"a\":1,\"mcpServers\":{\"x\":{\"command\":\"y\"},$Q}}" remove)"
expect "desktop: broken file refused"   ""                                                  "$(desk '{"a":' add)"

[ "$failed" -eq 0 ] && echo "all unit checks passed"
exit "$failed"

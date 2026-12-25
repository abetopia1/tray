#!/bin/bash
# Backup, restore, upgrade and rollback. tests/run.sh starts it.
PROJECT=qotiontest-data NET=10.213.49 PORTS="3180 3280"
. "$(dirname "$0")/common.sh"

google_client
quiet sh install.sh --no-wait || { bad "install" "$(cat "$ROOT/last.log")"; exit 1; }
PORT="$(env_value APP_PORT)"
make_page
docker rm -f "$DEV" >/dev/null

part "Backup"
sql "insert into jwks (id, public_key, private_key, created_at) values (gen_random_uuid(), 'old', 'old', now())" >/dev/null
docker exec "$APP" sh -c 'mkdir -p /app/.data/files/t && printf "an uploaded file" > /app/.data/files/t/upload.bin'
# launchd gives a job almost no environment and a short PATH.
env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin QOTION_HOME="$Q" QOTION_TEST_PROJECT="$PROJECT" QOTION_TEST_NET="$NET" \
  /bin/sh "$Q/bin/backup.sh" --nightly >"$ROOT/last.log" 2>&1 </dev/null; code=$?
is "the nightly job works in launchd's bare environment" 0 "$code"
[ "$code" -eq 0 ] || bad "output" "$(cat "$ROOT/last.log")"
sleep 1
for day in 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16; do mkdir "$Q/backups/qotion-202001$day-034000"; done
"$Q/qotion" backup >/dev/null 2>&1 </dev/null; code=$?
is "a backup works" 0 "$code"
BACKUP="$(sed -n 's/^ok //p' "$Q/backups/last-run")"
is "old ones go, 14 stay" 14 "$(find "$Q/backups" -maxdepth 1 -type d -name 'qotion-*' | wc -l)"
is "a copy is in iCloud" yes "$([ -s "$CLOUD/Qotion Backups/$BACKUP/db.dump" ] && echo yes)"
is "the iCloud copy holds no secrets" "" "$(find "$CLOUD" -name '*env*'; grep -rlF "$(env_value BETTER_AUTH_SECRET)" "$CLOUD")"
rm -rf "$Q"/backups/qotion-2020*
(cd "$Q" && docker compose stop db >/dev/null 2>&1)
sh "$Q/bin/backup.sh" --nightly >/dev/null 2>&1 </dev/null; code=$?
is "with the database down, the nightly backup reports failure" 1 "$code"
has "and raises a notification" "backup failed" "$(cat "$STUB_STATE/notifications.log" 2>/dev/null)"
has "and check says so" "FAIL" "$("$Q/qotion" check 2>&1 </dev/null)"
is "and leaves no half-made backup" "" "$(find "$Q/backups" -name '*.partial')"
"$Q/qotion" start >/dev/null 2>&1

part "Restore onto a new install"
cp -r "$CLOUD/Qotion Backups/$BACKUP" "$ROOT/from-icloud"
(cd "$Q" && docker compose down -v >/dev/null 2>&1)
mv "$Q" "$ROOT/old-install"
sh install.sh --no-wait >/dev/null 2>&1 </dev/null
is "the new install is empty" 0 "$(sql 'select count(*) from pages')"
cp -r "$ROOT/from-icloud" "$ROOT/damaged"; printf x >> "$ROOT/damaged/db.dump"
has "a damaged backup is refused" "is damaged" "$("$Q/qotion" restore "$ROOT/damaged" --yes 2>&1 </dev/null)"
has "without --yes it asks first" "stopped" "$(echo no | "$Q/qotion" restore "$ROOT/from-icloud" 2>&1)"
out="$("$Q/qotion" restore "$ROOT/from-icloud" --yes 2>&1 </dev/null)"; code=$?
is "restores from the iCloud copy" 0 "$code"
[ "$code" -eq 0 ] || bad "output" "$out"
has "the same page is there, through the same token" "$TEXT" "$(page_text "$WRITE")"
is "the uploaded file is there" "an uploaded file" "$(docker exec "$APP" cat /app/.data/files/t/upload.bin)"
is "new secrets: keys made with the old secret are cleared" 0 "$(sql 'select count(*) from jwks')"

part "Upgrade"
# A local registry and release folder stand in for GitHub. 0.0.2 is the same app; 0.0.3 never starts.
REG="$PROJECT-registry"
docker rm -f "$REG" >/dev/null 2>&1
docker run -d --name "$REG" -p 127.0.0.1:5055:5000 registry:2 >/dev/null
export QOTION_IMAGE_REPO=localhost:5055/qotion QOTION_RELEASES="file://$ROOT/releases"
for _ in $(seq 1 30); do curl -s -o /dev/null http://127.0.0.1:5055/v2/ && break; sleep 0.2; done
docker tag "$RELEASE_IMAGE" "$QOTION_IMAGE_REPO:0.0.2"
printf 'FROM %s\nCMD ["node", "-e", "process.exit(1)"]\n' "$RELEASE_IMAGE" | docker build -q -t "$QOTION_IMAGE_REPO:0.0.3" - >/dev/null 2>&1
for version in 0.0.2 0.0.3; do
  docker push -q "$QOTION_IMAGE_REPO:$version" >/dev/null 2>&1
  mkdir -p "$ROOT/releases/v$version"
  sed "s/qotion:0\\.0\\.1/qotion:$version/; s/TN_VERSION: 0\\.0\\.1/TN_VERSION: $version/" "$Q/compose.yaml" > "$ROOT/releases/v$version/compose.yaml"
  (cd "$ROOT/releases/v$version" && sha256sum compose.yaml > SHA256SUMS)
done
has "a release that does not exist is refused" "there is no release" "$("$Q/qotion" upgrade 9.9.9 2>&1 </dev/null)"
cp "$ROOT/releases/v0.0.2/compose.yaml" "$ROOT/good.yaml"; echo "# changed" >> "$ROOT/releases/v0.0.2/compose.yaml"
has "a changed release file is refused" "does not match its checksum" "$("$Q/qotion" upgrade 0.0.2 2>&1 </dev/null)"
cp "$ROOT/good.yaml" "$ROOT/releases/v0.0.2/compose.yaml"
quiet "$Q/qotion" upgrade 0.0.2; code=$?
is "upgrades to 0.0.2 and answers on its port" 0 "$code"
[ "$code" -eq 0 ] || bad "output" "$(cat "$ROOT/last.log")"
has "pinned by digest" "$QOTION_IMAGE_REPO:0.0.2@sha256:" "$(docker inspect --format '{{.Config.Image}}' "$APP")"
has "the page is still there" "$TEXT" "$(page_text "$WRITE")"
quiet "$Q/qotion" upgrade 0.0.3; code=$?
is "a release that does not start is reported" 1 "$code"
back="$(sed -n 's/.*Go back with: [^ ]* //p' "$ROOT/last.log")"
has "with the command that goes back" "restore qotion-" "$back"
# shellcheck disable=SC2086
quiet "$Q/qotion" $back --yes; code=$?
is "that command works" 0 "$code"
[ "$code" -eq 0 ] || bad "output" "$(cat "$ROOT/last.log")"
is "0.0.2 runs again" "0.0.2" "$(sed -n 's/^QOTION_VERSION=//p' "$Q/release.conf")"
has "with the page" "$TEXT" "$(page_text "$WRITE")"
docker rm -f "$REG" >/dev/null
result

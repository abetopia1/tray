#!/bin/sh
# Replace the current data with a backup.
#   restore.sh                 # list the backups
#   restore.sh latest
#   restore.sh <name or folder>
# Options: --yes   skip the question
#
# The current data is backed up first, so a restore can be undone with another restore.
set -eu
. "$(dirname "$0")/lib.sh"
need_install

YES=0
PICK=""
for arg in "$@"; do
  case "$arg" in
    --yes) YES=1 ;;
    -*) die "unknown option: $arg" ;;
    *) PICK="$arg" ;;
  esac
done

newest_first() { find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -name 'qotion-[0-9]*-[0-9]*' ! -name '*.partial' | sort -r; }

if [ -z "$PICK" ]; then
  say "Backups on this Mac, newest first:"
  newest_first | while IFS= read -r dir; do
    say "  $(basename "$dir")  $(du -sh "$dir" | awk '{print $1}')  Qotion $(key_get "$dir/release.conf" QOTION_VERSION)"
  done
  say "Restore one with: $CMD restore <name>"
  exit 0
fi

if [ "$PICK" = latest ]; then
  from="$(newest_first | head -n 1)"
elif [ -d "$PICK" ]; then
  from="$(cd "$PICK" && pwd)"
else
  from="$BACKUP_ROOT/$PICK"
fi
[ -n "$from" ] && [ -f "$from/db.dump" ] || die "no backup at '$PICK'. Run '$CMD restore' to list them."

while read -r sum file; do
  [ "$(sha256 "$from/$file")" = "$sum" ] || die "$file in this backup is damaged. Nothing was changed."
done < "$from/SHA256SUMS"

need_docker
if [ "$YES" -eq 0 ]; then
  say "This replaces everything in Qotion with $(basename "$from")."
  printf 'Type restore to go ahead: '
  read -r answer
  [ "$answer" = restore ] || die "stopped. Nothing was changed."
fi

step "Backing up the current data first"
go_back=""
if app_ready; then
  sh "$QOTION_HOME/bin/backup.sh"
  go_back="$(sed -n 's/^ok //p' "$BACKUP_ROOT/last-run")"
else
  dc up -d --wait db
  rescue="$BACKUP_ROOT/before-restore-$(date +%Y%m%d-%H%M%S).dump"
  ( umask 077; dc exec -T db pg_dump -U tn -Fc tn < /dev/null > "$rescue" )
  say "The app is not healthy, so only the database was saved, to $rescue"
fi

failed() {
  code=$?
  if [ "$code" -ne 0 ]; then
    say "The restore did not finish, so Qotion is not usable yet. Your backups are untouched."
    if [ -n "$go_back" ]; then say "To return to where you were: $CMD restore $go_back"; fi
  fi
}
trap failed EXIT

step "Restoring $(basename "$from")"
# The backup's own release comes back too, because an older Qotion cannot read a newer database.
cp "$from/compose.yaml" "$from/compose.override.yaml" "$from/release.conf" "$QOTION_HOME/"
dc up -d --wait db
dc rm -sf app >/dev/null 2>&1
dc exec -T db dropdb -U tn --if-exists --force tn < /dev/null
dc exec -T db createdb -U tn tn < /dev/null
dc exec -T db pg_restore -U tn -d tn --exit-on-error < "$from/db.dump"

new_secret=0
if [ "$(cat "$from/secret-fingerprint")" != "$(secret_fingerprint)" ]; then
  new_secret=1
  db_query 'delete from jwks; delete from session' >/dev/null
fi

dc run --rm -T --no-deps --entrypoint tar app xz -C /app/.data/files < "$from/files.tar.gz"
dc up -d --wait
app_ready || die "the app started but does not answer on port $(app_port)"
say "Qotion is running on the restored data"
if [ "$new_secret" -eq 1 ]; then
  say "This install has different secrets, so sign in again and reconnect Claude. API tokens still work."
fi

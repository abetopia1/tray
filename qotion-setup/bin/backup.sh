#!/bin/sh
# Back up the database and the uploaded files.
#   backup.sh                # back up now
#   backup.sh --nightly      # what the schedule runs; a failure raises a notification
#   backup.sh --schedule     # run every night at 03:40, or at the next wake
#   backup.sh --unschedule
#   backup.sh --first        # run the scheduled job once, if there is no backup yet
#
# Each backup is one folder in ~/qotion/backups. A copy without the secrets goes to iCloud Drive.
set -eu
. "$(dirname "$0")/lib.sh"

KEEP_DAYS=14
PLIST="$HOME/Library/LaunchAgents/$JOB_LABEL.plist"
STATUS_FILE="$BACKUP_ROOT/last-run"
CLOUD_ROOT="$HOME/Library/Mobile Documents/com~apple~CloudDocs"

unschedule() {
  if command -v launchctl >/dev/null 2>&1; then
    launchctl bootout "gui/$(id -u)/$JOB_LABEL" 2>/dev/null || true
  fi
  rm -f "$PLIST"
}

scheduled() { [ -f "$PLIST" ] && launchctl print "gui/$(id -u)/$JOB_LABEL" >/dev/null 2>&1; }

schedule() {
  if ! command -v launchctl >/dev/null 2>&1; then
    say "no launchd here, so nothing was scheduled"
    return
  fi
  mkdir -p "$(dirname "$PLIST")"
  new_plist="$(mktemp "${TMPDIR:-/tmp}/qotion.XXXXXX")"
  cat > "$new_plist" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$JOB_LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/bin/sh</string><string>$QOTION_HOME/bin/backup.sh</string><string>--nightly</string></array>
  <key>EnvironmentVariables</key>
  <dict><key>QOTION_HOME</key><string>$QOTION_HOME</string></dict>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>40</integer></dict>
  <key>StandardOutPath</key><string>$QOTION_HOME/logs/backup.log</string>
  <key>StandardErrorPath</key><string>$QOTION_HOME/logs/backup.log</string>
</dict>
</plist>
XML
  if scheduled && cmp -s "$new_plist" "$PLIST"; then
    rm -f "$new_plist"
    say "already scheduled"
    return
  fi
  unschedule
  mv "$new_plist" "$PLIST"
  chmod 644 "$PLIST"
  # launchd needs a moment after a job is removed before it accepts the same name again.
  tries=0
  until launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null; do
    tries=$((tries + 1))
    [ "$tries" -lt 10 ] || die "macOS did not accept the nightly backup job. Run install.sh again."
    sleep 1
  done
  say "every night at 03:40, or when the Mac next wakes"
}

# The first backup runs through launchd too, so macOS asks for iCloud Drive access while you are here.
first_run() {
  if [ -f "$STATUS_FILE" ]; then
    say "already done"
  elif command -v launchctl >/dev/null 2>&1; then
    launchctl kickstart "gui/$(id -u)/$JOB_LABEL"
    say "running now. If macOS asks about iCloud Drive, choose Allow."
  else
    run_backup
  fi
}

# cloud_dir prints the folder for the second copy, or nothing without iCloud Drive.
cloud_dir() {
  chosen="$(conf_get CLOUD_DIR)"
  if [ -n "$chosen" ]; then
    printf '%s\n' "$chosen"
  elif [ -d "$CLOUD_ROOT/Hermes Files" ]; then
    printf '%s\n' "$CLOUD_ROOT/Hermes Files/Qotion Backups"
  elif [ -d "$CLOUD_ROOT" ]; then
    printf '%s\n' "$CLOUD_ROOT/Qotion Backups"
  fi
}

cutoff() { date -v "-${KEEP_DAYS}d" +%Y%m%d 2>/dev/null || date -d "-$KEEP_DAYS days" +%Y%m%d; }

# prune DIR removes backups past the limit. The 14 newest always stay, however old they are.
prune() {
  oldest_kept="$(cutoff)"
  find "$1" -mindepth 1 -maxdepth 1 -type d -name 'qotion-[0-9]*-[0-9]*' | sort -r | tail -n "+$((KEEP_DAYS + 1))" |
    while IFS= read -r old; do
      day="$(basename "$old" | cut -d- -f2)"
      if [ "$day" -lt "$oldest_kept" ]; then rm -rf "$old"; fi
    done
}

finish() {
  code=$?
  if [ "$code" -ne 0 ]; then
    if [ -n "${work:-}" ]; then rm -rf "$work"; fi
    printf 'failed %s\n' "$(date +%Y%m%d-%H%M%S)" > "$STATUS_FILE"
    printf '%s backup FAILED\n' "$(date '+%Y-%m-%d %H:%M')" >&2
    if [ "$NIGHTLY" -eq 1 ]; then notify "Last night's backup failed. Run: $CMD check"; fi
  fi
}

copy_to_cloud() {
  cloud="$(cloud_dir)"
  if [ -z "$cloud" ]; then
    printf 'none\n' > "$BACKUP_ROOT/last-cloud"
    return
  fi
  name="$(basename "$1")"
  if mkdir -p "$cloud/$name.partial" 2>/dev/null &&
     cp "$1/db.dump" "$1/files.tar.gz" "$1/compose.yaml" "$1/compose.override.yaml" "$1/release.conf" \
        "$1/secret-fingerprint" "$1/SHA256SUMS" "$cloud/$name.partial/" &&
     mv "$cloud/$name.partial" "$cloud/$name"; then
    prune "$cloud"
    printf 'ok %s\n' "$name" > "$BACKUP_ROOT/last-cloud"
    say "copied to $cloud/$name"
  else
    printf 'failed %s\n' "$name" > "$BACKUP_ROOT/last-cloud"
    say "warning: the iCloud copy failed. The backup on this Mac is fine."
    say "         Allow it in System Settings > Privacy & Security > Files and Folders."
    if [ "$NIGHTLY" -eq 1 ]; then notify "The backup worked but the iCloud copy failed. Run: $CMD check"; fi
  fi
}

run_backup() {
  need_install
  umask 077
  mkdir -p "$BACKUP_ROOT"
  trap finish EXIT
  # A Mac that just woke needs a moment before Docker answers.
  need_docker 180

  name="qotion-$(date +%Y%m%d-%H%M%S)"
  work="$BACKUP_ROOT/$name.partial"
  mkdir "$work"

  # The database goes first, so every file it mentions is already in the archive that follows.
  dc exec -T db pg_dump -U tn -Fc tn < /dev/null > "$work/db.dump"
  dc exec -T db pg_restore --list < "$work/db.dump" > /dev/null
  dc exec -T app tar cz -C /app/.data/files . < /dev/null > "$work/files.tar.gz"
  gzip -t "$work/files.tar.gz"

  cp "$QOTION_HOME/compose.yaml" "$QOTION_HOME/compose.override.yaml" "$QOTION_HOME/release.conf" "$work/"
  cp "$ENV_FILE" "$work/env"
  secret_fingerprint > "$work/secret-fingerprint"
  ( cd "$work" && for f in db.dump files.tar.gz compose.yaml compose.override.yaml release.conf; do
      printf '%s  %s\n' "$(sha256 "$f")" "$f"
    done > SHA256SUMS )

  mv "$work" "$BACKUP_ROOT/$name"
  work=""
  printf 'ok %s\n' "$name" > "$STATUS_FILE"
  prune "$BACKUP_ROOT"
  say "$(date '+%Y-%m-%d %H:%M') backed up to $BACKUP_ROOT/$name ($(du -sh "$BACKUP_ROOT/$name" | awk '{print $1}'))"
  copy_to_cloud "$BACKUP_ROOT/$name"
}

NIGHTLY=0
case "${1:-}" in
  --schedule) schedule ;;
  --unschedule) unschedule ;;
  --first) first_run ;;
  --nightly) NIGHTLY=1; run_backup ;;
  "") run_backup ;;
  *) die "unknown option: $1" ;;
esac

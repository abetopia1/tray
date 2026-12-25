#!/bin/sh
# Move to a newer Qotion release.
#   upgrade.sh 0.0.2
# It backs up first. If the new version does not start, it prints the one command that goes back.
set -eu
. "$(dirname "$0")/lib.sh"
need_install

NEW="${1:-}"
NEW="${NEW#v}"
OLD="$(key_get "$QOTION_HOME/release.conf" QOTION_VERSION)"
case "$NEW" in
  "") die "usage: $CMD upgrade <version>. You run $OLD. Releases: https://github.com/fastestdevalive/qotion/releases" ;;
  *[!0-9A-Za-z.-]*) die "'$NEW' is not a version" ;;
  "$OLD") say "already on $OLD"; exit 0 ;;
esac
need_docker

step "Release $NEW"
work="$(mktemp -d "${TMPDIR:-/tmp}/qotion.XXXXXX")"
trap 'rm -rf "$work"' EXIT
curl -fsSL -o "$work/compose.yaml" "$RELEASES/v$NEW/compose.yaml" || die "there is no release $NEW"
curl -fsSL -o "$work/SHA256SUMS" "$RELEASES/v$NEW/SHA256SUMS" || die "release $NEW has no checksums"
sum="$(awk '$2 == "compose.yaml" {print $1}' "$work/SHA256SUMS")"
[ -n "$sum" ] && [ "$(sha256 "$work/compose.yaml")" = "$sum" ] || die "compose.yaml does not match its checksum. Nothing was changed."
tag="$IMAGE_REPO:$NEW"
docker pull -q "$tag" >/dev/null || die "could not download $tag. Nothing was changed."
digest="$(docker image inspect "$tag" --format '{{index .RepoDigests 0}}' | sed 's/.*@//')"
case "$digest" in sha256:*) ;; *) die "could not read the image digest. Nothing was changed." ;; esac
say "$tag@$digest"

step "Backup"
sh "$QOTION_HOME/bin/backup.sh"
back="$(sed -n 's/^ok //p' "$BACKUP_ROOT/last-run")"

step "Upgrade from $OLD to $NEW"
cp "$work/compose.yaml" "$QOTION_HOME/compose.yaml"
key_set "$QOTION_HOME/release.conf" QOTION_VERSION "$NEW"
key_set "$QOTION_HOME/release.conf" QOTION_IMAGE "$tag@$digest"
key_set "$QOTION_HOME/release.conf" QOTION_COMPOSE_SHA256 "$sum"
write_pin "$tag@$digest"
if dc up -d --wait && app_ready; then
  say "Qotion $NEW is running. Run: $CMD check"
  say "To go back: $CMD restore $back"
else
  say "Qotion $NEW did not start. Go back with: $CMD restore $back"
  exit 1
fi

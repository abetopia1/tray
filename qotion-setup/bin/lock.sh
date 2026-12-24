#!/bin/sh
# Close sign-ups. People you invite inside Qotion can still join.
#   lock.sh          # lock now
#   lock.sh --wait   # wait up to 15 minutes for the first Google sign-in, then lock
set -eu
. "$(dirname "$0")/lib.sh"
need_install
need_docker

google_users() { db_query "select count(distinct user_id) from account where provider_id = 'google'"; }

if [ "${1:-}" = --wait ]; then
  waited=0
  while [ "$(google_users)" = 0 ]; do
    if [ "$waited" -ge 900 ]; then
      say "No sign-in yet, so sign-ups are still open. After you sign in, run: $CMD lock"
      exit 0
    fi
    sleep 5
    waited=$((waited + 5))
  done
fi

[ "$(google_users)" != 0 ] || die "nobody has signed in yet. Locking now would lock you out too."

env_set SIGNUP_MODE invite-only
dc up -d --wait
[ "$(dc exec -T app printenv SIGNUP_MODE < /dev/null)" = invite-only ] || die "the running app did not pick up the lock"
say "Sign-ups are locked. Accounts that exist:"
db_query 'select email from "user" order by created_at' | sed 's/^/  /'

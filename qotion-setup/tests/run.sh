#!/bin/bash
# Every test, side by side. Needs Linux, Docker, jq, Node and openssl. About a minute.
#   QOTION_TEST_IMAGE=qotion-local:0.0.1 QOTION_SRC_IMAGE=qotion-src:0.0.1 tests/run.sh
# The first image is the release to install. The second is the source tree, used only for test sign-in.
# Everything lives in temporary folders and its own Docker projects, so a real install is never touched.
set -u
cd "$(dirname "$0")" || exit 1
logs="$(mktemp -d)"
names="unit e2e-use e2e-data"
for name in $names; do
  ( bash "./$name.sh" > "$logs/$name.log" 2>&1; echo $? > "$logs/$name.code" ) &
done
wait
code=0
for name in $names; do
  printf '\n===== %s\n' "$name"
  cat "$logs/$name.log"
  [ "$(cat "$logs/$name.code")" = 0 ] || code=1
done
rm -rf "$logs"
exit "$code"

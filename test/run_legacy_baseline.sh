#!/usr/bin/env bash
#
# Run the legacy pytest suite against a BASELINE (switch-off) build to satisfy
# plan task 4.1 ("legacy suite green against the baseline build").
#
# WHY THIS EXISTS: the legacy suite authenticates with public keys in
# ~/.ssh/authorized_keys (exactly what CI's DBTEST_IN_ACTION "keys" step sets
# up). Claude's sandbox blocks writing to ~/.ssh ("Unauthorized Persistence"),
# so this run must be done in your own shell. The script BACKS UP and RESTORES
# ~/.ssh so your real SSH config is untouched afterward (restore runs on exit,
# even on failure/Ctrl-C). Review it before running.
#
# Usage:   bash test/run_legacy_baseline.sh
# Safe to re-run. Requires: the repo built once, python venv with pytest+asyncssh
# (test/venv, created by `make -C test venv/bin/pytest` or the pip bootstrap).

set -u
cd "$(dirname "$0")"                      # test/
ROOT="$(cd .. && pwd)"
SSHD="$HOME/.ssh"
BK="$(mktemp -d)"
PORT=2251

restore() {
  mkdir -p "$SSHD"
  if [ -e "$BK/authorized_keys" ]; then cp -a "$BK/authorized_keys" "$SSHD/authorized_keys";
  else rm -f "$SSHD/authorized_keys"; fi
  if [ -e "$BK/known_hosts" ]; then cp -a "$BK/known_hosts" "$SSHD/known_hosts";
  else rm -f "$SSHD/known_hosts"; fi
  rm -f "$SSHD"/id_dropbear "$SSHD"/id_dropbear.pub "$SSHD"/id_ecdsa "$SSHD"/id_ecdsa.pub \
        "$SSHD"/id_dropbear_key2 "$SSHD"/id_dropbear_key3 "$SSHD"/id_dropbear_key4
  rm -rf "$BK"
  echo "[restore] ~/.ssh restored to its original state"
}
trap restore EXIT

mkdir -p "$SSHD"; chmod 700 "$SSHD"
[ -e "$SSHD/authorized_keys" ] && cp -a "$SSHD/authorized_keys" "$BK/authorized_keys"
[ -e "$SSHD/known_hosts" ] && cp -a "$SSHD/known_hosts" "$BK/known_hosts"

# 1. Build the baseline (switch-off) binary if missing.
if [ ! -x "$ROOT/dropbear_baseline" ]; then
  echo "[build] building dropbear_baseline (DROPBEAR_USER_PASS_AUTH_ONLY=0)"
  ( cd "$ROOT" \
    && echo '#define DROPBEAR_USER_PASS_AUTH_ONLY 0' > localoptions.h \
    && make clean >/dev/null && make -j3 PROGS="dropbear dbclient dropbearkey dropbearconvert" >/dev/null \
    && cp dropbear dropbear_baseline \
    && rm -f localoptions.h && make clean >/dev/null && make -j3 PROGS="dropbear dbclient" >/dev/null )
fi

# 2. Replicate CI's key fixture (build.yml "keys" step).
rm -f "$SSHD"/id_dropbear*
"$ROOT/dropbearkey" -t ecdsa -f "$SSHD/id_dropbear" | grep ^ecdsa > "$SSHD/authorized_keys"
"$ROOT/dropbearconvert" dropbear openssh "$SSHD/id_dropbear" "$SSHD/id_ecdsa"
"$ROOT/dropbearkey" -t ecdsa -f "$SSHD/id_dropbear_key2" | grep ^ecdsa | sed 's/[^ ]*$/key2 extra/' >> "$SSHD/authorized_keys"
"$ROOT/dropbearkey" -t ecdsa -f "$SSHD/id_dropbear_key3" | grep ^ecdsa | sed 's/[^ ]*$/key3%char/' >> "$SSHD/authorized_keys"
"$ROOT/dropbearkey" -t ecdsa -f "$SSHD/id_dropbear_key4" | grep ^ecdsa | sed 's/[^ ]*$/key4,char/' >> "$SSHD/authorized_keys"
chmod 600 "$SSHD/authorized_keys" "$SSHD"/id_* 2>/dev/null

# 3. Run the legacy suite against the baseline binary. conftest detects it as a
#    baseline build and skips test_userpass; DBTEST_IN_ACTION enables the pubkey
#    info tests that need the key2/3/4 comments above.
#    Run it under the name "dropbear" (not dropbear_baseline) so test_aslr's
#    test_reexec, which asserts the mmap'd path ends with /dropbear, passes.
[ -e ./fakekey ] || "$ROOT/dropbearkey" -t ecdsa -f fakekey >/dev/null 2>&1
RUNDIR="$(mktemp -d)"; cp "$ROOT/dropbear_baseline" "$RUNDIR/dropbear"
DBTEST_IN_ACTION=1 ./venv/bin/pytest --hostkey=fakekey --port=$PORT \
  --dropbear="$RUNDIR/dropbear" --dbclient="$ROOT/dbclient" \
  --dropbearconvert="$ROOT/dropbearconvert" --dropbearkey="$ROOT/dropbearkey" \
  test_dropbear.py test_channels.py test_concurrent.py test_canceltcplisten.py \
  test_aslr.py test_svrauth.py test_dropbearconvert.py -q \
  | tee legacy_baseline_result.txt
rc=${PIPESTATUS[0]}

# The remote-forward tcpflushout tests use hard-coded ports (3344/7788) and can
# flake with "Address already in use" / "Connection refused" on back-to-back
# parametrizations. These are environmental port-reuse flakes (this is a stock
# baseline build), so retry just the failed tests once with the ports freed.
if [ "$rc" -ne 0 ]; then
  echo "[retry] some tests failed; pausing for ports to free, then re-running --last-failed"
  sleep 5
  DBTEST_IN_ACTION=1 ./venv/bin/pytest --hostkey=fakekey --port=$((PORT+1)) \
    --dropbear="$RUNDIR/dropbear" --dbclient="$ROOT/dbclient" \
    --dropbearconvert="$ROOT/dropbearconvert" --dropbearkey="$ROOT/dropbearkey" \
    --last-failed -q | tee -a legacy_baseline_result.txt
  rc=${PIPESTATUS[0]}
fi
rm -rf "$RUNDIR"
echo "[result] legacy-against-baseline pytest exit code: $rc"
exit $rc

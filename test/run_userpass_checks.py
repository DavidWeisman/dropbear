#!/usr/bin/env python3
"""
Standalone (no-pytest) runner for the user/password-only feature checks.

Mirrors test_userpass.py but needs only the stdlib + OpenSSH client, so it runs
in minimal environments (CI images without pytest/asyncssh). Launches a feature
dropbear, exercises the credential/lockdown/identity matrix, prints a PASS/FAIL
table, and exits non-zero if anything failed.

Usage:
    python3 run_userpass_checks.py \
        [--dropbear ../dropbear] [--hostkey fakekey] \
        [--user bob] [--password 'Password1!'] \
        [--shell /bin/bash] [--home /tmp] [--port 22789] \
        [--dropbear-baked ./dropbear_baked]
"""

import argparse
import os
import subprocess
import sys
import tempfile

from userpass_driver import LOCALADDR, ssh_password, spawn_server

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s%s" % ("PASS" if cond else "FAIL", name,
                         (" -- " + detail) if detail and not cond else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dropbear", default="../dropbear")
    ap.add_argument("--hostkey", default="fakekey")
    ap.add_argument("--user", default="bob")
    ap.add_argument("--password", default="Password1!")
    ap.add_argument("--shell", default="/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh")
    ap.add_argument("--home", default="/tmp")
    ap.add_argument("--port", type=int, default=22789)
    ap.add_argument("--dropbear-baked", dest="baked", default="./dropbear_baked")
    a = ap.parse_args()

    port = a.port
    srv = spawn_server(a.dropbear, [
        "-p", LOCALADDR + ":" + str(port),
        "-r", a.hostkey, "-F", "-E",
        "-U", a.user, "-Z", a.password, "-S", a.shell, "-H", a.home,
    ])
    try:
        # 4.3 login matrix
        st, out = ssh_password(LOCALADDR, port, a.user, a.password, "echo hello_ok")
        check("login: correct user+password", st == 0 and "hello_ok" in out, out)

        st, _ = ssh_password(LOCALADDR, port, a.user, "wrong-pw", "true")
        check("login: wrong password rejected", st != 0)

        st, _ = ssh_password(LOCALADDR, port, "not-" + a.user, a.password, "true")
        check("login: wrong username rejected", st != 0)

        # 4.4 pubkey refused
        st, _ = ssh_password(LOCALADDR, port, a.user, None, "true",
                             extra_opts=["-o", "PreferredAuthentications=publickey",
                                         "-o", "PasswordAuthentication=no",
                                         "-o", "BatchMode=yes"])
        check("lockdown: pubkey-only refused", st != 0)

        # 4.5 session identity, no-pty and pty
        for want_pty in (False, True):
            st, out = ssh_password(LOCALADDR, port, a.user, a.password,
                                   "id -u; echo SHELLIS=$SHELL; echo HOMEIS=$HOME",
                                   want_pty=want_pty)
            ok = (st == 0 and str(os.getuid()) in out
                  and ("SHELLIS=" + a.shell) in out
                  and ("HOMEIS=" + a.home) in out)
            check("session identity (pty=%s)" % want_pty, ok, out)
    finally:
        srv.terminate()

    # ephemeral host key: server starts + authenticates with NO -r, and the host
    # key is stable across reconnects to the same running server (re-exec bug guard)
    srv2 = spawn_server(a.dropbear, [
        "-p", LOCALADDR + ":" + str(port + 4), "-F", "-E",   # no -r
        "-U", a.user, "-Z", a.password,
    ])
    try:
        st, out = ssh_password(LOCALADDR, port + 4, a.user, a.password, "echo ephem_ok")
        check("ephemeral host key: starts + login with no -r", st == 0 and "ephem_ok" in out, out)
        kh = tempfile.mktemp(prefix="dbkh_")
        try:
            s1, _ = ssh_password(LOCALADDR, port + 4, a.user, a.password, "echo c1",
                                 known_hosts=kh, strict="accept-new")
            s2, o2 = ssh_password(LOCALADDR, port + 4, a.user, a.password, "echo c2",
                                  known_hosts=kh, strict="yes")
            check("ephemeral host key: stable across reconnect",
                  s1 == 0 and s2 == 0 and "c2" in o2 and "IDENTIFICATION HAS CHANGED" not in o2, o2)
        finally:
            try:
                os.remove(kh)
            except OSError:
                pass
    finally:
        srv2.terminate()

    # 4.4 -s removed
    r = subprocess.run(a.dropbear.split() + ["-s", "-F", "-E", "-p", LOCALADDR + ":22790"],
                       stderr=subprocess.PIPE, text=True, timeout=10)
    check("lockdown: -s flag removed",
          r.returncode != 0 and "Invalid option -s" in r.stderr, r.stderr)

    # 4.4 startup refusal (only meaningful if binary has empty defaults)
    r = subprocess.run(a.dropbear.split() + ["-r", a.hostkey, "-F", "-E",
                                             "-p", LOCALADDR + ":22791"],
                       stderr=subprocess.PIPE, text=True, timeout=10)
    check("startup: refuses with no credential",
          r.returncode != 0 and "No login credentials" in r.stderr
          and "-U" in r.stderr and "-Z" in r.stderr, r.stderr)

    # 4.6 baked + CLI override (optional)
    if a.baked and os.path.exists(a.baked.split()[0]):
        p = spawn_server(a.baked, ["-r", a.hostkey, "-F", "-E",
                                   "-p", LOCALADDR + ":22792"])
        try:
            st, out = ssh_password(LOCALADDR, 22792, "bob", "Password1!", "echo baked_ok")
            check("baked credential logs in", st == 0 and "baked_ok" in out, out)
        finally:
            p.terminate()
        p = spawn_server(a.baked, ["-r", a.hostkey, "-F", "-E",
                                   "-p", LOCALADDR + ":22793", "-U", "alice", "-Z", "other"])
        try:
            st, out = ssh_password(LOCALADDR, 22793, "alice", "other", "echo cli_ok")
            check("CLI override: new cred works", st == 0 and "cli_ok" in out, out)
            st2, _ = ssh_password(LOCALADDR, 22793, "bob", "Password1!", "true")
            check("CLI override: baked cred rejected", st2 != 0)
        finally:
            p.terminate()
    else:
        print("(skipping baked-credential checks; %s not found)" % a.baked)

    # summary
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print("\n==== user/password-only checks: %d/%d passed ====" % (passed, total))
    for name, ok, _ in RESULTS:
        print("  %-40s %s" % (name, "PASS" if ok else "FAIL"))
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()

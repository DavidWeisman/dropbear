"""
Pytest suite for the user/password-only authentication fork
(DROPBEAR_USER_PASS_AUTH_ONLY). Targets a *feature build* of dropbear (master
switch on -- the default in this fork): authenticates only against a single
fixed username+password, offers no public-key auth, and refuses to start
without a credential.

The password-login driver lives in userpass_driver.py (stdlib + OpenSSH client
over a pty), so the same checks can also run without pytest via
run_userpass_checks.py. Credential/identity values come from conftest options
(--userpass-user/-pass/-shell/-home).

Milestone 4 of plans/user-pass-auth-only.plan.md.
"""

import os
import subprocess

import pytest

from userpass_driver import LOCALADDR, ssh_password, spawn_server


def _creds(request):
    opt = request.config.option
    return {
        "user": opt.userpass_user,
        "password": opt.userpass_pass,
        "shell": opt.userpass_shell,
        "home": opt.userpass_home,
        "port": opt.userpass_port,
    }


@pytest.fixture(scope="module")
def userpass_dropbear(request):
    """A feature dropbear configured with the fixed credential from options."""
    if request.config.option.remote:
        pytest.skip("userpass tests run against a local feature build")
    opt = request.config.option
    c = _creds(request)
    p = spawn_server(opt.dropbear, [
        "-p", LOCALADDR + ":" + str(c["port"]),
        "-r", opt.hostkey, "-F", "-E",
        "-U", c["user"], "-Z", c["password"],
        "-S", c["shell"], "-H", c["home"],
    ])
    yield c
    p.terminate()
    for l in (l.rstrip() for l in p.stderr):
        print("server:", l)
        assert "Aiee, segfault" not in l


# 4.2 fixture sanity --------------------------------------------------------

def test_userpass_connect_smoke(userpass_dropbear):
    c = userpass_dropbear
    status, _ = ssh_password(LOCALADDR, c["port"], c["user"], c["password"], "true")
    assert status == 0


# ephemeral in-memory host key: server starts and authenticates with NO -r
# (no host key file / dropbearkey / /etc/dropbear setup)
def test_ephemeral_hostkey_no_keyfile(request):
    if request.config.option.remote:
        pytest.skip("local feature build only")
    opt = request.config.option
    port = str(int(opt.userpass_port) + 10)
    p = spawn_server(opt.dropbear, [
        "-p", LOCALADDR + ":" + port, "-F", "-E",   # note: no -r
        "-U", opt.userpass_user, "-Z", opt.userpass_pass,
    ])
    try:
        status, out = ssh_password(LOCALADDR, port, opt.userpass_user,
                                   opt.userpass_pass, "echo ephem_ok")
        assert status == 0 and "ephem_ok" in out, out
    finally:
        p.terminate()


# ephemeral host key is STABLE across reconnects to the same running server:
# connect, disconnect, reconnect -- the host key must not change (regression
# guard for the re-exec-regenerates-key bug).
def test_ephemeral_hostkey_stable_across_reconnect(request, tmp_path):
    if request.config.option.remote:
        pytest.skip("local feature build only")
    opt = request.config.option
    port = str(int(opt.userpass_port) + 11)
    kh = str(tmp_path / "known_hosts")
    p = spawn_server(opt.dropbear, [
        "-p", LOCALADDR + ":" + port, "-F", "-E",   # no -r: ephemeral key
        "-U", opt.userpass_user, "-Z", opt.userpass_pass,
    ])
    try:
        # connect #1: record the server's host key, then disconnect
        s1, o1 = ssh_password(LOCALADDR, port, opt.userpass_user, opt.userpass_pass,
                              "echo first", known_hosts=kh, strict="accept-new")
        assert s1 == 0 and "first" in o1, o1
        # connect #2 to the SAME running server, strictly verifying the stored key
        s2, o2 = ssh_password(LOCALADDR, port, opt.userpass_user, opt.userpass_pass,
                              "echo second", known_hosts=kh, strict="yes")
        assert s2 == 0 and "second" in o2, o2
        assert "IDENTIFICATION HAS CHANGED" not in o2, o2
    finally:
        p.terminate()


# 4.3 login success / failure matrix ----------------------------------------

def test_login_correct_credentials(userpass_dropbear):
    c = userpass_dropbear
    status, out = ssh_password(LOCALADDR, c["port"], c["user"], c["password"],
                               "echo hello_from_session")
    assert status == 0
    assert "hello_from_session" in out


def test_login_wrong_password(userpass_dropbear):
    c = userpass_dropbear
    status, out = ssh_password(LOCALADDR, c["port"], c["user"], "not-the-password",
                               "true")
    assert status != 0
    assert "hello" not in out


def test_login_wrong_username(userpass_dropbear):
    c = userpass_dropbear
    status, _ = ssh_password(LOCALADDR, c["port"], "not-" + c["user"], c["password"],
                             "true")
    assert status != 0


# 4.4 lockdown: pubkey refused, -s gone, startup refusal --------------------

def test_pubkey_rejected(userpass_dropbear):
    """Forcing public-key auth only must fail: the server offers no pubkey method."""
    c = userpass_dropbear
    status, _ = ssh_password(
        LOCALADDR, c["port"], c["user"], None, "true",
        extra_opts=["-o", "PreferredAuthentications=publickey",
                    "-o", "PasswordAuthentication=no",
                    "-o", "BatchMode=yes"],
    )
    assert status != 0


def test_dash_s_flag_removed(request):
    """-s (disable password) must no longer exist under the master switch."""
    opt = request.config.option
    args = opt.dropbear.split() + ["-s", "-F", "-E", "-p", LOCALADDR + ":22790"]
    r = subprocess.run(args, stderr=subprocess.PIPE, text=True, timeout=10)
    assert r.returncode != 0
    assert "Invalid option -s" in r.stderr


def test_startup_refuses_without_credential(request):
    """Feature binary with empty compile-time defaults and no -U/-Z must refuse."""
    opt = request.config.option
    if opt.userpass_baked_in:
        pytest.skip("binary has a baked-in credential; no-credential start would succeed")
    args = opt.dropbear.split() + [
        "-r", opt.hostkey, "-F", "-E", "-p", LOCALADDR + ":22791",
    ]
    r = subprocess.run(args, stderr=subprocess.PIPE, text=True, timeout=10)
    assert r.returncode != 0
    assert "No login credentials" in r.stderr
    assert "-U" in r.stderr and "-Z" in r.stderr


# 4.5 session identity: uid, shell, home ------------------------------------

@pytest.mark.parametrize("want_pty", [False, True])
def test_session_identity(userpass_dropbear, want_pty):
    c = userpass_dropbear
    cmd = 'id -u; echo SHELLIS=$SHELL; echo HOMEIS=$HOME'
    status, out = ssh_password(LOCALADDR, c["port"], c["user"], c["password"],
                               cmd, want_pty=want_pty)
    assert status == 0, out
    assert str(os.getuid()) in out, out          # runs as the dropbear process uid
    assert ("SHELLIS=" + c["shell"]) in out, out  # -S honored
    assert ("HOMEIS=" + c["home"]) in out, out    # -H honored


# 4.6 compile-time bake + CLI override --------------------------------------

def test_baked_credential_login(request):
    opt = request.config.option
    if not opt.dropbear_baked:
        pytest.skip("--dropbear-baked not provided")
    p = spawn_server(opt.dropbear_baked, [
        "-r", opt.hostkey, "-F", "-E", "-p", LOCALADDR + ":22792",
    ])
    try:
        status, out = ssh_password(LOCALADDR, 22792, "bob", "Password1!", "echo baked_ok")
        assert status == 0 and "baked_ok" in out, out
    finally:
        p.terminate()


def test_cli_overrides_baked_credential(request):
    opt = request.config.option
    if not opt.dropbear_baked:
        pytest.skip("--dropbear-baked not provided")
    p = spawn_server(opt.dropbear_baked, [
        "-r", opt.hostkey, "-F", "-E", "-p", LOCALADDR + ":22793",
        "-U", "alice", "-Z", "other",
    ])
    try:
        status, out = ssh_password(LOCALADDR, 22793, "alice", "other", "echo cli_ok")
        assert status == 0 and "cli_ok" in out, out
        status2, _ = ssh_password(LOCALADDR, 22793, "bob", "Password1!", "true")
        assert status2 != 0
    finally:
        p.terminate()

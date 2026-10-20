import os
import subprocess

import pytest


def _is_feature_build(dropbear):
    """True if the --dropbear binary was built with DROPBEAR_USER_PASS_AUTH_ONLY
    (detected via the -U flag in its help output). Used to keep the legacy suite
    and the user/password-only suite from running against the wrong binary."""
    try:
        r = subprocess.run(dropbear.split() + ["-h"], stderr=subprocess.PIPE,
                           stdout=subprocess.PIPE, text=True, timeout=10)
        return "-U user" in (r.stderr + r.stdout)
    except Exception:
        return False


def pytest_addoption(parser):
    parser.addoption("--port", type=str, help="default is 2244 local, 22 remote")
    parser.addoption("--dbclient", type=str, default="../dbclient")
    parser.addoption("--dropbear", type=str, default="../dropbear")
    parser.addoption("--dropbearconvert", type=str, default="../dropbearconvert")
    parser.addoption("--dropbearkey", type=str, default="../dropbearkey")
    parser.addoption("--hostkey", type=str, help="required unless --remote")
    parser.addoption("--remote", type=str, help="remote host")
    parser.addoption("--user", type=str, help="optional username")
    parser.addoption("--ssh-keygen", type=str, default="ssh-keygen")

    # user/password-only feature (test_userpass.py)
    parser.addoption("--userpass-user", type=str, default="bob",
                     help="fixed login username for the feature build")
    parser.addoption("--userpass-pass", type=str, default="Password1!",
                     help="fixed login password for the feature build")
    parser.addoption("--userpass-shell", type=str, default=None,
                     help="session shell (-S); default: /bin/bash if present else /bin/sh")
    parser.addoption("--userpass-home", type=str, default="/tmp",
                     help="session home dir (-H)")
    parser.addoption("--userpass-port", type=str, default="22789",
                     help="port for the feature-build server fixture")
    parser.addoption("--userpass-baked-in", action="store_true", default=False,
                     help="the --dropbear binary already has a compiled-in credential")
    parser.addoption("--dropbear-baked", type=str, default=None,
                     help="path to a dropbear built with a baked-in bob/Password1! credential")

def pytest_configure(config):
    opt = config.option
    if not opt.hostkey and not opt.remote:
        raise Exception("--hostkey must be given")
    if not opt.port:
        if opt.remote:
            opt.port = "22"
        else:
            opt.port = "2244"
    if not opt.userpass_shell:
        opt.userpass_shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"

    # Record the build type so the two suites can be kept mutually exclusive.
    config._dropbear_feature_build = (
        False if opt.remote else _is_feature_build(opt.dropbear)
    )


def pytest_collection_modifyitems(config, items):
    """Reconcile the legacy suite with the default-on master switch.

    A DROPBEAR_USER_PASS_AUTH_ONLY build has no pubkey/system auth, so the
    legacy tests can't pass against it; conversely the user/password-only tests
    need a feature build. Rather than fail silently, skip whichever suite does
    not match the binary under test. Nothing is skipped for --remote."""
    if config.option.remote:
        return
    feature = getattr(config, "_dropbear_feature_build", False)
    skip_legacy = pytest.mark.skip(
        reason="legacy suite needs a baseline build (DROPBEAR_USER_PASS_AUTH_ONLY=0); "
               "this --dropbear is a feature build")
    skip_feature = pytest.mark.skip(
        reason="user/password-only suite needs a feature build "
               "(DROPBEAR_USER_PASS_AUTH_ONLY=1); this --dropbear is a baseline build")
    for item in items:
        is_userpass = "test_userpass" in str(item.fspath)
        if feature and not is_userpass:
            item.add_marker(skip_legacy)
        elif not feature and is_userpass:
            item.add_marker(skip_feature)


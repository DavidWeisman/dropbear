"""
Stdlib-only helpers for exercising the user/password-only dropbear build.

Kept free of any pytest import so it can be used both by the pytest suite
(test_userpass.py) and by the standalone runner (run_userpass_checks.py), which
matters in environments without pytest/asyncssh. Password logins are driven by
the real OpenSSH client over a pty (expect-style), using only the stdlib plus
/usr/bin/ssh.
"""

import os
import pty
import select
import subprocess
import time

LOCALADDR = "127.0.5.5"
SSH = "ssh"
AUTH_TIMEOUT = 20


def ssh_password(host, port, user, password, command,
                 want_pty=False, extra_opts=None, timeout=AUTH_TIMEOUT,
                 known_hosts=None, strict="accept-new"):
    """Run `ssh user@host command`, feeding `password` to the prompt via a pty.

    Returns (exit_status, output_text). exit_status is the ssh client's exit
    code (0 = success; non-zero, usually 255 = connection/auth failure).
    `password` may be None for tests that must not supply one (forced-pubkey).

    By default the host key check is off (throwaway `/dev/null` known_hosts).
    Pass `known_hosts=<path>` to use a persistent file and `strict` to control
    StrictHostKeyChecking (e.g. "accept-new" then "yes") so a test can verify
    the host key is stable across reconnects."""
    if known_hosts is not None:
        hostkey_opts = [
            "-o", "StrictHostKeyChecking=" + strict,
            "-o", "UserKnownHostsFile=" + known_hosts,
            "-o", "GlobalKnownHostsFile=/dev/null",
        ]
    else:
        hostkey_opts = [
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "GlobalKnownHostsFile=/dev/null",
        ]
    args = [
        SSH,
        "-p", str(port),
    ] + hostkey_opts + [
        "-o", "NumberOfPasswordPrompts=1",
        "-o", "ConnectTimeout=10",
    ]
    if want_pty:
        args += ["-tt"]
    if extra_opts:
        args += extra_opts
    args += ["%s@%s" % (user, host), command]
    print("ssh args:", args)

    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvp(SSH, args)
        except Exception:
            os._exit(127)

    out = bytearray()
    sent_password = False
    deadline = time.time() + timeout
    while True:
        remaining = deadline - time.time()
        if remaining <= 0:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
            break
        r, _, _ = select.select([fd], [], [], min(remaining, 1.0))
        if fd in r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break  # EIO => pty slave closed (child exited)
            if not chunk:
                break
            out += chunk
            if (not sent_password and password is not None
                    and b"password:" in bytes(out).lower()):
                os.write(fd, password.encode() + b"\n")
                sent_password = True
    _, status = os.waitpid(pid, 0)
    exit_status = os.waitstatus_to_exitcode(status)
    text = out.decode(errors="replace")
    print("ssh exit=%s output=%r" % (exit_status, text))
    return exit_status, text


def spawn_server(binary, args, ready="Not backgrounding"):
    """Launch dropbear and block until it prints `ready`. Returns the Popen."""
    full = binary.split() + args
    print("server args:", full)
    p = subprocess.Popen(full, stderr=subprocess.PIPE, text=True)
    for line in p.stderr:
        print("server:", line.rstrip())
        if ready in line:
            break
        assert p.poll() is None, "server exited before listening"
    return p

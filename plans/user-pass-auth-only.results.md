# User/Password-Only Auth — Manual E2E Verification Results

Milestone 5 of [`user-pass-auth-only.plan.md`](./user-pass-auth-only.plan.md).
Claude drove the real OpenSSH client against feature builds of this fork on an
isolated loopback address (`127.0.5.5`). Date: 2026-10-19.

**Verdict: GO.** Every scenario below passed. The feature works end to end:
the server authenticates only against the configured user+password, the login
name need not be a host account, sessions run as dropbear's own uid with the
configured shell/home, public-key auth and `-s` are gone, and the server
refuses to start without a credential. CLI credentials override compile-time
baked ones.

## Environment / how it was driven
- Binaries: `./dropbear` (feature build, empty compile-time credential),
  `./dropbear_baked` (feature build with `DROPBEAR_FIXED_USER="bob"`,
  `DROPBEAR_FIXED_PASSWORD="Password1!"`).
- Client: system OpenSSH `ssh`, driven over a pty (the stdlib driver in
  `test/userpass_driver.py`) so the password prompt could be answered — this is
  the real operator client, not a library.
- Also covered by the automated matrix: `python3 test/run_userpass_checks.py
  --dropbear-baked=../dropbear_baked` → **11/11 passed**.

## Results

| # | Scenario | Command (abbrev.) | Observed | Result |
|---|----------|-------------------|----------|--------|
| 5.1 | Feature help lists `-U/-Z/-S/-H`, omits `-s` | `dropbear -h` | shows `-U user`, `-Z password`, `-S shell`, `-H dir`; no `-s` line | PASS |
| 5.1 | Baked binary is a feature build | `dropbear_baked -h` | `-U user` present | PASS |
| 5.2 | Refuse start with no credential | `dropbear -r hk -F -E -p …` | `Early exit: No login credentials set. Pass -U <user> -Z <password> …`, rc=1 | PASS |
| 5.2 | Start with credential | `… -U bob -Z 'Password1!'` | `Not backgrounding` (listening) | PASS |
| 5.3 | Login with correct credential + identity | `ssh bob@… 'id -u; echo $SHELL $HOME'` | rc=0, `1000`, `SHELL=/bin/bash HOME=/tmp` | PASS |
| 5.3 | Interactive PTY session (no crash) | `ssh -tt bob@… 'echo PTY_OK; tty'` | rc=0, `PTY_OK`, `/dev/pts/15` | PASS |
| 5.4 | Wrong password rejected | `ssh bob@…` (bad pw) | `Permission denied (password)`, rc=255 | PASS |
| 5.4 | Wrong username rejected | `ssh eve@…` (right pw) | `Permission denied (password)`, rc=255 | PASS |
| 5.4 | Public-key auth refused | `ssh -o PreferredAuthentications=publickey …` | `Permission denied`, rc=255 | PASS |
| 5.4 | `-s` flag removed | `dropbear -s …` | `Invalid option -s` | PASS |
| 5.5 | Baked credential logs in | `dropbear_baked` (no flags), `ssh bob@…` | rc=0, `BAKED_IN` | PASS |
| 5.5 | CLI overrides baked (new works) | `dropbear_baked -U alice -Z other`, `ssh alice@…` | rc=0, `ALICE_OK` | PASS |
| 5.5 | CLI overrides baked (old rejected) | same server, `ssh bob@…` (baked pw) | `Permission denied`, rc=255 | PASS |

## Notes / limitations (as designed, signed off during planning)
- Sessions run as the uid `dropbear` itself runs as (here uid 1000). Launched as
  root, logins would be root shells — run as an unprivileged user. (Decision:
  "allow silently".)
- `-Z <password>` is visible in `ps`/`/proc/<pid>/cmdline`; a compile-time baked
  password is plaintext in the binary. Keep enforced builds off real networks.
- Baseline build (`DROPBEAR_USER_PASS_AUTH_ONLY=0`) was separately confirmed to
  restore stock behavior (`-s` present, `-U` absent, pubkey back), so the switch
  is cleanly reversible.

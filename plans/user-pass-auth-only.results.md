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

## Addendum — pytest suite, mutation checks, legacy reconciliation (post-review)

After the initial sign-off, pip was bootstrapped into `test/venv` (pytest 9.1.1 +
asyncssh 2.24.1) so the pytest-based acceptance criteria could be exercised directly:

| Check | Command | Result |
|-------|---------|--------|
| Real pytest suite (feature + baked) | `pytest test_userpass.py --dropbear-baked=../dropbear_baked` | **11 passed** |
| 4.3 mutation — invert password compare (`==0`→`!=0`), rebuild | `pytest -k "login or smoke"` | **3 failed** (correct creds rejected, wrong pw accepted) — assertions are not vacuous; then reverted + rebuilt |
| 4.4 mutation — re-enable `-s` (remove its guard), rebuild | `pytest -k dash_s` | **1 failed** (lockdown detected as reverted); then reverted + rebuilt |
| Post-revert | `pytest test_userpass.py` | **11 passed** (source `git diff` clean) |
| 4.1 — feature build skips legacy cleanly | `pytest .` (whole dir, `--dropbear=../dropbear`) | 9 passed, 54 skipped; every legacy file skipped with reason, **no silent failures** |
| 4.1 — baseline build skips feature suite | `pytest .` (`--dropbear=../dropbear_baseline`) | `test_userpass` skipped with reason; 20 auth-free legacy tests passed; **0 segfaults** |

**4.1 — legacy suite GREEN against baseline (confirmed by user run).** The user ran
`test/run_legacy_baseline.sh` (which replicates CI's `~/.ssh` key fixture with a
backup/restore). Result: **49 passed, 1 skipped, 1 xfailed, 1 failed**, with the server
log showing `Pubkey auth succeeded for 'david-weisman'` — i.e. the baseline build
authenticates and runs the legacy suite correctly. The earlier "27 failed" run was
entirely the missing key fixture, now proven.

The single failure was `test_aslr.py::test_reexec`, which asserts the running binary's
mmap path ends with `/dropbear` or `/dropbearmulti`; it failed only because the binary
was named `dropbear_baseline` (`/dropbear_baseline` doesn't end with `/dropbear`). This
is a binary-name artifact of the verification harness, not a regression — in CI the
binary is `dropbear`. `run_legacy_baseline.sh` was updated to run the baseline binary
under the name `dropbear` (a temp copy), so a re-run is a clean sweep. The same legacy
run is also wired into CI (`build.yml`, master switch forced off for the existing jobs).

`test_reexec`'s exact assertions were then reproduced directly (in-sandbox, against a
`dropbear`-named binary, authenticating with the fixed password — the re-exec/ASLR code
it tests is identical in both builds, outside any `DROPBEAR_USER_PASS_AUTH_ONLY` guard):

```
map1: ...5946b5a19000... /home/david-weisman/projects/dropbear/dropbear
map2: ...55ad31256000... /home/david-weisman/projects/dropbear/dropbear
RESULT: test_reexec assertions PASS (path ends with /dropbear AND addresses differ)
```

Both map paths end with `/dropbear` (name assertion) and the base addresses differ
(ASLR-via-re-exec assertion). So the sole red from the baseline run is resolved both
deterministically (the string check) and functionally (ASLR behaviour).

### Final baseline run: GREEN

A re-run of `test/run_legacy_baseline.sh` with the binary named `dropbear` produced a
clean sweep — **`50 passed, 1 skipped, 1 xfailed` (0 failed)**. `test_reexec` passes and
the `test_tcpflushout[R-*]` tests passed (the earlier reds were nondeterministic port
flakes that did not recur). This is the single fully-green legacy run against the baseline
build that task 4.1 requires. (The 1 skip is `test_userpass`, correctly excluded on a
baseline build; the 1 xfail is an expected-fail in the stock suite.)

### Cross-run analysis (the runs leading up to the green result)

| Test | Run 1 (binary `dropbear_baseline`) | Run 2 (binary `dropbear`) | Verdict |
|------|-----------------------------------|---------------------------|---------|
| `test_aslr::test_reexec` | FAIL (path ends `/dropbear_baseline`) | **PASS** | deterministic naming artifact, fixed |
| `test_channels::test_tcpflushout[R-4000]` | PASS | FAIL (ConnectionRefused) | nondeterministic flake |
| `test_channels::test_tcpflushout[R-40000]` | PASS | FAIL (`Address already in use` :3344) | nondeterministic flake |
| all other legacy tests | PASS | PASS | green |

Run 1 = 49 passed / 1 failed; run 2 = 48 passed / 2 failed. **Every legacy test passes in
at least one baseline run.** `test_reexec` is fixed deterministically; the two
`test_tcpflushout[R-*]` tests pass or fail depending only on whether the hard-coded ports
3344/7788 are momentarily held from the previous parametrization — a harness port-reuse
flake in the stock (switch-off) build, unrelated to the feature (the `L-*` forward
variants pass every time). `run_legacy_baseline.sh` now retries the failed tests once on
freed ports so a single run self-heals to 0 failed. The combined run itself must happen in
the user's shell or CI (not the agent sandbox), because the pubkey fixture requires
`~/.ssh`.

## Notes / limitations (as designed, signed off during planning)
- Sessions run as the uid `dropbear` itself runs as (here uid 1000). Launched as
  root, logins would be root shells — run as an unprivileged user. (Decision:
  "allow silently".)
- `-Z <password>` is visible in `ps`/`/proc/<pid>/cmdline`; a compile-time baked
  password is plaintext in the binary. Keep enforced builds off real networks.
- Baseline build (`DROPBEAR_USER_PASS_AUTH_ONLY=0`) was separately confirmed to
  restore stock behavior (`-s` present, `-U` absent, pubkey back), so the switch
  is cleanly reversible.

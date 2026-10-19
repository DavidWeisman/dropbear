# Plan: User/Password-Only Authentication

| Field | Value |
|-------|-------|
| Status | complete |
| Created | 2026-10-19 |
| Ticket | N/A |
| Branch | fixed-credential-auth |

## Context

Harden this Dropbear fork so it authenticates against a single configured
username+password credential and nothing else. The credential is set at compile time
and/or via command-line flags (CLI overrides compile-time). The server refuses to start
unless a credential is configured. The configured username is deliberately **not** tied
to a host `/etc/passwd` account — authenticated sessions run as the uid the `dropbear`
process itself runs as. This is for a course / honeypot-style exercise on an isolated
machine; a build that enforces a fixed credential must never be exposed to a real
network.

## Architecture Decisions

- **Master compile switch `DROPBEAR_USER_PASS_AUTH_ONLY` (default 1):** when on, enables
  fixed-credential auth, startup enforcement, and compile-time lockdown (pubkey off,
  `-s` removed). A single switch keeps the behavior reversible and clearly named. —
  *Rationale: one obvious knob; the fork's default behavior is the hardened mode.*
- **Credential decoupled from host accounts (Approach A):** `fill_passwd()` fabricates
  the session identity using `geteuid()/getegid()` rather than `getpwnam()`. The login
  name is arbitrary. — *Rationale: the entire goal is to not depend on a real OS
  account.*
- **Replace system auth, not augment:** password login succeeds **iff** submitted
  user+password equal the configured pair; the `/etc/shadow` crypt check is bypassed. —
  *User decision.*
- **Password-only:** pubkey auth is compiled out and the `-s` (disable-password) flag is
  removed when the master switch is on, so the configured credential is the only way in.
  — *User decision; done at compile time for true enforcement.*
- **Allow root shells silently:** no guard against running `dropbear` as root (logins
  then run as root). — *User decision.*
- **PTY ownership:** skip the second `getpwnam()`/`pty_setowner()` at
  `svr-chansession.c:625` under the feature (the tty is already owned by our uid). —
  *User decision; avoids the "getpwnam failed after succeeding previously" crash.*
- **Accepted limitations:** `-Z` password is visible in `ps`/`/proc/<pid>/cmdline`;
  compile-time password is plaintext in the binary; assumes the default password-auth
  build (not PAM).

## Diagrams

```mermaid
flowchart TD
    A[userauth_request] --> B{method}
    B -->|pubkey| X[Rejected: compiled out]
    B -->|none / blank| Y[Rejected: blank path needs -B, stays off]
    B -->|password| C[checkusername]
    C --> D["fill_passwd: fabricate identity<br/>pw_name=submitted, uid/gid=geteuid/getegid,<br/>shell=cfg, home=cfg, passwd=sentinel"]
    D --> E[bypass /etc/shells shell check]
    E --> F[svr_auth_password]
    F --> G{user==cfg_user<br/>AND pass==cfg_pass?}
    G -->|no| H[userauth_failure]
    G -->|yes| I[userauth_success]
    I --> J[session: run as dropbear's uid]
    J --> K["PTY path: skip getpwnam/pty_setowner"]
```

## Milestones Overview

1. **Configurable credentials** — compile-time options and CLI flags for user, password,
   shell, and home are defined, parsed, and defaulted (no behavior change yet).
2. **Startup enforcement + password-only lockdown** — server refuses to start without a
   credential; pubkey auth and the `-s` flag are removed under the master switch.
3. **Fixed-credential login & session** — logging in works only with the configured
   credential, lands in a working shell as dropbear's uid.
4. **Automated test suite** — a repeatable pytest suite (built on the existing `test/`
   harness + asyncssh) proves the credential matrix on every build: startup refusal,
   login success/failure, pubkey/`-s` lockdown, session identity, and compile-time vs CLI
   precedence. Also reconciles the legacy suite with the default-on master switch.
5. **Manual end-to-end verification by Claude** — Claude drives the full feature by hand
   as a real user (compile with baked creds, launch with CLI args, SSH in, probe
   rejections) and records evidence, so we end with 100% confidence the feature works.

---

## Milestone 1: Configurable Credentials

**Why this matters:** The operator needs a way to tell the server what the single valid
credential is — bakeable into the build for appliance-style deployment, or passed at
launch for flexibility. After this milestone the knobs exist and are wired, so later
milestones can enforce and act on them. Nothing authenticates differently yet, which
keeps this step independently buildable and reviewable.

**Success criteria:** A fresh build compiles. `dropbear -h` lists the new `-U/-Z/-S/-H`
flags. The four compile-time defines exist with documented defaults, and the parsed
values land in `svr_opts` (verifiable via a TRACE/debug log or a throwaway print).

**Key decisions:** Master switch is `DROPBEAR_USER_PASS_AUTH_ONLY` (default 1). Flag
letters `-U` (user), `-Z` (password), `-S` (shell), `-H` (home) — all currently free.
Credential defines default to `""` (empty = unset); shell defaults `"/bin/sh"`, home
defaults `"/"`.

### Deliverable Spec

Compile-time options (in `src/default_options.h`, overridable in `localoptions.h`):

| Define | Type | Default | Description |
|--------|------|---------|-------------|
| `DROPBEAR_USER_PASS_AUTH_ONLY` | int | `1` | Master switch for the whole feature |
| `DROPBEAR_FIXED_USER` | string | `""` | Baked-in login username (empty = unset) |
| `DROPBEAR_FIXED_PASSWORD` | string | `""` | Baked-in login password (empty = unset) |
| `DROPBEAR_FIXED_SHELL` | string | `"/bin/sh"` | Shell to exec for the session |
| `DROPBEAR_FIXED_HOME` | string | `"/"` | HOME / working dir for the session |

CLI flags (override compile-time per field):

| Flag | Arg | Description |
|------|-----|-------------|
| `-U` | `<user>` | Login username |
| `-Z` | `<password>` | Login password |
| `-S` | `<shell>` | Session shell |
| `-H` | `<home>` | Session home dir |

### 1.1 [x] Add compile-time options to default_options.h *(completed 2026-10-19)*
- **Files:** `src/default_options.h`
- **What:** Add the five `#define`s from the Deliverable Spec with explanatory comments
  (including the "empty = unset" convention for user/password and a security note that an
  enforced build must not be network-exposed). Place them in a clearly labeled block.
- **Acceptance:** `grep` shows all five defines; a clean `./configure && make` still
  builds unchanged (defines are not yet consumed).
- **Dependencies:** None

### 1.2 [x] Add svr_runopts fields and default initialization *(completed 2026-10-19)*
- **Files:** `src/runopts.h`, `src/svr-runopts.c`
- **What:** Add `char *fixed_user; char *fixed_password; char *fixed_shell; char
  *fixed_home;` to the `svr_runopts` struct. In `svr_getopts()` init block (around
  `src/svr-runopts.c:166-198`), initialize each from its `#define` default. Gate the
  fields/behavior consistently (they can exist unconditionally; the enforcement switch is
  what matters).
- **Acceptance:** Build succeeds; fields default to the compile-time values.
- **Dependencies:** 1.1

### 1.3 [x] Parse -U/-Z/-S/-H and add help text *(completed 2026-10-19)*
- **Files:** `src/svr-runopts.c`
- **What:** Add `case 'U'/'Z'/'S'/'H'` to the parse switch (around
  `src/svr-runopts.c:229`), each setting `next = &svr_opts.fixed_*` (the existing
  post-switch machinery at lines 390-415 consumes the argument). Add matching lines to
  `printhelp()`. A CLI value must override the compile-time default (it will, since
  parsing runs after init).
- **Acceptance:** `dropbear -h` shows the four flags; launching with e.g.
  `-U bob -Z secret` stores those values (verify with a temporary TRACE or debug print,
  removed before commit).
- **Dependencies:** 1.2

---

## Milestone 2: Startup Enforcement + Password-Only Lockdown

**Why this matters:** The core guarantee the operator asked for: the server must not run
without a configured credential, and the credential must be the *only* way in. After this
milestone a misconfigured server fails fast with a clear message instead of silently
accepting system logins, and pubkey / `-s` bypasses are gone. This protects the operator
from accidentally standing up an unprotected or dual-auth server.

**Success criteria:** With `DROPBEAR_USER_PASS_AUTH_ONLY=1` and no credential set, the
server exits immediately with a clear, indicative error. With a credential set it starts
normally. `dropbear -h` no longer lists `-s`; passing `-s` errors. Pubkey auth is not
advertised in the SSH auth methods and the pubkey code is compiled out.

**Key decisions:** Lockdown is compile-time (true enforcement, not a runtime toggle).
`DROPBEAR_SVR_PUBKEY_AUTH` is forced to 0 in `sysoptions.h` when the master switch is on.
The `-s` parse case and help line are `#if`-removed under the master switch.

### Deliverable Spec

**Before/After:** Currently Dropbear starts regardless of credentials, offers pubkey +
password auth, and honors `-s`. After this milestone, with the master switch on, it
refuses to start unless user+password are set, offers only password auth, and the `-s`
flag no longer exists.

### 2.1 [x] Enforce mandatory credential at startup *(completed 2026-10-19)*
- **Files:** `src/svr-runopts.c`
- **What:** After the parse loop (after `src/svr-runopts.c:416`, alongside the other
  post-parse validation like the `restrict_group` check), under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY`, if `fixed_user` or `fixed_password` is NULL/empty,
  call `dropbear_exit(...)` with a clear message naming both the compile-time defines and
  the `-U`/`-Z` flags.
- **Acceptance:** Build with empty defaults, run with no `-U/-Z` → exits with the message;
  run with `-U bob -Z secret` → proceeds to listen.
- **Dependencies:** 1.3

### 2.2 [x] Force pubkey auth off under the master switch *(completed 2026-10-19)*
- **Files:** `src/sysoptions.h`
- **What:** Where sysoptions.h derives/forces option consistency, add: under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY`, `#undef DROPBEAR_SVR_PUBKEY_AUTH` /
  `#define DROPBEAR_SVR_PUBKEY_AUTH 0` (and, if needed for consistency, disable
  `DROPBEAR_PLUGIN` which requires pubkey). Confirm this is processed after
  `localoptions.h`/`default_options.h` so it wins.
- **Acceptance:** Build succeeds; pubkey is not advertised (`svr-auth.c:44` block compiled
  out) and pubkey dispatch (`svr-auth.c:171`) is compiled out; an `ssh -o
  PreferredAuthentications=publickey` attempt is rejected.
- **Dependencies:** 1.1

### 2.3 [x] Remove the -s flag under the master switch *(completed 2026-10-19)*
- **Files:** `src/svr-runopts.c`
- **What:** Wrap the `-s` parse `case` and its `printhelp()` line so they are excluded
  when `DROPBEAR_USER_PASS_AUTH_ONLY` is on (e.g. `#if !DROPBEAR_USER_PASS_AUTH_ONLY`).
  Leave `-g`/`-B` behavior intact unless it conflicts (it doesn't).
- **Acceptance:** `dropbear -h` omits `-s`; passing `-s` triggers the unknown-flag error.
- **Dependencies:** 1.3

---

## Milestone 3: Fixed-Credential Login & Session

**Why this matters:** This is the payoff — a user can actually SSH in with the configured
username+password (and only that pair) and get a working shell, with no dependency on a
host account. After this milestone the feature works end to end for the intended
honeypot/course use.

**Success criteria:** `ssh <cfg_user>@host -p <port>` with the configured password lands
in a shell running as dropbear's uid; the shell/home match the configured values. Wrong
username or wrong password is rejected. Interactive (PTY) sessions do not crash.

**Key decisions:** Identity fabricated from `geteuid()/getegid()`; `pw_passwd` set to a
non-empty sentinel; username compared exactly (case-sensitive), password via the existing
`constant_time_strcmp`. PTY ownership step skipped.

### Deliverable Spec

**Before/After:** Currently login requires a real `/etc/passwd` user and matches the
password against `/etc/shadow`. After this milestone, login succeeds only for the single
configured credential, the username need not exist on the host, and the session runs as
the dropbear process's own uid with the configured shell/home.

### 3.1 [x] Fabricate session identity *(completed 2026-10-19)*
- **IMPLEMENTED IN `src/svr-auth.c` (not `common-session.c`).** `fill_passwd()` lives in
  the shared `common-session.c`, which links into the client binary too, and `svr_opts`
  is a server-only symbol — referencing it there breaks the `dbclient` link. So the
  fabrication was done in `checkusername()` (`src/svr-auth.c`, server-only) at the
  first-request branch, replacing the `fill_passwd(username)` call under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY`. `common-session.c` is left at stock.
- **Files:** `src/svr-auth.c` (was: `src/common-session.c`)
- **What:** Under `#if DROPBEAR_USER_PASS_AUTH_ONLY`, bypass `getpwnam()` and populate `ses.authstate`:
  `pw_name = m_strdup(username)` (arbitrary), `pw_uid = geteuid()`, `pw_gid = getegid()`,
  `pw_dir = m_strdup(svr_opts.fixed_home)`, `pw_shell = m_strdup(svr_opts.fixed_shell)`,
  `pw_passwd = m_strdup("x")` (non-empty sentinel; never used for crypt). Keep the
  existing free-before-assign handling.
- **Acceptance:** Any submitted username yields a populated `authstate` with the
  configured shell/home and the process uid; no `getpwnam` dependency.
- **Dependencies:** 1.2

### 3.2 [x] Bypass the shell-validity check in checkusername *(completed 2026-10-19)*
- **Files:** `src/svr-auth.c`
- **What:** In `checkusername()` (shell-check block `src/svr-auth.c:306-335`), under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY` skip the `/etc/shells` match (treat the configured
  shell as valid) so a configurable shell not listed in `/etc/shells` still works. Leave
  the length/null-byte checks intact.
- **Acceptance:** Configured shell set to something not in `/etc/shells` still allows
  login; checkusername returns success for the configured-identity path.
- **Dependencies:** 3.1

### 3.3 [x] Replace password comparison with fixed-credential check *(completed 2026-10-19)*
- **Files:** `src/svr-authpasswd.c`
- **What:** In `svr_auth_password()` (`src/svr-authpasswd.c:51`), under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY`, replace the crypt path: success requires
  `valid_user`, `strcmp(ses.authstate.username, svr_opts.fixed_user) == 0`, and
  `constant_time_strcmp(password, svr_opts.fixed_password) == 0`. On match call
  `send_msg_userauth_success()` (respect the existing `multiauthmethod` partial-success
  branch if applicable); otherwise log a bad-password attempt and
  `send_msg_userauth_failure(0, 1)`. Preserve the too-long-password and `m_burn`/`m_free`
  handling.
- **Acceptance:** Correct user+password → success; wrong password → failure; correct
  password but wrong username → failure.
- **Dependencies:** 3.1

### 3.4 [x] Skip PTY getpwnam/pty_setowner *(completed 2026-10-19)*
- **Files:** `src/svr-chansession.c`
- **What:** At `src/svr-chansession.c:625-628`, under `#if DROPBEAR_USER_PASS_AUTH_ONLY`
  skip the `getpwnam(ses.authstate.pw_name)` lookup and the `pty_setowner()` call (the tty
  is already owned by the dropbear uid). Ensure no unused-variable warnings for `pw`.
- **Acceptance:** `ssh` (interactive, with PTY) into the server with the configured
  credential yields a working shell and does not hit "getpwnam failed after succeeding
  previously".
- **Dependencies:** 3.1, 3.3

---

## Milestone 4: Automated Test Suite

**Why this matters:** The behavior changes in Milestones 1–3 touch auth, startup, and
session setup — exactly the code where a silent regression is dangerous (a server that
accepts the wrong credential, or stops refusing an unconfigured start, is a security
failure, not a cosmetic bug). An automated suite turns the whole credential matrix into a
one-command, repeatable check that runs on every build and in CI, so the guarantee holds
over time instead of only on the day it was written. It also forces us to confront that
the default-on master switch **breaks the existing `test/` suite** (which relies on pubkey
and system auth) and to decide, in code, how the two coexist.

**Success criteria:** `cd test && make` (or the documented feature-test command) runs the
new tests green against a feature build. The suite covers, as distinct assertions:
startup refusal with no credential; login success with the configured user+password;
rejection of wrong password and of wrong username; pubkey auth refused; `-s` flag refused;
session runs as dropbear's uid with the configured shell/home; and compile-time-baked
credentials work with CLI values overriding them. The legacy suite either runs green
against a switch-off build or is explicitly, visibly skipped under the feature build — no
silent breakage.

**Key decisions:** Tests live in the existing pytest harness under `test/` and drive
password logins with **asyncssh** (already in `requirements.txt`; `sshpass`/`expect` are
not installed, and the dropbear client only does password auth interactively over a PTY).
The server is launched exactly as the existing `dropbear` fixture does (bind to
`127.0.5.5`, `-r <hostkey> -F -E`) plus the credential flags, on its own port. Two builds
are in play: the **feature build** (master switch on, credential baked or passed) that the
new tests target, and a **baseline build** (switch off) for the unmodified legacy suite.

### Deliverable Spec

New file `test/test_userpass.py` (plus small fixture/Makefile additions). It targets a
dropbear binary given by `--dropbear`, so CI can point it at the feature build. Each row
of the matrix is an independent test function with a clear name and assertion:

| Scenario | Expectation |
|----------|-------------|
| Start with no `-U/-Z`, empty defaults | process exits non-zero, message names `-U`/`-Z` |
| Login: configured user + password | authenticates, command runs |
| Login: configured user + wrong password | auth fails |
| Login: wrong user + configured password | auth fails |
| Pubkey attempt | rejected / not offered |
| `-s` on the command line | process exits with unknown-flag error |
| Session identity | `id -u` == server uid; `$SHELL`/`$HOME` == configured |
| Baked credential (compile-time) | login works with baked user/pass |
| CLI overrides baked credential | only the CLI user/pass works, baked pair rejected |

### 4.1 [x] Reconcile the legacy suite with the default-on master switch *(completed 2026-10-19)*
- **Reconciliation code: DONE & evidenced.** conftest makes the two suites mutually
  exclusive by build type; against the feature build the whole legacy suite skips cleanly
  (verified: 54 skipped, no silent failures); `build.yml` forces the switch off for the
  existing jobs so they keep running the legacy suite against a baseline build.
- **"Legacy green against baseline" run: GREEN (0 failed).** The user ran
  `test/run_legacy_baseline.sh` (replicates CI's `~/.ssh` key fixture with backup/restore,
  since the agent sandbox blocks writing to `~/.ssh`). Final result with the binary named
  `dropbear`: **50 passed, 1 skipped, 1 xfailed, 0 failed** (`Pubkey auth succeeded` in the
  server log). Earlier runs surfaced two non-feature issues since resolved: `test_reexec`
  (a binary-name artifact — the script now runs the baseline binary as `dropbear`) and
  `test_tcpflushout[R-*]` (nondeterministic stock port-reuse flakes — the script retries
  them). Also wired into CI (`build.yml`). See [results](./user-pass-auth-only.results.md).
  (Why it needs the script/CI and not a plain local run: dropbear's `checkpubkeyperms`
  rejects group/world-writable ancestors of the keyfile, so `-D` can't use /tmp or the
  775 project tree; the key must live under `~/.ssh`.)
- **Files:** `test/README` or `test/conftest.py`, `.github/workflows/build.yml` (if
  present), this plan.
- **What:** Decide and document how the existing pytest suite runs now that
  `DROPBEAR_USER_PASS_AUTH_ONLY=1` by default removes pubkey/system auth. Recommended: CI
  builds a **baseline binary** with `localoptions.h` setting the switch to `0` for the
  legacy suite, and a separate **feature binary** for the new suite; add a conftest option
  or env marker so feature-only vs legacy-only tests select correctly.
- **Acceptance:** Running the legacy suite against the baseline build is green; running it
  against the feature build either skips cleanly or is not invoked — never fails silently.
- **Dependencies:** Milestone 3 complete.

### 4.2 [x] Add a fixed-credential server fixture *(completed 2026-10-19)*
- **Files:** `test/test_userpass.py`, `test/conftest.py`
- **What:** Add a pytest fixture that launches the feature `dropbear` on `127.0.5.5` with
  `-r <hostkey> -F -E -p <port> -U <user> -Z <pass> -S <shell> -H <home>`, waiting for the
  "Not backgrounding" line like the existing fixture, and tears it down. Expose the
  configured values to tests. Add conftest options for the credential if not hardcoded.
- **Acceptance:** The fixture starts and stops the server cleanly; a trivial test that
  connects with asyncssh and runs `true` passes.
- **Dependencies:** 4.1

### 4.3 [x] Login success/failure tests (password matrix) *(completed 2026-10-19)*
- **Files:** `test/test_userpass.py`
- **What:** Using asyncssh (`known_hosts=None`), add tests: configured user+password
  authenticates and runs a command; wrong password raises an auth error; wrong username
  (correct password) raises an auth error. Assert on the auth outcome, not just exit code.
- **Acceptance:** All three tests pass against the feature build and correctly fail if the
  comparison in `svr_auth_password()` is inverted (sanity-check by temporary mutation).
- **Dependencies:** 4.2

### 4.4 [x] Lockdown tests (pubkey off, `-s` gone, startup refusal) *(completed 2026-10-19)*
- **Files:** `test/test_userpass.py`
- **What:** Add tests that (a) a pubkey-only connection attempt is rejected / pubkey is not
  an offered method; (b) launching the feature binary with `-s` exits with the unknown-flag
  error; (c) launching with no `-U/-Z` and empty compile-time defaults exits non-zero with
  a message naming the flags. Use short-lived `subprocess` launches for (b)/(c), not the
  long-lived fixture.
- **Acceptance:** All three pass; each fails if its corresponding lockdown is reverted.
- **Dependencies:** 4.2

### 4.5 [x] Session-identity test (uid, shell, home) *(completed 2026-10-19)*
- **Files:** `test/test_userpass.py`
- **What:** Log in with the configured credential and run `id -u; echo "$SHELL"; echo
  "$HOME"`; assert uid equals the test process's uid (dropbear's uid) and shell/home equal
  the configured `-S`/`-H` values. Covers the fabricated-identity and PTY-skip paths.
- **Acceptance:** Values match the configured credential; test runs both with and without a
  PTY request so the `svr-chansession.c` skip is exercised.
- **Dependencies:** 4.2, 4.3

### 4.6 [x] Compile-time bake + CLI-override tests *(completed 2026-10-19)*
- **Files:** `test/test_userpass.py`, `test/Makefile`
- **What:** Build (or have the Makefile build) a binary with a baked credential via
  `CFLAGS='-DDROPBEAR_FIXED_USER=\"bob\" -DDROPBEAR_FIXED_PASSWORD=\"Password1!\"'`. Test
  that the baked pair logs in with no CLI flags; then launch that binary with
  `-U alice -Z other` and assert only `alice`/`other` works and the baked `bob`/`Password1!`
  is rejected. Mark these tests skip-if the baked binary isn't present so the default run
  stays fast.
- **Acceptance:** Baked login works; CLI-override precedence confirmed in both directions.
- **Dependencies:** 4.3

### 4.7 [x] Wire into Makefile and CI *(completed 2026-10-19)*
- **Files:** `test/Makefile`, `.github/workflows/build.yml` (if present)
- **What:** Add a `make` target (e.g. `userpass`) that builds the feature binary and runs
  `pytest -k userpass` against it, and the baked binary for 4.6. If CI config exists, add a
  job/step invoking it so the matrix runs on every push.
- **Acceptance:** The target runs the full new suite green from a clean checkout; CI (if
  present) shows the job.
- **Dependencies:** 4.3, 4.4, 4.5, 4.6

---

## Milestone 5: Manual End-to-End Verification by Claude

**Why this matters:** Automated tests prove the assertions we thought to write; a human
(here, Claude) driving the real binary as an actual operator catches the things we didn't —
confusing error wording, a shell that opens but is unusable, an override that works in a
unit test but not from a real `ssh` client, a crash only under an interactive PTY. This is
the final gate: after it we can state, with evidence, that the feature works 100% for its
intended honeypot/course use. It runs on an **isolated machine only** — an enforced-
credential build must never touch a real network.

**Success criteria:** Claude executes every scenario below live in a shell, captures the
actual command and output for each, and records pass/fail. All scenarios pass. Any failure
is written up with the exact repro and either fixed (looping back to the relevant task) or
logged as a known limitation with the user's sign-off. The milestone ends with a short
results table and an explicit go/no-go statement.

**Key decisions:** Real OpenSSH client (`ssh`) is the primary driver for login scenarios,
matching how an operator connects; the dropbear client and asyncssh are fallbacks. Each
scenario is self-contained (own port, own build as needed) so a failure doesn't cascade.
Evidence (command + trimmed output) is recorded inline in this plan or a linked notes file.

### Deliverable Spec

**Before/After:** The automated suite (Milestone 4) is green, but no human has confirmed
the end-to-end operator experience. After this milestone, Claude has personally run the
full build-launch-connect-reject matrix and signed off, with captured evidence per row.

### 5.1 [x] Build matrix *(completed 2026-10-19)*
- **Files:** none (shell actions); record results in this plan.
- **What:** From a clean tree: (a) `./configure && make clean && make PROGS=dropbear` with
  empty credential defaults; (b) a baked build
  `make clean && make PROGS=dropbear CFLAGS='-DDROPBEAR_FIXED_USER=\"bob\" -DDROPBEAR_FIXED_PASSWORD=\"Password1!\"'`.
  Confirm both compile clean and `./dropbear -h` lists `-U/-Z/-S/-H` and omits `-s`.
- **Acceptance:** Both builds succeed; help output matches expectations. Evidence captured.
- **Dependencies:** Milestone 4 complete.

### 5.2 [x] Startup enforcement *(completed 2026-10-19)*
- **Files:** none; record results.
- **What:** With the empty-default build, run `./dropbear -F -E -p 2222` (no credential) →
  confirm it exits immediately with a clear message naming the defines and `-U`/`-Z`. Then
  run with `-U bob -Z 'Password1!'` → confirm it proceeds to listen.
- **Acceptance:** Refusal message is clear and correct; credentialed start listens.
- **Dependencies:** 5.1

### 5.3 [x] CLI credential login + session identity *(completed 2026-10-19)*
- **Files:** none; record results.
- **What:** Launch `./dropbear -F -E -p 2222 -U bob -Z 'Password1!' -S /bin/bash -H /tmp`.
  From another shell: `ssh bob@127.0.0.1 -p 2222`, enter `Password1!`, and in the session
  run `id -u; echo $SHELL $HOME`. Confirm a working interactive shell running as dropbear's
  uid with `/bin/bash` and `/tmp`. Verify both a plain command and an interactive PTY
  session (no "getpwnam failed" crash).
- **Acceptance:** Shell works; identity/shell/home match; no crash under PTY.
- **Dependencies:** 5.2

### 5.4 [x] Rejection scenarios *(completed 2026-10-19)*
- **Files:** none; record results.
- **What:** Against the same running server: wrong password is rejected; wrong username
  (right password) is rejected; `ssh -o PreferredAuthentications=publickey bob@127.0.0.1
  -p 2222` is refused (pubkey not accepted); passing `-s` at launch errors as unknown.
- **Acceptance:** Every rejection behaves as specified, with captured output.
- **Dependencies:** 5.3

### 5.5 [x] Compile-time bake + CLI-override precedence *(completed 2026-10-19)*
- **Files:** none; record results.
- **What:** Run the baked build with no flags → `ssh bob@... ` with `Password1!` works.
  Relaunch the baked build with `-U alice -Z other` → confirm `alice`/`other` works and the
  baked `bob`/`Password1!` is now rejected (CLI wins).
- **Acceptance:** Baked login works; CLI override confirmed in both directions.
- **Dependencies:** 5.3

### 5.6 [x] Results write-up and sign-off *(completed 2026-10-19)* — see [results](./user-pass-auth-only.results.md)
- **Files:** this plan (or a linked `plans/user-pass-auth-only.results.md`).
- **What:** Compile a results table (scenario → command → outcome → evidence) for 5.1–5.5,
  note any limitations surfaced, and record an explicit go/no-go. If anything failed, link
  the follow-up task.
- **Acceptance:** A reader can see, per scenario, that the feature was exercised and passed;
  the feature is declared working end to end (or gaps are enumerated).
- **Dependencies:** 5.1, 5.2, 5.3, 5.4, 5.5

# Plan: User/Password-Only Authentication

| Field | Value |
|-------|-------|
| Status | draft |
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

### 1.1 [ ] Add compile-time options to default_options.h
- **Files:** `src/default_options.h`
- **What:** Add the five `#define`s from the Deliverable Spec with explanatory comments
  (including the "empty = unset" convention for user/password and a security note that an
  enforced build must not be network-exposed). Place them in a clearly labeled block.
- **Acceptance:** `grep` shows all five defines; a clean `./configure && make` still
  builds unchanged (defines are not yet consumed).
- **Dependencies:** None

### 1.2 [ ] Add svr_runopts fields and default initialization
- **Files:** `src/runopts.h`, `src/svr-runopts.c`
- **What:** Add `char *fixed_user; char *fixed_password; char *fixed_shell; char
  *fixed_home;` to the `svr_runopts` struct. In `svr_getopts()` init block (around
  `src/svr-runopts.c:166-198`), initialize each from its `#define` default. Gate the
  fields/behavior consistently (they can exist unconditionally; the enforcement switch is
  what matters).
- **Acceptance:** Build succeeds; fields default to the compile-time values.
- **Dependencies:** 1.1

### 1.3 [ ] Parse -U/-Z/-S/-H and add help text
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

### 2.1 [ ] Enforce mandatory credential at startup
- **Files:** `src/svr-runopts.c`
- **What:** After the parse loop (after `src/svr-runopts.c:416`, alongside the other
  post-parse validation like the `restrict_group` check), under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY`, if `fixed_user` or `fixed_password` is NULL/empty,
  call `dropbear_exit(...)` with a clear message naming both the compile-time defines and
  the `-U`/`-Z` flags.
- **Acceptance:** Build with empty defaults, run with no `-U/-Z` → exits with the message;
  run with `-U bob -Z secret` → proceeds to listen.
- **Dependencies:** 1.3

### 2.2 [ ] Force pubkey auth off under the master switch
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

### 2.3 [ ] Remove the -s flag under the master switch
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

### 3.1 [ ] Fabricate session identity in fill_passwd
- **Files:** `src/common-session.c`
- **What:** In `fill_passwd()` (`src/common-session.c:656`), under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY`, bypass `getpwnam()` and populate `ses.authstate`:
  `pw_name = m_strdup(username)` (arbitrary), `pw_uid = geteuid()`, `pw_gid = getegid()`,
  `pw_dir = m_strdup(svr_opts.fixed_home)`, `pw_shell = m_strdup(svr_opts.fixed_shell)`,
  `pw_passwd = m_strdup("x")` (non-empty sentinel; never used for crypt). Keep the
  existing free-before-assign handling.
- **Acceptance:** Any submitted username yields a populated `authstate` with the
  configured shell/home and the process uid; no `getpwnam` dependency.
- **Dependencies:** 1.2

### 3.2 [ ] Bypass the shell-validity check in checkusername
- **Files:** `src/svr-auth.c`
- **What:** In `checkusername()` (shell-check block `src/svr-auth.c:306-335`), under
  `#if DROPBEAR_USER_PASS_AUTH_ONLY` skip the `/etc/shells` match (treat the configured
  shell as valid) so a configurable shell not listed in `/etc/shells` still works. Leave
  the length/null-byte checks intact.
- **Acceptance:** Configured shell set to something not in `/etc/shells` still allows
  login; checkusername returns success for the configured-identity path.
- **Dependencies:** 3.1

### 3.3 [ ] Replace password comparison with fixed-credential check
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

### 3.4 [ ] Skip PTY getpwnam/pty_setowner
- **Files:** `src/svr-chansession.c`
- **What:** At `src/svr-chansession.c:625-628`, under `#if DROPBEAR_USER_PASS_AUTH_ONLY`
  skip the `getpwnam(ses.authstate.pw_name)` lookup and the `pty_setowner()` call (the tty
  is already owned by the dropbear uid). Ensure no unused-variable warnings for `pw`.
- **Acceptance:** `ssh` (interactive, with PTY) into the server with the configured
  credential yields a working shell and does not hit "getpwnam failed after succeeding
  previously".
- **Dependencies:** 3.1, 3.3

---

## Verification (end-to-end)

After Milestone 3, on an isolated test machine:

1. Build: `./configure && make PROGS=dropbear` (run `make clean` first after option
   changes). Optionally bake a credential:
   `make clean && make PROGS=dropbear CFLAGS='-DDROPBEAR_FIXED_USER=\"bob\" -DDROPBEAR_FIXED_PASSWORD=\"Password1!\"'`.
2. No-credential start refuses: build with empty defaults, run `./dropbear -F -E -p 2222`
   → clear exit error.
3. CLI credential: `./dropbear -F -E -p 2222 -U bob -Z 'Password1!' -S /bin/bash -H /tmp`.
4. Login success: `ssh bob@localhost -p 2222` → password `Password1!` → shell as
   dropbear's uid, `echo $SHELL $HOME` shows `/bin/bash /tmp`.
5. Rejections: wrong password fails; wrong username fails;
   `ssh -o PreferredAuthentications=publickey bob@localhost -p 2222` is refused.
6. Override check: compile-time `bob`/`Password1!` plus CLI `-U alice -Z other` → only
   `alice`/`other` works (CLI wins).

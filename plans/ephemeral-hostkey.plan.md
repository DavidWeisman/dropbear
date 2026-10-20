# Plan: Zero-Setup Host Key (in-memory auto-generate)

| Field | Value |
|-------|-------|
| Status | complete |
| Created | 2026-10-20 |
| Ticket | N/A |
| Branch | fixed-credential-auth |

## Context

Today the operator must run `dropbearkey -t ecdsa -f <file>` and pass `-r <file>` before the
server will start (an SSH server needs a host key — its own identity). For this
fixed-credential appliance fork we want the launch to be a single clean command with **no
key step and no key file**. This plan makes the server **generate an ephemeral host key in
memory at startup** when none was supplied — no `dropbearkey`, no `-r`, no `/etc/dropbear`,
no root, nothing written to disk. Each server start gets its own fresh identity. `-r` still
works and takes precedence when you want a persistent key.

This is "approach #2" from the design discussion (chosen over `-R`, which writes to
`/etc/dropbear/` and needs root, and over a compile-time embedded key, which would ship a
shared private key inside every binary).

## Architecture Decisions

- **Generate in `load_all_hostkeys()` (`src/svr-runopts.c`), at startup, in memory.** When
  no host key file was given or found (and `-R`/`delay_hostkey` is off), call
  `gen_ecdsa_priv_key(ECDSA_DEFAULT_SIZE)` and assign the result to the matching
  `svr_opts.hostkey->ecckey{256,384,521}` field. — *Rationale: `gen_ecdsa_priv_key()`
  returns an in-memory `ecc_key*` with no file I/O, and the existing algorithm-advertisement
  logic right below already enables the ECDSA size whose `ecckey*` field is set, so this
  slots in with no extra changes.*
- **ECDSA, default size.** Reuse `ECDSA_DEFAULT_SIZE` (256 by default) and the field it maps
  to, mirroring how the `-R` runtime path already chooses the key. — *Rationale: least code,
  consistent with existing behavior; ECDSA is enabled in the default build.*
- **Precedence unchanged.** Generation triggers **only** when nothing was loaded: an explicit
  `-r`, discovered `/etc/dropbear/` keys, and `-R` all still win. — *Rationale: never
  override an operator-provided or persistent key.*
- **Gated by the fork's master switch** `DROPBEAR_USER_PASS_AUTH_ONLY` (optionally behind a
  thin sub-define `DROPBEAR_EPHEMERAL_HOSTKEY` defaulting to it), so stock Dropbear behavior
  is unchanged when the switch is off. — *Decision to confirm during review: master switch
  vs. dedicated sub-define.*
- **Ephemeral by nature:** a new key each start means the fingerprint changes between runs,
  so clients see "host identification has changed". Acceptable for this isolated/test fork;
  documented, with `-o StrictHostKeyChecking=no` for throwaway connects, and `-r` to persist.

## Diagrams

```mermaid
flowchart TD
    A[load_all_hostkeys at startup] --> B{"-r file given?"}
    B -->|yes| K[load that key]
    B -->|no| C{"default /etc/dropbear keys exist?"}
    C -->|yes| K
    C -->|no| D{"-R / delay_hostkey?"}
    D -->|yes| R[runtime generate to file - existing]
    D -->|no| E{"feature on AND no key loaded?"}
    E -->|yes| G["gen_ecdsa_priv_key(ECDSA_DEFAULT_SIZE)<br/>-> svr_opts.hostkey->ecckey* (in memory, no file)"]
    E -->|no| Z[no key -> fails as today]
    K --> ADV[advertise algorithms]
    G --> ADV
```

## Milestones Overview

1. **Zero-setup host key** — the server self-provisions an ephemeral in-memory host key when
   none is supplied, so the operator launches with a single command and no key file; tests
   and docs updated to match.

---

## Milestone 1: Zero-Setup Host Key

**Why this matters:** The operator of this appliance should be able to start a working SSH
server in one line — `dropbear -p 2222 -U bob -Z Password1` — without first learning about
host keys, running `dropbearkey`, or needing a writable `/etc/dropbear` and root. It removes
the single most confusing setup step (and the exact failure the user hit with `-R`), while
keeping each server instance's identity its own (no shared embedded key). After this
milestone the README's quick-start is genuinely two commands with nothing in between.

**Success criteria:** With a feature build and **no** `-r` and **no** prior `dropbearkey`
run, `./dropbear -p 2222 -F -E -U bob -Z Password1` starts and listens, and a client logs in
with `bob`/`Password1` and runs a command. No file is created for the host key. Passing `-r`
still uses the given key (precedence preserved). Stock behavior is unchanged when the master
switch is off.

**Key decisions:** In-memory ECDSA key of `ECDSA_DEFAULT_SIZE`, generated in
`load_all_hostkeys()` only when nothing else provided one; gated by the master switch.

### Deliverable Spec

**Before/After:** Currently the server needs `dropbearkey -f <file>` + `-r <file>` (or `-R`
with a writable `/etc/dropbear`) or it won't start. After this milestone, a feature build
with no key supplied generates an ephemeral ECDSA host key in RAM at startup and runs
normally — no key command, no file, no root — while `-r`/`-R`/default keys still take
precedence.

### 1.1 [x] Generate an in-memory host key when none is supplied *(completed 2026-10-20)*
- Done in `src/svr-runopts.c` `load_all_hostkeys()` via `gen_ecdsa_priv_key(ECDSA_DEFAULT_SIZE)`
  + `signkey_key_ptr(..., ecdsa_signkey_type(gen))`, gated by new `DROPBEAR_EPHEMERAL_HOSTKEY`
  (default = master switch) in `default_options.h`. Needed `seedrandom()` first +
  `#include "dbrandom.h"`: `load_all_hostkeys()` runs before the per-connection seeding, so
  generation aborted with "seedrandom not done" until seeded.
- **Files:** `src/svr-runopts.c` (`load_all_hostkeys()`, ~lines 700–724); optionally
  `src/default_options.h` if adding a `DROPBEAR_EPHEMERAL_HOSTKEY` sub-define.
- **What:** After the default-key loading block and before the per-type
  advertise/`disablekey` logic (~line 726), add a branch guarded by the master switch: if no
  key was loaded (none of `hostkey->rsakey/ecckey256/ecckey384/ecckey521/ed25519key` set)
  **and** `!svr_opts.delay_hostkey`, call `gen_ecdsa_priv_key(ECDSA_DEFAULT_SIZE)` and assign
  it to the `ecckey256`/`ecckey384`/`ecckey521` field matching `ECDSA_DEFAULT_SIZE`. Log an
  INFO line ("Using ephemeral in-memory host key, fingerprint …"). Do nothing when a key was
  already loaded. Ensure the existing ECDSA advertise logic keeps the generated size enabled
  (it already checks `!hostkey->ecckeyNNN`, so setting the field first suffices).
- **Acceptance:** Feature build, no `-r`, no default keys present → server starts, logs the
  ephemeral-key line, listens; no host-key file is created. Build clean; with the master
  switch off the branch compiles out and behavior is stock.
- **Dependencies:** None

### 1.2 [x] Test: server starts and authenticates with no key file *(completed 2026-10-20)*
- **Files:** `test/test_userpass.py`, `test/run_userpass_checks.py`, `test/userpass_driver.py`
  (fixture/launch helper).
- **What:** Add a test/check that launches the feature `dropbear` **without `-r`** (and
  without generating a key) and confirms (a) it reaches the listening state and (b) a client
  authenticates with the configured credential and runs a command. Reuse the existing pty
  OpenSSH driver with `StrictHostKeyChecking=no`. Keep the existing `-r` tests as-is.
- **Acceptance:** The new test passes against a feature build; it fails if 1.1 is reverted
  (server won't start without a key). No host-key file appears in the run.
- **Dependencies:** 1.1

### 1.3 [x] Update docs and command examples *(completed 2026-10-20)*
- **Files:** `docs/README.md`, `plans/user-pass-auth-only.results.md` (usage snippets if any),
  and the feature README quick-start.
- **What:** Change the "Run the server" quick-start to the single-command form
  (`./dropbear -p 2222 -F -E -U bob -Z Password1`), explain the ephemeral in-memory host key
  and its fingerprint-changes-per-restart caveat (with the `StrictHostKeyChecking=no` tip and
  `-r` to persist). Keep the `-r`/`dropbearkey` method documented as the "persistent key"
  option.
- **Acceptance:** README shows the no-key-step server command and explains the behavior; the
  `-r` path is still documented as optional.
- **Dependencies:** 1.1

---

## Verification (end-to-end)

On the dev box with a feature build:

1. `make PROGS=dropbear` (feature build).
2. Ensure no default keys interfere (either none in `/etc/dropbear`, or bind a fresh port):
   `./dropbear -p 127.0.0.1:2222 -F -E -U bob -Z Password1` — expect "Not backgrounding" and
   an INFO line about the ephemeral host key; confirm no key file was written.
3. `ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null bob@127.0.0.1 -p 2222`
   → password `Password1` → runs `id -u` in a shell.
4. Precedence check: `./dropbearkey -t ecdsa -f /dev/shm/hk` then
   `./dropbear -r /dev/shm/hk -p 2222 -F -E -U bob -Z Password1` → uses that key (stable
   fingerprint), no ephemeral generation.
5. `test/run_userpass_checks.py` (or `pytest test_userpass.py`) green, including the new
   no-key test.

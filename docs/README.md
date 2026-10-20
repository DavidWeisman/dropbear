# Dropbear — User/Password-Only Auth (fork)

> A Dropbear SSH **server** that authenticates **only** against a single configured
> username + password — and refuses to start unless one is set.

This fork adds a master switch, **`DROPBEAR_USER_PASS_AUTH_ONLY`** (on by default). When
it's on:

- login succeeds **only** if the submitted username **and** password match the one
  configured credential (the system `/etc/shadow` check is bypassed);
- public-key auth and the `-s` flag are **compiled out** — password is the only way in;
- the server **refuses to start** without a credential;
- the login name need **not** be a real account on the host — sessions run as the uid the
  `dropbear` process itself runs as, with a configurable shell and home.

Set `DROPBEAR_USER_PASS_AUTH_ONLY 0` (in `localoptions.h`) to get stock Dropbear back.

> ⚠️ **Safety:** a build like this accepts one fixed credential and no key auth — it is an
> open door by design. Use it only on an **isolated / test machine**, never on a real
> network. The password is visible in `ps`/`/proc` when passed on the command line, and a
> compile-time password is stored in plaintext in the binary.

---

## 1. Compile

From the repo root. (This tree is configured with `--disable-zlib`.)

**Normal (dynamic) build:**
```bash
./configure --disable-zlib          # once
make PROGS="dropbear dbclient dropbearkey"
```
Produces `./dropbear` (server), `./dbclient` (client), `./dropbearkey` (key generator).

**Static build** — one self-contained binary, no shared-library dependencies. `-static`
clashes with the hardening `-pie` flag, so configure with `--disable-harden`:
```bash
./configure --disable-zlib --disable-harden
make clean
make STATIC=1 PROGS=dropbear
file ./dropbear                     # → "statically linked"
```
(For a truly dependency-free binary with no glibc/NSS caveats, build against musl:
`./configure --disable-zlib --disable-harden CC=musl-gcc && make STATIC=1 PROGS=dropbear`.)

> After changing compile-time options, always `make clean` first.

---

## 2. Run the server

Just a credential — **one command, nothing else to set up:**

```bash
./dropbear -p 2222 -F -E -U bob -Z Password1
```

Every SSH server needs a **host key** (its own identity, unrelated to the login
credential). This fork **auto-manages one** when you don't supply one — no `dropbearkey`,
no `-r`, no `/etc/dropbear`, no root. You'll see `Using ephemeral host key …` in the log.
The key is stable for the server's lifetime (details below).

Flags used:

| Flag | Meaning |
|------|---------|
| `-p 2222` | listen port (2222 is unprivileged — no `sudo` needed) |
| `-F` | stay in the foreground (Ctrl-C to stop) |
| `-E` | log to stderr (watch connections/auth live) |
| `-U <user>` | login username |
| `-Z <password>` | login password |
| `-S <shell>` | session shell (default `/bin/sh`) |
| `-H <dir>` | session home / working dir (default `/`) |
| `-r <file>` | *(optional)* use a persistent host key instead of the ephemeral one |

The server **refuses to start** with no credential:
```
Early exit: No login credentials set. Pass -U <user> -Z <password>
(or compile with DROPBEAR_FIXED_USER / DROPBEAR_FIXED_PASSWORD).
```

### Host key: ephemeral vs. persistent

- **Auto-managed (default):** when you pass no `-r`, the server generates an ECDSA key once
  at a fixed RAM-backed path — `/dev/shm/dropbear_ephemeral_hostkey_<uid>` (tmpfs = RAM, no
  persistent disk, no root, `0600`). Every connection reuses that file, so **the fingerprint
  is stable for the server's lifetime** (and across restarts until the file is removed or the
  machine reboots) — reconnects don't trigger "host identification has changed". Zero setup;
  the operator sees none of this.
- **Persistent:** generate a key yourself once and pass it with `-r` for a fingerprint that
  survives reboots and is under your control:
  ```bash
  ./dropbearkey -t ecdsa -f /etc/dropbear/hk   # once
  ./dropbear -r /etc/dropbear/hk -p 2222 -F -E -U bob -Z Password1
  ```
  An explicit `-r` (or existing readable keys in `/etc/dropbear/`) always takes precedence
  over the auto-managed key.

> To force a brand-new key, delete the file: `rm -f /dev/shm/dropbear_ephemeral_hostkey_*`.
> Avoid `-R` (dropbear's built-in auto-generate): it *writes* keys to `/etc/dropbear/` and
> fails if that directory isn't writable; the auto-managed key above needs no root.

---

## 3. Connect with a client

Any standard SSH client. The login name is whatever you configured (`bob`); it does **not**
need to exist on the server host.

**OpenSSH `ssh`:**
```bash
ssh bob@127.0.0.1 -p 2222          # password: Password1
```

**A one-off command:**
```bash
ssh bob@127.0.0.1 -p 2222 'id -u; echo $SHELL $HOME'
```

**Dropbear's own client:**
```bash
./dbclient -p 2222 bob@127.0.0.1
```

Tips:
- The port goes with `-p`, not in the hostname (`ssh bob@localhost -p 2222`, **not**
  `bob@localhost:2222`).
- The auto-managed host key is stable, so the normal flow works: accept the key once on the
  first connect, and reconnects are clean. You'd only see "REMOTE HOST IDENTIFICATION HAS
  CHANGED" if you *delete* the key file (or use your own `-r` and change it) — then clear the
  stale entry with `ssh-keygen -R '[127.0.0.1]:2222'`. For a throwaway server you can skip
  host-key checking entirely: `ssh -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no ...`.

---

## 4. Ways to set the username & password

There are two sources; **the command line always overrides the compile-time value** (per
field). Shell and home work the same way, via `-S`/`-H` or the matching defines.

### a) At runtime — command-line flags
Nothing baked in; choose the credential per launch:
```bash
./dropbear -r /dev/shm/hk -p 2222 -F -E -U bob -Z Password1 -S /bin/bash -H /tmp
```

### b) At compile time — bake it into the binary
The server then needs no `-U/-Z` at launch. Two ways to set the defines:

**Via `CFLAGS` on the make line:**
```bash
make clean
make PROGS=dropbear \
  CFLAGS='-DDROPBEAR_FIXED_USER=\"bob\" -DDROPBEAR_FIXED_PASSWORD=\"Password1\"'
./dropbear -r /dev/shm/hk -p 2222 -F -E          # bob/Password1 works, no flags
```

**Via `src/localoptions.h`** (cleaner; it overrides `default_options.h`):
```c
/* src/localoptions.h */
#define DROPBEAR_FIXED_USER     "bob"
#define DROPBEAR_FIXED_PASSWORD "Password1"
#define DROPBEAR_FIXED_SHELL    "/bin/bash"   /* optional (default /bin/sh) */
#define DROPBEAR_FIXED_HOME     "/tmp"        /* optional (default /)       */
```
then `make clean && make PROGS=dropbear`.

### c) Both — CLI wins
If the binary was baked with `bob` but you launch with `-U alice -Z other`, then **only
`alice`/`other`** works and the baked `bob` is rejected. Handy to ship a default and
override it per deployment.

### The compile-time options

| Define (`default_options.h`, override in `localoptions.h`) | Default | Purpose |
|-----------------------------------------------------------|---------|---------|
| `DROPBEAR_USER_PASS_AUTH_ONLY` | `1` | master switch for the whole feature |
| `DROPBEAR_FIXED_USER` | `""` | baked-in username (empty = unset) |
| `DROPBEAR_FIXED_PASSWORD` | `""` | baked-in password (empty = unset) |
| `DROPBEAR_FIXED_SHELL` | `"/bin/sh"` | session shell |
| `DROPBEAR_FIXED_HOME` | `"/"` | session home dir |

### CLI flags

| Flag | Arg | Overrides |
|------|-----|-----------|
| `-U` | `<user>` | `DROPBEAR_FIXED_USER` |
| `-Z` | `<password>` | `DROPBEAR_FIXED_PASSWORD` |
| `-S` | `<shell>` | `DROPBEAR_FIXED_SHELL` |
| `-H` | `<dir>` | `DROPBEAR_FIXED_HOME` |

---

## 5. What gets rejected (by design)
```bash
ssh bob@HOST -p 2222             # wrong password  → Permission denied
ssh alice@HOST -p 2222           # wrong username  → Permission denied
ssh -o PreferredAuthentications=publickey bob@HOST -p 2222   # pubkey off → denied
./dropbear ... -s                # -s removed      → Invalid option -s
```

---

## More

- **Design & decisions:** [`../plans/user-pass-auth-only.plan.md`](../plans/user-pass-auth-only.plan.md)
- **Verification / test results:** [`../plans/user-pass-auth-only.results.md`](../plans/user-pass-auth-only.results.md)
- **Tests:** `test/test_userpass.py` (pytest) and `test/run_userpass_checks.py` (stdlib runner).

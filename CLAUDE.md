# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Dropbear is a small SSH server and client in C (`dropbear`, `dbclient`, `dropbearkey`, `dropbearconvert`, `scp`). See `README.md`, `INSTALL.md`, `DEVELOPING.md`, `MULTI.md`, `SMALL.md`.

## Build

```sh
./configure [--enable-bundled-libtom] [--enable-werror] [--enable-pam]   # configure and config.h are checked in
make PROGRAMS="dropbear dbclient dropbearkey dropbearconvert scp"
make MULTI=1 ...        # single multi-call binary (see MULTI.md)
```

- If you change the `PROGRAMS` list you **must** `make clean` first.
- Compile-time features are set in `src/default_options.h`; override in `localoptions.h` (build dir) or `src/distrooptions.h`, never by editing the default file for local experiments. `default_options_guard.h` is generated from it.
- Generated but checked-in: `configure` (autoconf), `src/config.h.in` (autoheader). Regenerate after editing `configure.ac`.
- Debug: set `DEBUG_TRACE 1` in `localoptions.h` to enable `-v`; `DEBUG_NOFORK 1` makes the server one-shot. Run the server with `dropbear -F -E` for foreground + stderr logging.
- Untracked `confdefs.h`/`conftest.*` in the root are configure leftovers, not source.

## Test / lint

- `make lint` runs `src/dropbear_lint.sh` (e.g. rejects `#ifdef DROPBEAR_*`; use `#if DROPBEAR_*`).
- `make check` = lint + `make -C test`, which builds a venv from `test/requirements.txt` and runs pytest (asyncssh-based) against `../dropbear` and `../dbclient`.
- Single test: from `test/`, `source venv/bin/activate; pytest --hostkey=fakekey --dbclient=../dbclient --dropbear=../dropbear -k <name> .` (`make -C test one` runs `-k exit`).
- Fuzzing: `fuzz/` holds libFuzzer harnesses; `make list-fuzz-targets`, `make fuzzstandalone` builds non-libFuzzer runners, `fuzzers_test.sh` replays the corpus. See `FUZZER-NOTES.md`.
- CI configs are in `.github/workflows/` (many configure-flag combinations; keep builds working with options disabled).

## Architecture

All code is in `src/`, with prefixes indicating role: `svr-*` server only, `cli-*` client only, `common-*` shared. `libtomcrypt/` and `libtommath/` are vendored upstream copies — avoid modifying them.

- **Session core**: `common-session.c` runs the main select/poll loop for both sides; `packet.c`/`process-packet.c` do packet framing, encryption and dispatch by message type; `svr-session.c`/`cli-session.c` hold the per-side state machines and packet-type tables.
- **Key exchange / algorithms**: `common-kex.c` plus `kex-*.c` (DH, ECDH, X25519, PQ hybrids sntrup761/mlkem768). Algorithm lists and priority order live in `common-algo.c`; ciphers/MACs/hostkeys in `chachapoly.c`, `gcm.c`, `rsa.c`, `dss.c`, `ecdsa.c`, `ed25519.c`, `sk-*.c`, `signkey.c`.
- **Auth**: `svr-auth.c` dispatches to `svr-authpasswd.c`, `svr-authpam.c`, `svr-authpubkey.c` (+ `svr-authpubkeyoptions.c` for authorized_keys options); client counterparts are `cli-auth*.c`.
- **Channels**: `common-channel.c` (generic channel + circular-buffer flow control, `circbuffer.c`), `common-chansession.c`/`svr-chansession.c`/`cli-chansession.c` for shells/exec/pty, plus tcp/stream/x11/agent forwarding in `*-tcpfwd.c`, `svr-streamfwd.c`, `svr-x11fwd.c`, `*-agentfwd.c`. `listener.c` tracks listening sockets.
- **Utilities**: `buffer.c` (all wire parsing/serialising goes through it), `dbutil.c`, `dbmalloc.c` (checked allocators), `netio.c`, `dbrandom.c`.
- **scp** (`scp.c`, `scpmisc.c`) is imported from OpenSSH and spawned by `dbclient` as its transport.
- `dbmulti.c` is the entry point for the multi-call binary; `fuzz/` harnesses link the real sources with wrapped fds (`fuzz-wrapfd.h`) and `DROPBEAR_FUZZ` hooks.

## Style (from DEVELOPING.md)

- Tabs for indentation; braces on the same line; **all `if` get braces**; `if (`, `for (`, `switch (` with a space.
- `snake_case` names. Old-compiler compatibility: declarations at the top of a scope, `/* */` comments only.
- Initialise pointers to NULL. Avoid pointer arithmetic; use the `buffer.h` API.
- Match the style of the file being edited.

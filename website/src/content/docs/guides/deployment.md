---
title: Deploy within current boundaries
description: Select Dexpot's interpreter-specific scheduler, size bounded admission, operate shutdown, and keep unsupported edge responsibilities outside the alpha framework.
---

**Status:** Dexpot is alpha and is not yet recommended for untrusted production traffic. Read [current boundaries](/current-boundaries/) before adoption. This guide explains shipped process behavior; it does not add TLS, middleware, authentication, proxy-header trust, or a hardened deployment mode.

## Select the serving model

The scheduler branch is selected when `serve()` starts, after application imports, from the actual GIL state. A free-threaded build whose GIL was enabled by an application dependency uses the GIL serving model. Later GIL changes are reported without switching the running scheduler; load dependencies before serving and restart to select a different mode. Configure environment values before starting the process (and before any importing launcher initializes Dexpot): admission-limit values are still read and validated during import.

| Runtime | Default model | Capacity and overload |
|---|---|---|
| Free-threaded CPython (GIL disabled) | One process; one thread per admitted connection | `DEXPOT_MAX_CONNECTIONS=1024` process-wide active-connection cap; excess admission receives 503 before creating a thread |
| CPython with the GIL enabled | Bounded pool of connection-owning threads | `DEXPOT_POOL=0` means automatic `CPU * 2 + 2`; `DEXPOT_MAX_QUEUE=2 * pool`; excess queued work receives 503 |
| CPython with the GIL enabled, POSIX workers | `DEXPOT_WORKERS=N` processes, each with its own bounded pool | Each worker sheds independently; the local capacities multiply across workers |

These limits bound admitted connections or queued work, not request rate or total memory. Each worker owns a keep-alive connection until it closes; idle live connections are not recycled through a shared queue. GIL-disabled execution remains single-process. Multiple workers require the GIL enabled, POSIX `fork` and `SO_REUSEPORT`.

The [worker-lifecycle diagram and text explanation](/execution-model/#worker-lifecycle) distinguish startup selection, macOS-only owner policy, completed-response CPU fairness, and FT capacity reclaimed after owner-thread exit. Linux keeps its existing scheduling path; no machine-wide power setting changes.

## Set and validate capacity

```bash
# GIL process; values are per process
DEXPOT_POOL=16 DEXPOT_MAX_QUEUE=32 dexpot serve main:app --host 127.0.0.1 --port 8000

# Free-threaded build: cap admitted connections
DEXPOT_MAX_CONNECTIONS=512 dexpot serve main:app --host 127.0.0.1 --port 8000

# Optional GIL-only POSIX fan-out
DEXPOT_WORKERS=4 DEXPOT_POOL=16 DEXPOT_MAX_QUEUE=32 dexpot serve main:app
```

`DEXPOT_POOL=0` requests automatic sizing. Negative pool values and nonpositive queue or connection caps fail during import, before the listener opens. `DEXPOT_WORKERS` defaults to one; values greater than one are rejected when the required POSIX facilities are unavailable. See the executable contract in [`app.py`](https://github.com/tugrulguner/dexpot/blob/main/src/dexpot/app.py) and [`test_http_hardening.py`](https://github.com/tugrulguner/dexpot/blob/main/tests/test_http_hardening.py).

## Own the network boundary

The server listens on loopback by default. Bind publicly only behind an explicitly configured TLS-terminating proxy or other network boundary that you operate. Dexpot itself does not terminate TLS, authenticate, implement middleware, or define a trusted proxy-header policy. Do not treat `X-Forwarded-*` values as trusted identity or client-address data without an external trust policy.

Configure `HttpLimits` to match the application rather than assuming that parser defaults fit every workload. Defaults are documented in the [HTTP boundary](/http-boundary/); limits and deadlines are positive and immutable. Dexpot supports validated `Content-Length`, not chunked transfer encoding. Unsupported `Expect` requests receive 417 before body reads; oversized inputs and deadline failures close the connection. HEAD responses contain no body after parsing, including error paths (admission can reject before the method is read).

### Try proxy access logs locally

The [loopback Caddy example](https://github.com/tugrulguner/dexpot/blob/main/examples/README.md#reverse-proxy-and-access-logs)
is included in the Dexpot 0.11.1 source release and runs with Dexpot 0.11.0 or newer.
It shows proxy-side JSON status and duration records for a
success, a validation rejection, and an unmatched route. The sample omits request
details and response headers from access logs. `Request.peer` still describes the
direct connection from Caddy to Dexpot. No forwarded-header policy or framework hook
is needed. This is a local HTTP diagnostic, not a production deployment recipe.

## Pair application resources

Requires dexpot 0.8.0 or newer. Register synchronous context-manager factories with
`app.lifespan(factory)` before serving. Each serving process acquires its resources before
accepting traffic and normally cleans them up in reverse order after handlers finish.
Partial startup failure unwinds acquired resources; a replacement worker acquires fresh ones.
GIL worker processes own independent resources, while FT threads share process-local resources.
Yielded values are not automatically injected into handlers. See the
[runnable lifecycle example](https://github.com/tugrulguner/dexpot/blob/main/examples/lifecycle.py)
and [full lifecycle contract](https://github.com/tugrulguner/dexpot/blob/main/examples/README.md#paired-application-lifecycle).

After the bounded drain deadline, surviving handlers retain their connections and resources.
A temporary finalizer cleans up after quiescence; context managers must support cleanup on a
different thread. Forced process termination can skip Python cleanup. This is not a guarantee
that arbitrary application cleanup finishes within a fixed time.

Lifecycle performance acceptance is scoped to the controlled Linux screen. macOS and
unrestricted performance remain unqualified; this release does not include the experimental
socket-I/O redesign.

## Stop and supervise

SIGINT and SIGTERM stop admission and allow active connections up to five seconds to drain. The GIL-mode supervisor restarts an unexpectedly exited worker. Multiprocess serving is POSIX-only; the current Windows configuration is single-process. Exercise process shutdown and listener closure in subprocess tests; serving in a helper thread is not a valid signal test. See [`test_multiprocess.py`](https://github.com/tugrulguner/dexpot/blob/main/tests/test_multiprocess.py).

For parser selection (`python`, `native`, `auto`) and framing rejection details, read [HTTP boundary](/http-boundary/). For route and handler limitations, see [current boundaries](/current-boundaries/).

[Download this guide as Markdown](/guides/deployment.md).

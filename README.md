# dexpot

<p align="center">
  <img src="https://raw.githubusercontent.com/tugrulguner/dexpot/main/assets/dexpot.png?wordmark-accent-1" alt="dexpot synchronous Python API framework" width="600">
</p>

<p align="center">Part of <a href="https://modepot.io/">ModePot</a>. &nbsp; <a href="https://dexpot.modepot.io/">Project website</a> &nbsp; <a href="https://tugrul.modepot.io/">Created by Tugrul Guner</a></p>

<p align="center">
  <strong>Synchronous APIs. GIL or free-threaded.</strong>
</p>

<p align="center">
  A synchronous Python API framework. Its bounded runtime lets applications adapt concurrency to the interpreter while keeping plain synchronous handlers on standard GIL and free-threaded CPython. It can parse request heads in Rust through an optional PyO3 extension.
</p>

<p align="center">
  <a href="https://github.com/tugrulguner/dexpot/actions/workflows/ci.yml"><img src="https://github.com/tugrulguner/dexpot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/dexpot/"><img src="https://img.shields.io/pypi/v/dexpot" alt="PyPI version"></a>
  <a href="https://pypi.org/project/dexpot/"><img src="https://img.shields.io/pypi/pyversions/dexpot" alt="Python versions"></a>
  <a href="https://discord.gg/u3AANZr6RG"><img src="https://img.shields.io/badge/Discord-Join%20ModePot-5865F2?logo=discord&amp;logoColor=white" alt="Join the ModePot Discord"></a>
  <a href="https://github.com/tugrulguner/dexpot/stargazers"><img src="https://img.shields.io/github/stars/tugrulguner/dexpot?style=flat" alt="GitHub stars"></a>
  <a href="https://github.com/tugrulguner/dexpot/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="MIT License"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#why-dexpot">Why dexpot</a> ·
  <a href="#execution-model">Execution model</a> ·
  <a href="#optional-rustpyo3-parser">Rust parser</a> ·
  <a href="#current-boundaries">Boundaries</a> ·
  <a href="#examples">Examples</a> ·
  <a href="#community">Community</a> ·
  <a href="#roadmap">Roadmap</a> ·
  <a href="#contributing">Contributing</a>
</p>

<p align="center">
  <a href="https://dexpot.modepot.io/quick-start/">Quick start</a> ·
  <a href="https://dexpot.modepot.io/playground/">Playground</a> ·
  <a href="https://dexpot.modepot.io/current-boundaries/">Current boundaries</a> ·
  <a href="https://dexpot.modepot.io/route-contract/">Deep docs</a>
</p>

<p align="center">
  <a href="docs/assets/dexpot-execution.png?v=127306a"><img src="docs/assets/dexpot-execution.png?v=127306a" alt="Conceptual overview of Dexpot's execution and scheduling architecture; the arrows are not a literal request sequence." width="960"></a>
</p>

<p align="center">Conceptual overview of Dexpot's execution architecture; not a literal request sequence.</p>

<p align="center">
  <a href="docs/assets/dexpot-worker-lifecycle.png?v=071-lifecycle-v1"><img src="docs/assets/dexpot-worker-lifecycle.png?v=071-lifecycle-v1" alt="Dexpot worker lifecycle: select the actual GIL mode at serve startup, scope macOS FT policy to connection owners, and reclaim capacity only after owner exit." width="960"></a>
</p>

<p align="center">Worker lifecycle in v0.7.1. Application imports precede scheduler selection; completed-response CPU fairness and owner exit preserve bounded capacity. <a href="https://dexpot.modepot.io/execution-model/#worker-lifecycle">Read the lifecycle step by step</a> or open the image at full size.</p>

dexpot is interpreter-adaptive and agent-ready. The same synchronous application adapts to
standard GIL and free-threaded execution, can use a compatible Rust parser on the request
hot path, and ships project-local skills so coding agents understand the framework's real
contract and runtime boundaries.

## Why dexpot

Most Python API frameworks were designed around a permanent GIL: async I/O in one process,
or several worker processes for CPU parallelism. Free-threaded CPython changes that tradeoff.
Threads can execute Python simultaneously and share normal in-process state.

dexpot supports both runtimes instead of optimizing for one and treating the other as a
compatibility mode. It uses bounded threads and optional process fan-out while the GIL is
enabled, then uses real parallel threads in one process when the GIL is disabled. The application
keeps the same plain synchronous handlers in both modes:

- **Plain synchronous handlers.** No `async def`, event loop, or coroutine bridge.
- **Compiled endpoint plans.** Route matching metadata, argument sources, path conversions,
  and msgspec codecs are prepared when a handler is registered.
- **Interpreter-adaptive scheduling.** With the GIL disabled, one process uses a real thread
  per connection, capped at 1,024 active connections by default. With the GIL enabled, a bounded
  handler pool provides fast 503 overload shedding and can fan out through `SO_REUSEPORT` workers.
  On macOS and Linux each pool shares one nonblocking socket-I/O owner; handlers retain their
  connection's worker thread across keep-alive requests. Windows retains its incumbent pool
  backend rather than imposing `select()`'s descriptor-set limit on configured pool sizes.
  The framework does not change the interpreter's GIL interval.
  A free-threaded build with its GIL enabled uses the GIL serving model too.
- **msgspec request bodies.** JSON decoding and validation happen together in compiled C
  codecs.
- **Optional Rust/PyO3 request-head parser.** A compatible `dexpot-native` installation
  handles request-line and header parsing while Python retains sockets, bounded accumulation,
  deadlines, bodies, routing, handlers, and scheduling.
- **A small, owned HTTP core.** Routing, parsing, scheduling, draining, and response writes
  are dexpot code—not a wrapper around another web framework.

dexpot is alpha software and is not yet recommended for untrusted production traffic. Its
socket core now fails closed on malformed framing and enforces request limits, but production
operations such as access logging, metrics, trusted-proxy policy, TLS guidance, middleware,
Automatic documentation UI, streaming, and authentication remain on the [roadmap](ROADMAP.md).
A bounded, opt-in OpenAPI export is described below.

## Quick start

### 1. Install

```bash
pip install "dexpot[cli]"
```

Dexpot v0.9.1 and newer require `msgspec>=0.20` on Python 3.14/3.14t; Python 3.12/3.13
retain `msgspec>=0.19`. Older v0.9.0
metadata does not enforce the Python 3.14 floor; install that release on 3.14 with
`pip install "dexpot[cli]==0.9.0" "msgspec>=0.20"`. Older decoders can silently omit
fields declared without postponed annotations. Generic-model support still follows the
installed interpreter and msgspec version; this correction does not add new schema support.

### 2. Define an application

Create `main.py`:

```python
import msgspec

from dexpot import Dex


class ItemIn(msgspec.Struct):
    name: str
    price: float


class ItemOut(msgspec.Struct):
    id: int
    name: str
    price: float


app = Dex()


@app.get("/items/{item_id}", response=ItemOut)
def get_item(item_id: int) -> ItemOut:
    return ItemOut(id=item_id, name=f"item-{item_id}", price=9.99)


@app.post("/items", body=ItemIn, response=ItemOut)
def create_item(item: ItemIn) -> tuple[int, ItemOut]:
    return 201, ItemOut(id=1, name=item.name, price=item.price)
```

The path capture is converted from text because `item_id` is annotated as `int`. The POST
body is decoded directly into `ItemIn`; malformed JSON or a validation failure returns 422.

### 3. Serve it

```bash
dexpot serve main:app --host 127.0.0.1 --port 8000
```

Call the real HTTP surface:

```bash
curl -s http://127.0.0.1:8000/items/7
curl -s -X POST http://127.0.0.1:8000/items \
  -H 'Content-Type: application/json' \
  -d '{"name":"keyboard","price":79.0}'
```

The responses are JSON:

```json
{"id":7,"name":"item-7","price":9.99}
```

```json
{"id":1,"name":"keyboard","price":79.0}
```

You can also run the file directly with `app.serve()`:

```python
if __name__ == "__main__":
    app.serve(host="127.0.0.1", port=8000)
```

### HTTP limits

Every connection enforces conservative defaults: an 8 KiB request line, 64 KiB request head,
100 headers, a 16 MiB body, a five-second idle read timeout, a ten-second absolute head
deadline, and a thirty-second absolute body deadline. Override them as one typed, immutable
policy rather than adding transport options to route decorators:

```python
from dexpot import Dex, HttpLimits

app = Dex(
    limits=HttpLimits(
        request_line_bytes=4 * 1024,
        header_bytes=32 * 1024,
        header_count=64,
        body_bytes=2 * 1024 * 1024,
        idle_read_seconds=10.0,
        head_read_seconds=15.0,
        body_read_seconds=60.0,
    )
)
```

Values must be positive, and the total request-head allowance must exceed the request-line
allowance. Oversized or timed-out requests receive a stable error and the connection closes.

### Optional Rust/PyO3 parser

The pure-Python request-head parser remains the behavioral reference and fallback. The
experimental `dexpot-native` subproject implements the same request-line, header, Host,
framing, and keep-alive semantics in Rust through a parser-only PyO3 extension. Python still owns
sockets, deadlines, bodies, pipelining, target decoding, routing, handlers, scheduling, and
worker supervision.

Backend selection happens once when dexpot is imported:

```bash
DEXPOT_HTTP_PARSER=python dexpot serve main:app  # force the Python reference parser
DEXPOT_HTTP_PARSER=native dexpot serve main:app  # require dexpot-native
DEXPOT_HTTP_PARSER=auto dexpot serve main:app    # compatible native, or Python if absent
```

`native` fails clearly when the extension is unavailable. The default `auto` mode falls back
only when the native module is absent; ABI and initialization failures remain visible. The
accelerator is not yet published, so installing or building it remains the opt-in decision.
Contributors can build it from
[`native/`](native/README.md); its wheel matrix, parity suite, and promotion gates are tracked
in [issue #18](https://github.com/tugrulguner/dexpot/issues/18).

## Route contract

Use `@app.get`, `@app.post`, `@app.put`, `@app.patch`, and `@app.delete`.

```python
@app.post(
    "/accounts/{account_id}/items",
    body=ItemIn,
    response=ItemOut,
)
def create_for_account(item: ItemIn, account_id: int) -> ItemOut:
    return ItemOut(id=account_id, name=item.name, price=item.price)
```

The handler signature does not have to mirror URL order. dexpot binds path captures by name.

Path annotations support only `str`, `int`, unannotated parameters, and `Any`.
Only `int` is converted; invalid integers return 422. Other supported captures remain strings.
`float`, `bool`, `Enum`, `Annotated`, unions, and explicit `None` are unsupported.
In dexpot 0.8.1 and newer, unsupported path annotations raise `TypeError` during registration
instead of silently receiving strings as they did in v0.8.0. This restriction does not apply
to JSON body or response schemas. To migrate, annotate raw captures as `str` and explicitly
validate/convert them in application code, or use a typed JSON body where appropriate.

### Explicit scalar input sources

Starting with Dexpot 0.10.0, bind repeated query keys with
`Annotated[list[str], Query("tag")]`: `?tag=python&tag=api` binds in wire order.
Scalar duplicates still return 422; `Request.query` stays raw.
See the [runnable filtering example](examples/repeated_query.py).

For dynamic names, `request.query_pairs()` decodes ordered pairs
on demand without changing `Request.query`. See [dynamic query filters](examples/decoded_query.py).

Starting with Dexpot 0.11.0, `request.cookie_pairs()` parses cookies on demand without
changing the normalized Cookie header or typed bindings. See the
[display preference example](examples/cookie_preferences.py).

Included in v0.9.0: typed query/header/cookie inputs.
From source containing this feature, declare an explicit `Annotated` source:

```python
from typing import Annotated
from dexpot import Cookie, Dex, Header, Query

app = Dex()

@app.get("/items")
def list_items(
    limit: Annotated[int, Query("limit")] = 20,
    *,
    request_id: Annotated[str, Header("x-request-id")],
    theme: Annotated[str, Cookie("theme")] = "light",
):
    return {"limit": limit, "request_id": request_id, "theme": theme}
```

Marked sources support exact `str`, `int`, finite `float`, and `bool` (ASCII true/false,
case-insensitive). Missing values use validated defaults or return 422; empty values are
present and never silently replaced by defaults. Repeated requested query/cookie names
return 422. Headers retain the parser's case-insensitive lookup and comma-folded values;
physical header duplicates cannot be distinguished after normalization. Header presence
alone is not authentication. This does not enable `Annotated` path captures or add path converters.

See [the full input contract](https://dexpot.modepot.io/route-contract/#typed-input-sources)
and [the runnable example](examples/typed_inputs.py) for decoding, strict lexical rules,
cookie framing, deterministic errors, and raw Request compatibility. Typed binding alone does not add DI or OpenAPI; opt-in export is a separate feature below.

### Opt-in OpenAPI export

Included in v0.9.0: OpenAPI export.
Create `Dex(openapi=True)` before declaring routes to capture OpenAPI 3.1 metadata at
registration. `app.openapi(title="Example API", version="development")` returns a detached
JSON-compatible document and freezes further registration after successful export. API
`info.version` is caller metadata, not the package version. Ordinary applications do not
load the exporter or capture schemas.

The export uses existing endpoint bindings and msgspec wire schemas, not fresh handler
introspection. It describes path/query/header/cookie aliases, required values, scalar defaults,
JSON bodies and declared response schemas. Runtime-selected statuses are not guessed: checked
responses include the declared payload or a detail error envelope; unchecked/raw response media
and shapes remain unspecified. Statuses 204/205/304 have no content. Query lexical rules,
normalized headers and strict cookies still govern requests; JSON Schema does not implement
those transport parsers.

There is no automatic endpoint, documentation UI, authentication/security inference or DI.
The caller chooses whether to save or serve the document. Exported defaults and docstrings are
public metadata: review them before serving the document. Unsupported schema/component names,
external/unresolved references, ignored OpenAPI headers (Accept, Content-Type, Authorization),
and contradictory templated paths fail instead of producing a misleading document.
Postponed schema field annotations containing calls are excluded for Struct, dataclass, attrs,
TypedDict and NamedTuple owners, including NewType wrappers, because re-evaluation can
disagree with an existing decoder. Construct constrained aliases eagerly (for example,
`Name = Annotated[str, msgspec.Meta(min_length=1)]`) and use `name: Name` in the Struct.
References must be statically resolvable: inherited class aliases and literal lookups in
built-in dictionaries/lists/tuples are supported. Opaque attribute getters/descriptors, custom subscriptions or
union operators, conditional type expressions and unresolved references reject rather than
silently skipping a schema. Literal payloads and literal Annotated metadata remain values.
For ordinary names in postponed model annotations, module bindings take precedence
over class-local aliases. Dexpot 0.11.1 and newer follow msgspec 0.23's rule for
PEP 695 type parameters: those parameters take precedence over same-named module
bindings, including in module-qualified forward references. With older msgspec
versions, the module binding takes precedence.
Generic-model availability still follows native interpreter/msgspec support.
Opaque module namespace getters, including replacement `__dict__` descriptors,
are rejected before the exporter reads their namespace.
Model metaclasses may not replace structural metadata readers (such as `__dict__`
or `__annotations__`) or native field/default metadata with opaque descriptors;
ordinary/native descriptors remain supported.
Custom fallback attribute getters cannot fabricate schema metadata; standard enum
attribute lookup remains supported.
Model annotations, referenced aliases, defaults and schema metadata must stay unchanged
from their first native/msgspec use. Captured models have weak, identity-based process-wide
fingerprints: later conflicting captures reject across routes and applications, while existing
snapshots remain intact. Declare a new model type for a new contract. The exporter cannot
reconstruct bindings from an external native cache created before its first capture; changing
a model in that unobserved interval is unsupported.

Dexpot treats the first parameter remaining after path, Request and explicit source bindings as the declared body, preserves Python signature order,
and supports keyword-only parameters, callable objects, classes, and `functools.partial`. Class
annotations use the effective constructor's namespace: metaclass `__call__` first, otherwise
`__new__` or `__init__` in MRO order (`__new__` wins on the same class), including
`functools.partialmethod` constructors. An explicit class
`__signature__` is a boundary; use concrete annotations or `annotation_locals` for its aliases.
Put default-only parameters after that body parameter. Every effective handler call must remain synchronous.
Registration fails before serving when:

- the handler is a coroutine, async generator, or detectable wrapped asynchronous callable;
- the callable signature cannot be inspected;
- a required parameter has no matching path capture, request body, or default;
- a path capture is not accepted by the handler;
- the handler uses `*args` or `**kwargs`; or
- another route already owns the same method and structural path shape.

For example, `GET /users/{id}` and `GET /users/{name}` conflict because only one can ever
match a request.

A handler may return a JSON-encodable value, a msgspec struct, or `(status, payload)`.
`response=T` strictly validates and projects JSON onto the declared public schema, including
pre-existing and nested Structs. Extra fields are removed by ordinary Struct schemas;
`forbid_unknown_fields=True` rejects them. Invalid output produces a sanitized 500 before
success headers or bytes are sent. `response=None` (the default) uses generic msgspec JSON
encoding without validation or filtering.

<p align="center">
  <a href="docs/assets/dexpot-response-contract.png?v=070-response-v1"><img src="docs/assets/dexpot-response-contract.png?v=070-response-v1" alt="For response=T, a handler result is schema-validated and projected to public fields before encoding and sending; malformed or non-finite output takes a sanitized 500 path before success bytes. response=None keeps generic encoding, and RawResponse is only for unchecked routes." width="960"></a>
</p>

<p align="center">The response-contract diagram shows checked projection, generic encoding, raw responses, and rejection paths.</p>

The diagram shows the response boundary, not a single-pass guarantee: schema-directed preparation preserves defaults and factory identity, and sets or native-only scalar schemas retain checked native fallbacks. Application factories are not called during registration; free-threaded macOS nested preparation completes before encoding or socket I/O. msgspec-compatible conversions apply rather than exact Python type identity. `Response` envelopes are shallowly immutable.

Checked output uses registration-compiled, schema-directed preparation to validate and
project an owned JSON representation before native encoding. Structs, records, lists, tuples,
mappings and Any combine field validation, defaults and privacy checks in that preparation.
Sets retain a native checked fallback for hashing and deduplication after child preparation;
remaining native-only scalar schemas also retain the checked fallback. This supports msgspec
constraints, aliases, defaults, tagged unions, enums,
bytes (base64), datetime and UUID strings. Strict conversion follows msgspec semantics
(for example, integers can satisfy floats); it does not require identical Python types.
`Any` retains arbitrary JSON fields and is not a privacy filter. Checked output rejects
non-finite floats (NaN and either infinity), including nested/optional/Any values and defaults.
Schemas containing custom types or `__post_init__`/`__attrs_post_init__` hooks are rejected at
registration, including nested schemas. Invalid static Struct and dataclass defaults and known builtin
factory defaults also fail at registration, including omitted defaults. Application factories
are not invoked during registration; their output is checked and projected before serialization,
including rejection of any Request context introduced by a factory. Unsupported
schema declarations fail atomically; this is not a promise to support every Python type.

Use immutable envelopes for explicit metadata:

```python
from dexpot import Response, RawResponse

# The body still follows the route's response=T policy.
created = Response({"name": "alice"}, status=201, headers=[("Set-Cookie", "a=1"),
                                                        ("Set-Cookie", "b=2")])
# RawResponse requires response=None and an immutable bytes body.
text = RawResponse(b"hello\n", content_type="text/plain; charset=utf-8")
empty = Response(status=204)
```

Headers are copied into an immutable snapshot; repeated pairs preserve duplicate headers.
Envelope immutability is shallow: a JSON body may still be mutable. Status must be an integer
(not bool) from 200 through 599. Headers are limited to 64 pairs and 16,384 encoded bytes;
names must be HTTP tokens and values Latin-1 without control characters. Framing and server
headers cannot be overridden: Content-Length, Transfer-Encoding, Connection, Keep-Alive,
Upgrade, Trailer, TE, Server and Proxy-Connection are reserved. Content-Type is also reserved;
JSON uses application/json and raw output uses `content_type` (nonempty, at most 256 characters).
Invalid envelopes raised inside handlers return sanitized 500 errors.

204 and 304 omit body bytes and Content-Length; 205 sends an empty body with Content-Length: 0.
`Response(status=204)` (also 205/304) explicitly skips the checked body requirement; otherwise
JSON bodies are validated before bodyless status suppression. `RawResponse()` sends zero bytes
with status 200. Raw output cannot bypass a checked route, even with a bodyless status.
Parsed HEAD responses remain bodyless; automatic GET-to-HEAD routing is not provided.
Existing `(status, payload)` returns retain their meaning and use the same checked policy.
The declared schema applies to returned payloads at every status, including error statuses.
Use `response=None` when returning differently shaped bodies that do not share a supported schema.

### Annotation namespaces

Route decorators never read caller locals. Postponed annotations resolve against the
original handler's module globals and captured closure bindings, including handlers using
`functools.wraps`. For annotation-only aliases local to a factory or class, pass an explicit
namespace on any route decorator:

```python
from __future__ import annotations
from dexpot import Dex


def build():
    from dexpot import Request as Context

    app = Dex()

    @app.get("/context", annotation_locals={"Context": Context})
    def context(request: Context):
        return {"method": request.method}

    return app
```

`annotation_locals` is shallow-copied when the decorator is created. Pass only the needed
bindings, not an entire frame's `locals()`. For delayed registration, retain and pass the
original alias bindings; Python does not preserve annotation-only locals after a factory
returns. Captured closure bindings take precedence over the supplied namespace, which takes
precedence over module globals. Unresolved parameter annotations fail registration with an
`annotation_locals` error, even when the parameter has a default. An explicit `body=` schema
continues to bind the first non-path, non-Request parameter without needing its annotation.
Annotations are resolved afresh for each registration, and `body=`/`response=` belong to that
route declaration rather than the handler function, so one handler can be reused safely across
applications with different route contracts.

### Request context

Dexpot 0.11.0 adds `request.peer`, the direct TCP peer as `(IP, port)`
or `None` when unavailable. [Try the local diagnostic](examples/request_peer.py).
Behind a proxy this is the proxy's endpoint; forwarded headers do not affect it.

Annotate a handler parameter with the public `Request` type to receive the parsed request
through the endpoint's precompiled direct-call path:

```python
from dexpot import Request


@app.post("/accounts/{account_id}/items", body=ItemIn)
def create_with_context(item: ItemIn, account_id: int, *, request: Request) -> dict:
    return {
        "account_id": request.params["account_id"],
        "method": request.method,
        "query": request.query,
        "same_body": request.body is item,
    }
```

`request.method` and `request.path` are decoded routing values. `request.params` contains the
decoded path-capture strings before handler type conversion, while `request.query` is the raw
query string and `request.headers` contains lowercase header names. `request.raw_body` retains
the received bytes; `request.body` is the same validated object passed to the declared body
parameter. The request object is frozen and GC-tracked. Handlers without a `Request` annotation
do not allocate one. Freezing prevents attribute reassignment; it does not deep-freeze the
request-local `params`, `headers`, or validated body values. Returning a Request directly is
always rejected. On Request-aware and checked routes, nested Request values in supported response containers
are also rejected. Explicit extraction of sensitive fields and nested, manually created Request
values returned by unchecked requestless handlers are outside the recursive guard.

## Execution model

dexpot binds its scheduler when `serve()` starts, after application loading, using the actual GIL state. A free-threaded build may have the GIL enabled (for example, after loading an incompatible native extension); startup diagnostics distinguish the build from the active GIL state. If an import changes GIL state after startup, dexpot keeps the selected scheduler and warns from the accept loop; restart after loading dependencies to select the new mode.

| Runtime | Default serving model | Overload behavior |
|---|---|---|
| Free-threaded CPython (GIL disabled) | One process; each admitted connection owns a thread | Active connections capped at 1,024 by default; excess connections receive 503 before thread creation |
| CPython with the GIL enabled | Bounded pool of `CPU * 2 + 2` connection-pinned handler threads; macOS/Linux share one socket-I/O owner per pool, Windows retains its connection-owner backend | Queue capped at `2 * pool`; excess connections receive 503 |
| CPython with the GIL enabled and `DEXPOT_WORKERS>1` | POSIX `SO_REUSEPORT` processes, each with its own bounded pool | Each worker sheds independently |

A worker owns a keep-alive connection until it closes. This avoids putting idle keep-alive
sockets back into a shared queue, where they can consume admission capacity and stall a
worker waiting for the next request.

Tune admission before the process imports dexpot:

```bash
# Set the free-threaded process-wide active-connection cap.
DEXPOT_MAX_CONNECTIONS=512 dexpot serve main:app

# Set the GIL thread pool and queue.
DEXPOT_POOL=16 DEXPOT_MAX_QUEUE=32 dexpot serve main:app
```

Use process fan-out on supported POSIX systems:

```bash
DEXPOT_WORKERS=4 dexpot serve main:app
```

`DEXPOT_WORKERS>1` requires POSIX `fork` and `SO_REUSEPORT`; dexpot rejects that setting on
unsupported platforms rather than pretending multiprocess serving is active. GIL-disabled
execution intentionally remains single-process because its threads can execute Python in
parallel. This restriction follows the active GIL state, not the interpreter build flag.

SIGINT and SIGTERM stop admission and allow active connections up to five seconds to drain.
The GIL supervisor restarts a worker that exits unexpectedly.

## Current architecture

Registration builds immutable `EndpointPlan` objects for handler binding, capture conversion,
and body and response codecs. When serving starts, dexpot freezes those endpoints into one
`ApplicationPlan` and a `RouterPlan` grouped by path length with parameter positions already
classified. Compilation happens before opening a listener, and late route registration fails
instead of silently diverging from the plan used by traffic.

Request processing consumes the same plan for literal and parameterized matching, 404/405
resolution, direct handler invocation, and response encoding without inspecting the handler again.

Parser selection is orthogonal to scheduling: each bounded request head uses a compatible
Rust/PyO3 `dexpot-native` installation in automatic mode, or the Python reference when the
native module is absent or Python mode is forced. A selected native adapter also preserves the
Python path for configured head limits beyond Rust's `usize` range. Incompatible or broken
native installations fail visibly. Python continues to own sockets, deadlines, bodies, and routing.

The interpreter changes admission and scheduling, not application code. Free-threaded
CPython gives each admitted connection its own thread in one process and sheds above the
configured process-wide cap. Standard GIL CPython uses a bounded pool, sheds above its queue
limit, and can add POSIX process fan-out. Both paths enforce the same HTTP limits and execute
the same compiled route, synchronous handler, and msgspec response pipeline shown above.

### Protocol and configuration policy

Once a request reaches parsing, HEAD responses never include body bytes, including parser and
handler errors; admission can reject an unread connection before its method is known. Automatic
GET-to-HEAD routing is not provided. Requests with an `Expect` header are rejected with 417 and connection close
before reading their body. Retry without `Expect` when appropriate.

`DEXPOT_POOL=0` retains automatic sizing. Negative pool sizes and nonpositive
`DEXPOT_MAX_QUEUE` or `DEXPOT_MAX_CONNECTIONS` values fail at import, before a listener can
open; zero queue or connection capacity is not a supported no-wait mode. These validation
rules apply in both interpreter modes.

## Current boundaries

The current alpha release has these boundaries:

- HTTP/1.0 and HTTP/1.1 requests with validated `Content-Length` framing are supported;
  transfer encodings, including chunked request bodies, are rejected and the connection closes.
- Request-line, total-header, header-count, and body limits plus idle and absolute head/body
  deadlines are enforced before request data can accumulate or drip indefinitely.
- Request targets are currently origin-form only (`/path?query`); absolute-form proxy targets
  are rejected during this alpha milestone.
- The optional native request-head parser is experimental. Automatic detection is the default,
  but it activates Rust only when a compatible separately installed extension is present;
  Python remains the reference and fallback.
- Routing distinguishes 404 from 405, returns `Allow` for method mismatches, percent-decodes
  UTF-8 paths safely, and treats duplicate or trailing slashes as distinct paths.
- Query strings and headers are parsed internally but are not yet injectable handler
  parameters.
- There is no middleware, automatic documentation UI or inferred security, authentication, TLS termination, streaming,
  WebSocket support, or proxy-header policy.
- Checked `response=T` validates output; `response=None` retains generic JSON encoding.
- Uncaught handler exceptions produce a stable public 500 body while the traceback is logged
  server-side. Structured logging and request IDs remain production-operations work.
- Multiprocess serving is POSIX-only. Windows users must use one process in the current
  release.

These are explicit roadmap items, not hidden features. See [ROADMAP.md](ROADMAP.md) for the
implementation order.

## Give your coding agent dexpot context

Install project-local guidance for Claude Code, Cursor, Windsurf, GitHub Copilot, Cline, or
OpenAI Codex:

```bash
# Auto-detect agents already configured in the project
dexpot add skills

# Or target one explicitly
dexpot add skills --agent claude
dexpot add skills --agent cursor
dexpot add skills --agent windsurf
dexpot add skills --agent copilot
dexpot add skills --agent cline
dexpot add skills --agent codex

# Install into another project
dexpot add skills --path ./my-api
```

The installed skill teaches the shipped route contract, msgspec body model, concurrency
modes, operational boundaries, and verification requirements. Shared Copilot and Codex
instruction files use a bounded managed block, so existing project guidance is preserved.

## CLI reference

```text
dexpot serve <module:attribute> [--host HOST] [--port PORT]
dexpot add skills [--agent AGENT] [--path DIRECTORY]
dexpot version
dexpot --version
```

The CLI extra is optional, so applications that call `Dex.serve()` directly do not need
Typer:

```bash
pip install dexpot          # framework runtime
pip install "dexpot[cli]"   # framework runtime + dexpot command
```

## Examples

Application resources can use synchronous `app.lifespan(factory)` context managers (requires dexpot 0.8.0 or newer). Factories are acquired once per serving process before traffic and normally cleaned up in reverse order after handlers finish. Shutdown waits for a bounded drain deadline; surviving handlers keep their connections and resources until quiescence. Deferred cleanup runs on a temporary lifecycle finalizer thread, not on a connection owner, so lifecycle managers must support cleanup from a different thread than acquisition. Deferred cleanup errors are logged and retained in lifecycle state; all registered exits are still attempted. Forced process termination may skip Python cleanup. GIL worker processes own separate resources, while free-threaded worker threads share process-local resources; see [the runnable lifecycle example](examples/README.md#paired-application-lifecycle).


The runnable progression under [`examples/`](examples/README.md) exercises the shipped framework
through its real socket server:

- [`response_policy.py`](examples/response_policy.py): checked projection, invalid output, custom
  headers, raw bytes, empty responses, and existing tuple returns;
- [`minimal.py`](examples/minimal.py): typed path capture and response;
- [`typed_crud.py`](examples/typed_crud.py): thread-safe shared state, typed JSON writes, and a
  complete create/read/update/delete lifecycle; and
- [`bounded_api.py`](examples/bounded_api.py): custom `HttpLimits`, 413/422 failures, 405
  method handling, and `/context` with an explicit factory-local annotation namespace; and
- [`lifecycle.py`](examples/lifecycle.py): paired process-scoped resource setup and cleanup.
- [`database.py`](examples/database.py): bounded process-local SQLite connections, exclusive
  leases and transactions using existing lifecycle APIs; demonstrates rollback and why an
  encoding failure after commit cannot undo a database write. Its source-checkout
  `--retry-demo` client recovers the original result using an operation ID committed with
  the write; conflicting ID reuse returns 409. No DI or new runtime API.

- [`outbound_io.py`](examples/outbound_io.py): one application-owned outbound HTTP slot,
  fixed loopback upstream, capped response reads, sanitized failures, timeout and recovery.
  It uses existing lifecycle APIs; a socket timeout is not cancellation or a whole-operation
  deadline. See the source-checkout walkthrough in `examples/README.md`.

Each example runs directly with `uv run python examples/<name>.py`, and the test suite launches
every example as a subprocess and validates its public HTTP behavior. Examples will continue to
grow only as middleware, schemas, deployment support, and other roadmap capabilities ship.

## Roadmap

The shipped foundation now includes the HTTP-hardening gate and the optional native
request-head seam. Remaining work is organized around four gates:

1. Consolidate the already-shipped request-aware response handling and output policy, then
   build on the shipped cookie and direct-peer views, and complete middleware and schemas;
2. publish reproducible GIL and free-threaded benchmarks with correctness parity; and
3. add production operations without replacing the synchronous execution model; and
4. grow runnable examples, testing support, deployment guidance, and stable extension points.

The detailed milestones and non-goals live in [ROADMAP.md](ROADMAP.md).

## Community

The [ModePot Discord](https://discord.gg/u3AANZr6RG) is the shared community for dexpot,
intpot, summonpot, and the rest of the project family. Join to discuss synchronous API
design, free-threaded Python, implementation questions, and real application use cases.

Use GitHub [issues](https://github.com/tugrulguner/dexpot/issues/new/choose) for
reproducible bugs and scoped feature proposals. Use
[Discussions](https://github.com/tugrulguner/dexpot/discussions) for durable project Q&A,
and Discord for exploratory design, early ideas, and cross-project help.

## Contributing

Start with [CONTRIBUTING.md](CONTRIBUTING.md), then read
[`docs/reviewing.md`](docs/reviewing.md) before opening a change. Useful contributions
include:

- executable examples under `examples/`;
- real-client HTTP acceptance tests and malformed-request coverage;
- reproducible `wrk` benchmarks that compare successful equivalent responses;
- parser, shutdown, and overload correctness;
- roadmap features with a focused issue and end-to-end tests; and
- documentation that clearly separates current behavior from planned architecture.

Open an issue before substantial handler, routing, parser, scheduler, protocol, or execution
contract work. Focused fixes, tests, documentation, and maintenance may be direct pull
requests when they do not introduce a new public contract.

Set up and run the complete local gate with:

```bash
uv sync --all-extras
make check
```

User-facing changes require a Towncrier fragment. See
[`changelog.d/README.md`](changelog.d/README.md).

## Support dexpot

- Run one of the checked-in examples and report any friction through the
  [issue forms](https://github.com/tugrulguner/dexpot/issues/new/choose).
- Share a real synchronous API or free-threaded Python use case in
  [Discussions](https://github.com/tugrulguner/dexpot/discussions) or the
  [ModePot Discord](https://discord.gg/u3AANZr6RG).
- If dexpot's execution model is useful to you, use the Star control on the
  [repository](https://github.com/tugrulguner/dexpot) so other Python developers can find it.

## License

MIT — see [LICENSE](LICENSE).

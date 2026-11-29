"""Smoke an installed dexpot distribution and every runnable example.

Run this with the Python interpreter from a clean environment containing the
built distribution. The example subprocesses start outside the repository and
with PYTHONPATH removed, so imports must resolve from that installed artifact.
"""

from __future__ import annotations

import http.client
import importlib.metadata
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
EXPECTED_EXAMPLES = {
    "bounded_api.py",
    "database.py",
    "minimal.py",
    "response_policy.py",
    "typed_crud.py",
    "lifecycle.py",
    "nested_responses.py",
    "typed_inputs.py",
    "openapi.py",
    "outbound_io.py",
    "repeated_query.py",
    "decoded_query.py",
    "cookie_preferences.py",
    "request_peer.py",
}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def _serve(example: Path, *, extra_env: dict[str, str] | None = None) -> Iterator[int]:
    port = _free_port()
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["DEXPOT_EXAMPLE_HOST"] = "127.0.0.1"
    env["DEXPOT_EXAMPLE_PORT"] = str(port)
    if extra_env:
        env.update(extra_env)
    with tempfile.TemporaryDirectory(prefix="dexpot-example-") as cwd:
        process = subprocess.Popen(
            [sys.executable, str(example)],
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                raise RuntimeError(
                    f"{example.name} exited during startup\nstdout={stdout!r}\nstderr={stderr!r}"
                )
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            process.kill()
            stdout, stderr = process.communicate()
            raise TimeoutError(
                f"{example.name} did not start\nstdout={stdout!r}\nstderr={stderr!r}"
            )

        try:
            yield port
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            if process.returncode != 0:
                stdout, stderr = process.communicate()
                raise RuntimeError(
                    f"{example.name} exited {process.returncode}\n"
                    f"stdout={stdout!r}\nstderr={stderr!r}"
                )


def _request(
    port: int,
    method: str,
    path: str,
    payload: object | None = None,
    *,
    raw: bytes | None = None,
    cookie: str | None = None,
) -> tuple[int, dict[str, str], Any]:
    body: bytes | None = raw
    headers: dict[str, str] = {}
    if cookie is not None:
        headers["Cookie"] = cookie
    if payload is not None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        headers["Content-Type"] = "application/json"

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        data = response.read()
        response_headers = {name.lower(): value for name, value in response.getheaders()}
    finally:
        connection.close()
    decoded = (
        (json.loads(data) if response_headers.get("content-type") == "application/json" else data)
        if data
        else None
    )
    return response.status, response_headers, decoded


def _check_cli() -> None:
    version = importlib.metadata.version("dexpot")
    executable = Path(sys.executable).with_name("dexpot")
    if os.name == "nt":
        executable = executable.with_suffix(".exe")
    if not executable.is_file():
        raise AssertionError(f"installed console script not found: {executable}")
    result = subprocess.run(
        [str(executable), "--version"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == f"dexpot {version}"


def _check_path_annotations() -> None:
    """Exercise registration against whichever distribution this interpreter imports."""
    from enum import Enum
    from typing import Annotated, Literal

    from dexpot import Dex

    class State(Enum):
        ACTIVE = "active"

    for annotation in (float, bool, State, Annotated[int, "id"], int | None, Literal["x"], None):
        app = Dex()

        def handler(value: Any) -> dict[str, str]:
            return {"value": str(value)}

        handler.__annotations__ = {"value": annotation}
        try:
            app.get("/values/{value}")(handler)
        except TypeError as error:
            assert "value" in str(error)
            assert "str" in str(error) and "int" in str(error)
        else:
            raise AssertionError(f"unsupported path annotation accepted: {annotation!r}")
        # A rejected declaration must not reserve even the same concrete route.
        handler.__annotations__ = {"value": str}
        app.get("/values/{value}")(handler)


def _check_minimal(path: Path) -> None:
    with _serve(path) as port:
        status, _headers, body = _request(port, "GET", "/items/7")
        invalid = _request(port, "GET", "/items/not-an-int")
        assert invalid[0] == 422
        assert _request(port, "GET", "/items/7")[2] == body
    assert status == 200
    assert body == {"id": 7, "name": "item-7", "price": 7.0}


def _check_crud(path: Path) -> None:
    with _serve(path) as port:
        assert _request(port, "GET", "/items/1")[2] == {
            "id": 1,
            "name": "starter",
            "price": 9.99,
        }
        created = _request(port, "POST", "/items", {"name": "keyboard", "price": 79.0})
        assert created[0] == 201
        assert created[2] == {"id": 2, "name": "keyboard", "price": 79.0}
        replaced = _request(
            port,
            "PUT",
            "/items/2",
            {"name": "keyboard-pro", "price": 99.0},
        )
        assert replaced[2] == {"id": 2, "name": "keyboard-pro", "price": 99.0}
        assert _request(port, "DELETE", "/items/2")[2] == {"deleted": 2}
        missing = _request(port, "GET", "/items/2")
        assert missing[0] == 404
        assert missing[2] == {"detail": "item not found"}


def _check_bounded(path: Path) -> None:
    with _serve(path) as port:
        assert _request(port, "GET", "/health")[2] == {"ok": True}
        assert _request(port, "POST", "/echo", {"text": "hello"})[2] == {"text": "hello"}
        assert _request(port, "POST", "/echo", raw=b"not-json")[0] == 422
        oversized = _request(port, "POST", "/echo", {"text": "x" * 100})
        assert oversized[0] == 413
        assert oversized[2] == {"detail": "request body too large"}
        wrong_method = _request(port, "POST", "/health")
        assert wrong_method[0] == 405
        assert wrong_method[1]["allow"] == "GET"


def _check_response_policy(path: Path) -> None:
    with _serve(path) as port:
        projected = _request(port, "GET", "/public")
        assert projected[0] == 201
        assert projected[2] == {"name": "alice"}
        assert projected[1]["set-cookie"] == "b=2"
        invalid = _request(port, "GET", "/invalid")
        assert invalid[0] == 500
        assert invalid[2] == {"detail": "internal server error"}
        raw = _request(port, "GET", "/raw")
        assert raw[2] == b"hello\n"
        assert raw[1]["content-type"] == "text/plain; charset=utf-8"
        empty = _request(port, "GET", "/empty")
        assert empty[0] == 204 and empty[2] is None
        assert "content-length" not in empty[1]
        legacy = _request(port, "GET", "/tuple")
        assert legacy[0] == 202 and legacy[2] == {"name": "legacy"}


def _check_nested_responses(path: Path) -> None:
    with _serve(path) as port:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            for endpoint in ("/catalog", "/invalid", "/nonfinite", "/catalog"):
                connection.request("GET", endpoint)
                response = connection.getresponse()
                payload = json.loads(response.read())
                if endpoint == "/catalog":
                    assert response.status == 200
                    assert payload == {
                        "items": [{"name": "tea", "quantity": 1, "price": 2.5}],
                        "note": "ready",
                    }
                else:
                    assert response.status == 500
                    assert payload == {"detail": "internal server error"}
        finally:
            connection.close()


def _check_lifecycle(path: Path) -> None:
    with _serve(path) as port:
        assert _request(port, "GET", "/health")[2] == {"ok": True}
        missing = _request(port, "GET", "/cache/example")
        assert missing[0] == 404
        stored = _request(port, "PUT", "/cache/example", {"value": "stored"})
        assert stored[0] == 200
        assert stored[2] == {"key": "example", "value": "stored"}
        assert _request(port, "GET", "/cache/example")[2] == stored[2]
        invalid = _request(port, "PUT", "/cache/example", {"value": 7})
        assert invalid[0] == 422
        assert _request(port, "GET", "/cache/example")[2] == stored[2]


def _check_typed_inputs(path: Path) -> None:
    with _serve(path) as port:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:

            def get(endpoint: str, headers: dict[str, str]) -> tuple[int, Any]:
                connection.request("GET", endpoint, headers=headers)
                response = connection.getresponse()
                return response.status, json.loads(response.read())

            headers = {"X-Request-ID": "smoke", "Cookie": "theme=dark"}
            status, payload = get("/items/drinks?limit=1&min_price=3", headers)
            assert status == 200 and [item["id"] for item in payload["items"]] == [2]
            assert payload["request_id"] == "smoke" and payload["theme"] == "dark"
            assert payload["include_archived"] is False and payload["min_price"] == 3.0
            active_socket = connection.sock
            for query, detail in (
                ("limit=", "query parameter 'limit': invalid"),
                ("limit=1&limit=2", "query parameter 'limit': repeated"),
                ("limit=1&limit=1", "query parameter 'limit': repeated"),
                ("limit=1&%6cimit=1", "query parameter 'limit': repeated"),
                ("limit=1&%6cimit=2", "query parameter 'limit': repeated"),
                ("include_archived=yes", "query parameter 'include_archived': invalid"),
                ("min_price=NaN", "query parameter 'min_price': invalid"),
            ):
                assert get("/items/drinks?" + query, headers) == (422, {"detail": detail})
            assert get("/items/drinks", {}) == (
                422,
                {"detail": "header parameter 'x-request-id': missing"},
            )
            assert get("/raw?value=%FF", {}) == (200, {"query": "value=%FF"})
            status, payload = get(
                "/items/drinks?offset=2&include_archived=TRUE", {"X-Request-ID": "next"}
            )
            assert status == 200 and [item["id"] for item in payload["items"]] == [3]
            assert payload["request_id"] == "next" and payload["theme"] == "light"
            assert connection.sock is active_socket
        finally:
            connection.close()


def _check_openapi(path: Path) -> None:
    with _serve(path) as port:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:

            def request(method: str, endpoint: str, data: Any = None) -> tuple[int, Any]:
                headers = {"X-Request-ID": "smoke"}
                body = None if data is None else json.dumps(data)
                if body is not None:
                    headers["Content-Type"] = "application/json"
                connection.request(method, endpoint, body=body, headers=headers)
                response = connection.getresponse()
                return response.status, json.loads(response.read())

            status, document = request("GET", "/openapi.json")
            assert status == 200 and document["openapi"] == "3.1.0"
            operation = document["paths"]["/items/{item_id}"]["post"]
            assert "200" not in operation["responses"] and "201" not in operation["responses"]
            assert "internal_note" not in json.dumps(document)
            active_socket = connection.sock
            assert request("POST", "/items/7?limit=2", {"name": "tea", "price": 3.5}) == (
                201,
                {
                    "id": 7,
                    "name": "tea",
                    "price": 3.5,
                    "limit": 2,
                    "request_id": "smoke",
                    "theme": "light",
                },
            )
            assert request("POST", "/items/7?limit=bad", {"name": "tea", "price": 3.5}) == (
                422,
                {"detail": "query parameter 'limit': invalid"},
            )
            assert request("GET", "/stats") == (200, 1)
            assert request("GET", "/openapi.json") == (200, document)
            assert connection.sock is active_socket
        finally:
            connection.close()
    with tempfile.TemporaryDirectory(prefix="dexpot-openapi-") as cwd:
        target = Path(cwd) / "openapi.json"
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        exported = subprocess.run(
            [sys.executable, str(path), "--export", str(target)],
            cwd=cwd,
            env=env,
            capture_output=True,
            timeout=10,
        )
        assert exported.returncode == 0, exported.stderr
        assert json.loads(target.read_bytes()) == document


def _check_database(path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="dexpot-database-") as directory:
        database = Path(directory) / "items.sqlite3"
        events = Path(directory) / "events.jsonl"
        env = {
            "DEXPOT_EXAMPLE_DB": str(database),
            "DEXPOT_EXAMPLE_POOL_SIZE": "1",
            "DEXPOT_EXAMPLE_EVENTS": str(events),
        }
        with _serve(path, extra_env=env) as port:
            created = _request(port, "POST", "/items", {"name": "kept", "price": 2.0})
            assert created[0] == 201
            item_id = created[2]["id"]
            assert _request(port, "GET", f"/items/{item_id}")[2] == created[2]
            before = events.read_text().count('"acquire"')
            assert _request(port, "POST", "/items", {"name": 2, "price": 1.0})[0] == 422
            assert events.read_text().count('"acquire"') == before
            for item_id_outside_range in ("9223372036854775808", "-9223372036854775809"):
                missing = _request(port, "GET", f"/items/{item_id_outside_range}")
                assert missing[0] == 404 and missing[2] == {"detail": "item not found"}
            assert events.read_text().count('"acquire"') == before
            assert _request(port, "POST", "/rollback", {"name": "discard", "price": 1.0})[0] == 409
            assert (
                _request(port, "POST", "/encoding-failure", {"name": "committed", "price": 3.0})[0]
                == 500
            )
            assert _request(port, "GET", f"/items/{item_id}")[0] == 200
        from contextlib import closing

        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("SELECT name FROM items ORDER BY id").fetchall() == [
                ("kept",),
                ("committed",),
            ]
        trace = [json.loads(line)["event"] for line in events.read_text().splitlines()]
        assert trace[0] == "open" and trace[-1] == "close"
        assert trace.count("acquire") == trace.count("release")
        assert trace.count("commit") == 2 and trace.count("rollback") == 1


def _check_database_retry(path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="dexpot-database-retry-") as directory:
        database = Path(directory) / "items.sqlite3"
        extra_env = {"DEXPOT_EXAMPLE_DB": str(database), "DEXPOT_EXAMPLE_POOL_SIZE": "2"}
        with _serve(path, extra_env=extra_env) as port:
            env = os.environ.copy()
            env.pop("PYTHONPATH", None)
            env.update(
                {
                    "DEXPOT_EXAMPLE_HOST": "127.0.0.1",
                    "DEXPOT_EXAMPLE_PORT": str(port),
                }
            )
            result = subprocess.run(
                [sys.executable, str(path), "--retry-demo"],
                cwd=directory,
                env=env,
                capture_output=True,
                timeout=15,
            )
            assert result.returncode == 0, (result.stdout, result.stderr)
            recovered = json.loads(result.stdout)
            assert recovered["first_status"] == 500 and recovered["retry_status"] == 201
            item = recovered["item"]
            payload = {
                "operation_id": recovered["operation_id"],
                "name": item["name"],
                "price": item["price"],
            }
            assert _request(port, "GET", f"/items/{item['id']}")[2] == item
            assert _request(port, "POST", "/retry-safe/items", payload)[0::2] == (201, item)
            assert (
                _request(port, "POST", "/retry-safe/items", {**payload, "name": "conflict"})[0]
                == 409
            )
        with _serve(path, extra_env=extra_env) as port:
            assert _request(port, "POST", "/retry-safe/items", payload)[0::2] == (201, item)
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("SELECT id, name, price FROM items").fetchall() == [
                (item["id"], item["name"], item["price"])
            ]


def _check_outbound(path: Path) -> None:
    with _serve(path) as port:
        assert _request(port, "GET", "/capacity")[2] == {"available": 1, "limit": 1}
        assert _request(port, "GET", "/ok")[2] == {
            "status": 200,
            "body": {"message": "local upstream"},
        }
        assert _request(port, "GET", "/upstream-error")[0::2] == (
            502,
            {"detail": "upstream unavailable"},
        )
        assert _request(port, "GET", "/malformed")[0::2] == (
            502,
            {"detail": "upstream unavailable"},
        )
        assert _request(port, "GET", "/slow")[0::2] == (504, {"detail": "upstream timeout"})
        # The socket timeout does not cancel the single-threaded teaching upstream.
        recovered = None
        for _ in range(8):
            recovered = _request(port, "GET", "/ok")
            if recovered[0] == 200:
                break
            assert recovered[0] == 504
        assert recovered is not None and recovered[0] == 200
        assert _request(port, "GET", "/oversized")[0::2] == (
            502,
            {"detail": "upstream unavailable"},
        )
        held = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            held.request("GET", "/hold")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if _request(port, "GET", "/capacity")[2]["available"] == 0:
                    break
            else:
                raise AssertionError("hold request never acquired its outbound slot")
            assert _request(port, "GET", "/ok")[0::2] == (
                503,
                {"detail": "outbound capacity exhausted"},
            )
            response = held.getresponse()
            assert response.status == 200 and json.loads(response.read()) == {"ok": True}
        finally:
            held.close()
        assert _request(port, "GET", "/ok")[0] == 200
        assert _request(port, "GET", "/capacity")[2] == {"available": 1, "limit": 1}


def _check_repeated_query(path: Path) -> None:
    with _serve(path) as port:
        cases = (
            ("/items", 200, {"items": ["tea", "bread", "soap"]}),
            ("/items?category=food&%63ategory=drinks", 200, {"items": ["tea", "bread"]}),
            ("/items?category=", 200, {"items": []}),
            (
                "/items?category=food&category=%FF",
                422,
                {"detail": "query parameter 'category': encoding"},
            ),
        )
        for endpoint, status, payload in cases:
            assert _request(port, "GET", endpoint)[0::2] == (status, payload)


def _check_decoded_query(path: Path) -> None:
    with _serve(path) as port:
        cases = (
            ("/items?category=drinks&category=food&%6Frigin=France", 200, {"items": ["bread"]}),
            ("/items?origin=%FF", 422, {"detail": "invalid query encoding"}),
            ("/items?other=France", 422, {"detail": "unknown filter"}),
        )
        for endpoint, status, payload in cases:
            assert _request(port, "GET", endpoint)[0::2] == (status, payload)


def _check_cookie_preferences(path: Path) -> None:
    with _serve(path) as port:
        for cookie, status, payload in (
            (None, 200, {"theme": "light"}),
            ('theme="dark"; unrelated=ignored', 200, {"theme": "dark"}),
            ("theme=dark; theme=light", 422, {"detail": "invalid theme preference"}),
            ('theme=dark; other="unfinished', 422, {"detail": "invalid cookie header"}),
        ):
            assert _request(port, "GET", "/preferences", cookie=cookie)[0::2] == (status, payload)


def _check_request_peer(path: Path) -> None:
    with _serve(path) as port:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.connect()
            assert connection.sock is not None
            expected = list(connection.sock.getsockname()[:2])
            connection.request("GET", "/peer", headers={"X-Forwarded-For": "192.0.2.22"})
            reply = connection.getresponse()
            assert reply.status == 200 and json.loads(reply.read()) == {"peer": expected}
        finally:
            connection.close()
        assert _request(port, "GET", "/double?n=4")[0::2] == (200, {"doubled": 8})
        assert _request(port, "GET", "/double?n=no")[0::2] == (
            422,
            {"detail": "query parameter 'n': invalid"},
        )


def main() -> None:
    discovered = {path.name for path in EXAMPLES.glob("*.py")}
    assert discovered == EXPECTED_EXAMPLES, discovered

    _check_cli()
    _check_path_annotations()
    _check_minimal(EXAMPLES / "minimal.py")
    _check_crud(EXAMPLES / "typed_crud.py")
    _check_bounded(EXAMPLES / "bounded_api.py")
    _check_response_policy(EXAMPLES / "response_policy.py")
    _check_nested_responses(EXAMPLES / "nested_responses.py")
    _check_typed_inputs(EXAMPLES / "typed_inputs.py")
    _check_openapi(EXAMPLES / "openapi.py")
    _check_lifecycle(EXAMPLES / "lifecycle.py")
    _check_database(EXAMPLES / "database.py")
    _check_database_retry(EXAMPLES / "database.py")
    _check_outbound(EXAMPLES / "outbound_io.py")
    _check_repeated_query(EXAMPLES / "repeated_query.py")
    _check_decoded_query(EXAMPLES / "decoded_query.py")
    _check_cookie_preferences(EXAMPLES / "cookie_preferences.py")
    _check_request_peer(EXAMPLES / "request_peer.py")
    print(
        f"installed dexpot {importlib.metadata.version('dexpot')} passed CLI and "
        f"HTTP smoke checks; examples inventory contains {len(discovered)} files"
    )


if __name__ == "__main__":
    main()

"""Run every public example through dexpot's real CLI-independent HTTP surface."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
EXPECTED_EXAMPLES = {
    "bounded_api.py",
    "database.py",
    "minimal.py",
    "typed_crud.py",
    "response_policy.py",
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


@contextlib.contextmanager
def _run_example(filename: str) -> Iterator[str]:
    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env["DEXPOT_EXAMPLE_HOST"] = "127.0.0.1"
    env["DEXPOT_EXAMPLE_PORT"] = str(port)
    process = subprocess.Popen(
        [sys.executable, str(EXAMPLES / filename)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            raise RuntimeError(
                f"{filename} exited during startup\nstdout={stdout!r}\nstderr={stderr!r}"
            )
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                break
        except OSError:
            time.sleep(0.05)
    else:
        process.kill()
        stdout, stderr = process.communicate()
        raise TimeoutError(f"{filename} did not start\nstdout={stdout!r}\nstderr={stderr!r}")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        assert process.returncode == 0


def test_example_inventory_is_intentional_and_compiles() -> None:
    examples = {path.name for path in EXAMPLES.glob("*.py")}
    assert examples == EXPECTED_EXAMPLES
    for filename in sorted(examples):
        source = (EXAMPLES / filename).read_text()
        compile(source, str(EXAMPLES / filename), "exec")


def test_caddy_example_logs_status_without_request_details(tmp_path: Path) -> None:
    binary = os.environ.get("DEXPOT_TEST_CADDY")
    if not binary:
        pytest.skip("set DEXPOT_TEST_CADDY to a Caddy executable")
    log = tmp_path / "access.jsonl"
    with _run_example("request_peer.py") as base, log.open("w+") as output:
        proxy_port = _free_port()
        env = dict(
            os.environ,
            DEXPOT_PROXY_PORT=str(proxy_port),
            DEXPOT_EXAMPLE_PORT=base.rsplit(":", 1)[1],
        )
        with subprocess.Popen(
            [
                str(Path(binary).resolve()),
                "run",
                "--config",
                str(EXAMPLES / "Caddyfile"),
                "--adapter",
                "caddyfile",
            ],
            cwd=tmp_path,
            env=env,
            stdout=output,
            stderr=subprocess.PIPE,
        ) as proxy:
            conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=2)
            try:
                deadline = time.monotonic() + 8
                while True:
                    try:
                        conn.connect()
                        break
                    except ConnectionRefusedError as exc:
                        if proxy.poll() is not None or time.monotonic() >= deadline:
                            raise RuntimeError("Caddy did not start") from exc
                        time.sleep(0.05)
                assert conn.sock is not None
                client_port = conn.sock.getsockname()[1]
                conn.request(
                    "GET",
                    "/peer?marker=demo-query",
                    headers={"X-Forwarded-For": "192.0.2.22", "X-Demo": "demo-header"},
                )
                reply = conn.getresponse()
                host, port = json.loads(reply.read())["peer"]
                assert reply.status == 200 and host == "127.0.0.1"
                assert type(port) is int and 0 < port <= 65535 and port != client_port
                conn.request("GET", "/double?n=no")
                reply = conn.getresponse()
                assert (reply.status, json.loads(reply.read())) == (
                    422,
                    {"detail": "query parameter 'n': invalid"},
                )
                conn.request("GET", "/missing")
                reply = conn.getresponse()
                assert (reply.status, json.loads(reply.read())) == (404, {"detail": "not found"})
            finally:
                conn.close()
                if proxy.poll() is None:
                    proxy.terminate()
                try:
                    _, stderr = proxy.communicate(timeout=8)
                except subprocess.TimeoutExpired:
                    proxy.kill()
                    proxy.communicate(timeout=2)
                    raise
            assert proxy.returncode == 0, stderr
        output.seek(0)
        raw = output.read()
    entries = [json.loads(line) for line in raw.splitlines()]
    assert [entry["status"] for entry in entries] == [200, 422, 404]
    for entry in entries:
        assert "request" not in entry and "resp_headers" not in entry
        assert entry["duration"] >= 0
    assert all(marker not in raw for marker in ("demo-query", "demo-header", "192.0.2.22"))


def test_peer_example_has_a_typed_query_for_the_proxy_demo() -> None:
    with (
        _run_example("request_peer.py") as base,
        httpx.Client(base_url=base, trust_env=False) as client,
    ):
        valid = client.get("/double?n=4")
        invalid = client.get("/double?n=no")
        assert (valid.status_code, valid.json()) == (200, {"doubled": 8})
        assert (invalid.status_code, invalid.json()) == (
            422,
            {"detail": "query parameter 'n': invalid"},
        )


def test_minimal_example_serves_typed_path_response() -> None:
    with _run_example("minimal.py") as base:
        response = httpx.get(f"{base}/items/7")
    assert response.status_code == 200
    assert response.json() == {"id": 7, "name": "item-7", "price": 7.0}


def test_typed_crud_example_runs_complete_lifecycle() -> None:
    with _run_example("typed_crud.py") as base:
        initial = httpx.get(f"{base}/items/1")
        context = httpx.get(f"{base}/context/7?source=example")
        created = httpx.post(f"{base}/items", json={"name": "keyboard", "price": 79.0})
        replaced = httpx.put(f"{base}/items/2", json={"name": "keyboard-pro", "price": 99.0})
        deleted = httpx.delete(f"{base}/items/2")
        missing = httpx.get(f"{base}/items/2")

    assert initial.json() == {"id": 1, "name": "starter", "price": 9.99}
    assert context.json() == {
        "method": "GET",
        "path": "/context/7",
        "params": {"item_id": "7"},
        "query": "source=example",
    }
    assert created.status_code == 201
    assert created.json() == {"id": 2, "name": "keyboard", "price": 79.0}
    assert replaced.json() == {"id": 2, "name": "keyboard-pro", "price": 99.0}
    assert deleted.json() == {"deleted": 2}
    assert missing.status_code == 404
    assert missing.json() == {"detail": "item not found"}


def test_bounded_api_example_validates_success_and_failure_paths() -> None:
    with _run_example("bounded_api.py") as base:
        health = httpx.get(f"{base}/health")
        context = httpx.get(f"{base}/context")
        assert context.status_code == 200
        assert context.json() == {"method": "GET"}
        echoed = httpx.post(f"{base}/echo", json={"text": "hello"})
        malformed = httpx.post(
            f"{base}/echo",
            content=b"not-json",
            headers={"Content-Type": "application/json"},
        )
        oversized = httpx.post(f"{base}/echo", json={"text": "x" * 100})
        wrong_method = httpx.post(f"{base}/health")

    assert health.json() == {"ok": True}
    assert echoed.json() == {"text": "hello"}
    assert malformed.status_code == 422
    assert oversized.status_code == 413
    assert oversized.json() == {"detail": "request body too large"}
    assert wrong_method.status_code == 405
    assert wrong_method.headers["allow"] == "GET"


def test_response_policy_example_covers_checked_and_explicit_responses() -> None:
    with _run_example("response_policy.py") as base, httpx.Client(base_url=base) as client:
        projected = client.get("/public")
        invalid = client.get("/invalid")
        raw = client.get("/raw")
        empty = client.get("/empty")
        legacy = client.get("/tuple")
    assert projected.status_code == 201
    assert projected.json() == {"name": "alice"}
    assert projected.headers.get_list("set-cookie") == ["a=1", "b=2"]
    assert invalid.status_code == 500
    assert invalid.json() == {"detail": "internal server error"}
    assert raw.content == b"hello\n"
    assert raw.headers["content-type"] == "text/plain; charset=utf-8"
    assert empty.status_code == 204
    assert empty.content == b""
    assert "content-length" not in empty.headers
    assert legacy.status_code == 202
    assert legacy.json() == {"name": "legacy"}


def test_lifecycle_example_serves_health() -> None:
    with _run_example("lifecycle.py") as base:
        response = httpx.get(f"{base}/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_outbound_example_executes_bounded_local_http_workflow() -> None:
    with _run_example("outbound_io.py") as base:
        assert httpx.get(f"{base}/capacity").json() == {"available": 1, "limit": 1}
        assert httpx.get(f"{base}/ok").json() == {
            "status": 200,
            "body": {"message": "local upstream"},
        }
        failed = httpx.get(f"{base}/upstream-error")
        assert failed.status_code == 502 and failed.json() == {"detail": "upstream unavailable"}
        malformed = httpx.get(f"{base}/malformed")
        assert malformed.status_code == 502 and malformed.json() == {
            "detail": "upstream unavailable"
        }
        slow = httpx.get(f"{base}/slow")
        assert slow.status_code == 504 and slow.json() == {"detail": "upstream timeout"}
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            held = executor.submit(httpx.get, f"{base}/hold")
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if httpx.get(f"{base}/capacity").json()["available"] == 0:
                    break
            else:
                raise AssertionError("hold request never acquired its lease")
            exhausted = httpx.get(f"{base}/ok")
            held.result(timeout=5)
        assert exhausted.status_code == 503 and exhausted.json() == {
            "detail": "outbound capacity exhausted"
        }
        recovered = httpx.get(f"{base}/ok")
        assert recovered.status_code == 200 and recovered.json()["body"] == {
            "message": "local upstream"
        }


def test_repeated_query_example_filters_over_http() -> None:
    with (
        _run_example("repeated_query.py") as base,
        httpx.Client(base_url=base, trust_env=False) as client,
    ):
        reply = client.get("/items?category=food&category=drinks")
        assert reply.status_code == 200
        assert reply.json() == {"items": ["tea", "bread"]}
        assert client.get("/items?category=").json() == {"items": []}


def test_decoded_query_example_supports_dynamic_filters() -> None:
    with (
        _run_example("decoded_query.py") as base,
        httpx.Client(base_url=base, trust_env=False) as client,
    ):
        reply = client.get("/items?category=drinks&category=food&%6Frigin=France")
        assert (reply.status_code, reply.json()) == (200, {"items": ["bread"]})
        invalid = client.get("/items?origin=%FF")
        assert (invalid.status_code, invalid.json()) == (422, {"detail": "invalid query encoding"})


def test_request_peer_example_ignores_forwarded_addresses() -> None:
    with (
        _run_example("request_peer.py") as base,
        httpx.Client(base_url=base, trust_env=False) as client,
    ):
        response = client.get("/peer", headers={"X-Forwarded-For": "192.0.2.22"})
        assert response.status_code == 200
        host, port = response.json()["peer"]
        assert host == "127.0.0.1" and type(port) is int and 0 < port <= 65535


def test_cookie_preferences_example_only_returns_supported_preferences() -> None:
    with (
        _run_example("cookie_preferences.py") as base,
        httpx.Client(base_url=base, trust_env=False) as client,
    ):
        reply = client.get("/preferences", headers={"Cookie": 'theme="dark"; unrelated=ignored'})
        assert (reply.status_code, reply.json()) == (200, {"theme": "dark"})
        invalid = client.get("/preferences", headers={"Cookie": "theme=dark; theme=light"})
        assert (invalid.status_code, invalid.json()) == (
            422,
            {"detail": "invalid theme preference"},
        )

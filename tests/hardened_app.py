from __future__ import annotations

import os
import sys
import threading

import msgspec

from dexpot import Dex, HttpLimits


class Echo(msgspec.Struct):
    value: str


app = Dex(
    limits=HttpLimits(
        request_line_bytes=128,
        header_bytes=8192,
        header_count=8,
        body_bytes=32,
        idle_read_seconds=float(os.environ.get("DEXPOT_TEST_IDLE_SECONDS", "0.25")),
        head_read_seconds=float(os.environ.get("DEXPOT_TEST_HEAD_SECONDS", "1.0")),
        body_read_seconds=float(os.environ.get("DEXPOT_TEST_BODY_SECONDS", "1.0")),
    )
)


@app.get("/health")
def health() -> dict[str, bool]:
    return {"ok": True}


@app.get("/runtime")
def runtime() -> dict[str, int]:
    fd_root = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
    return {
        "active_threads": threading.active_count(),
        "file_descriptors": len(os.listdir(fd_root)),
    }


@app.post("/echo", body=Echo)
def echo(item: Echo) -> Echo:
    return item


@app.get("/files/{name}")
def file_name(name: str) -> dict[str, str]:
    return {"name": name}


@app.get("/boom")
def boom() -> dict[str, bool]:
    raise RuntimeError("private-token-must-not-leak")


@app.get("/bad-status-string")
def bad_status_string() -> tuple[str, dict[str, bool]]:
    return "200", {"ok": True}


@app.get("/bad-status-range")
def bad_status_range() -> tuple[int, dict[str, bool]]:
    return 1000, {"ok": True}


@app.get("/no-content")
def no_content() -> tuple[int, dict[str, bool]]:
    return 204, {"ok": True}


@app.get("/reset-content")
def reset_content() -> tuple[int, dict[str, bool]]:
    return 205, {"ok": True}


@app.get("/not-modified")
def not_modified() -> tuple[int, dict[str, bool]]:
    return 304, {"ok": True}


if __name__ == "__main__":
    if "--dump-on-signal" in sys.argv:
        import faulthandler
        import signal

        faulthandler.register(signal.SIGUSR1, all_threads=True)
    app.serve(host="127.0.0.1", port=int(sys.argv[1]))

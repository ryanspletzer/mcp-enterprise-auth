"""Tests for limits that only the running HTTP server applies."""

import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent
HEADER_LIMIT = 64 * 1024


def dockerfile_command(port: int) -> list[str]:
    """The image's start command, on a loopback port."""
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text()
    match = re.search(r"^CMD (\[.*\])$", dockerfile, re.MULTILINE)
    assert match is not None
    command: list[str] = json.loads(match.group(1))
    command[0] = sys.executable
    command[command.index("--host") + 1] = "127.0.0.1"
    command[command.index("--port") + 1] = str(port)
    return command


def module_command(port: int) -> list[str]:
    """The app's own entry point, which reads the port from the environment."""
    return [sys.executable, "-m", "app.main"]


@pytest.fixture(params=[dockerfile_command, module_command])
def server_port(request: pytest.FixtureRequest) -> Iterator[int]:
    """Port of a real server, started in each way the project ships."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    env = {**os.environ, "MCP_SERVER_HOST": "127.0.0.1", "MCP_SERVER_PORT": str(port)}

    process = subprocess.Popen(  # noqa: S603 - the project's own start commands
        request.param(port),
        cwd=PROJECT_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                assert process.poll() is None, "the server exited while starting"
                assert time.monotonic() < deadline, "the server did not start"
                time.sleep(0.05)
        yield port
    finally:
        process.kill()
        process.wait()


def status_line(port: int, data: bytes) -> bytes:
    """Send raw bytes and return the status line of the reply."""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(data)
        return sock.recv(1024).split(b"\r\n")[0]


@pytest.mark.integration
@pytest.mark.security
@pytest.mark.slow
def test_request_headers_are_limited(server_port: int) -> None:
    """Headers that never end are refused instead of being kept in memory."""
    start = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n"
    # Just over the limit, so the server has read it all when it replies
    padding = b"a" * (HEADER_LIMIT + 1)

    assert status_line(server_port, start + b"\r\n") == b"HTTP/1.1 200 OK"
    assert status_line(server_port, start + b"X-Large: " + padding).startswith(b"HTTP/1.1 400")
    assert status_line(server_port, b"GET /" + padding).startswith(b"HTTP/1.1 400")

    # A bearer token far larger than Entra ID issues still fits
    large_token = b"Authorization: Bearer " + b"a" * (32 * 1024) + b"\r\n\r\n"
    assert status_line(server_port, start + large_token) == b"HTTP/1.1 200 OK"

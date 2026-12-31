"""Tests for logging configuration."""

import io
import logging
from collections.abc import Iterator

import pytest
import structlog

from app.config import Settings
from app.utils.logging import setup_logging

ERASE_LINES = "\x1b[1A\x1b[2K"
FORGED = "2026-01-01T00:00:00Z [info     ] auth_success"


@pytest.fixture
def log_output(
    request: pytest.FixtureRequest, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> Iterator[io.StringIO]:
    """Everything the server logs in the given format."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    output = io.StringIO()
    monkeypatch.setattr("sys.stdout", output)
    setup_logging(
        test_settings.model_copy(update={"LOG_FORMAT": request.param, "LOG_LEVEL": "INFO"})
    )
    yield output
    structlog.reset_defaults()
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.unit
@pytest.mark.security
@pytest.mark.parametrize("log_output", ["text", "json"], indirect=True)
@pytest.mark.parametrize(
    "value",
    [
        ERASE_LINES,
        "\x1b]52;c;ZXZpbA==\x07",
        "\x9b2J",
        f"kid\n{FORGED}",
        f"kid\r{FORGED}",
        "\u202eabc",
    ],
)
def test_logged_values_cannot_control_the_terminal(log_output: io.StringIO, value: str) -> None:
    """A value from a request stays on its own line, with nothing for a terminal to act on."""
    structlog.get_logger("test").info("dcr_request_received", client_name=value, uris=[value])

    # ConsoleRenderer's own colors are the only escape sequences allowed
    text = log_output.getvalue()
    assert value not in text
    assert text.count("\n") == 1
    for char in "\r\x07\x9b\u202e":
        assert char not in text
    assert "\x1b[1A" not in text
    assert "\x1b]" not in text


@pytest.mark.unit
@pytest.mark.security
@pytest.mark.parametrize("log_output", ["text"], indirect=True)
def test_exception_message_cannot_forge_a_log_line(log_output: io.StringIO) -> None:
    """A traceback keeps its lines, but none of them can pass for a log entry."""
    try:
        raise ValueError(f"bad crit\n{FORGED}{ERASE_LINES}")
    except ValueError:
        structlog.get_logger("test").error("jwt_validation_error", exc_info=True)

    first, *rest = log_output.getvalue().rstrip("\n").split("\n")
    assert "jwt_validation_error" in first
    assert any("ValueError: bad crit" in line for line in rest)
    assert all(line.startswith("    ") for line in rest)
    assert "\x1b[1A" not in log_output.getvalue()

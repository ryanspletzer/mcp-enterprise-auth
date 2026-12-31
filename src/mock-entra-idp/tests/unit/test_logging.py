"""Unit tests for logging configuration."""

from collections.abc import Iterator

import pytest
import structlog

from app.main import setup_logging


@pytest.fixture(autouse=True)
def restore_logging() -> Iterator[None]:
    """Undo the configuration made by a test."""
    yield
    structlog.reset_defaults()


@pytest.mark.unit
@pytest.mark.parametrize("log_format", ["console", "json"])
@pytest.mark.parametrize(
    "value", ["\x1b[1A\x1b[2K", "\x1b]52;c;ZXZpbA==\x07", "x\nlogin_success", "x\rlogin", "\x9b2J"]
)
def test_logged_values_cannot_control_the_terminal(
    capsys: pytest.CaptureFixture[str], log_format: str, value: str
) -> None:
    """A username stays on its own line, with nothing for a terminal to act on."""
    setup_logging("INFO", log_format)

    structlog.get_logger().info("login_attempt", username=value)

    output = capsys.readouterr().out
    assert value not in output
    assert output.count("\n") == 1
    assert "login_attempt" in output

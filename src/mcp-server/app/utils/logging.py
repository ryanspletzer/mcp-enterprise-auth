"""Logging configuration for MCP server."""

import logging
import sys
import textwrap
from typing import Any, Protocol, cast

import structlog
from pythonjsonlogger import jsonlogger
from structlog.typing import EventDict, WrappedLogger

from app.config import Settings


class StructuredLogger(Protocol):
    """Protocol for structured logger interface.

    Provides type hints for structlog logger methods.
    """

    def debug(self, event: str, **kwargs: Any) -> None:
        """Log a debug message."""
        ...

    def info(self, event: str, **kwargs: Any) -> None:
        """Log an info message."""
        ...

    def warning(self, event: str, **kwargs: Any) -> None:
        """Log a warning message."""
        ...

    def error(self, event: str, **kwargs: Any) -> None:
        """Log an error message."""
        ...

    def critical(self, event: str, **kwargs: Any) -> None:
        """Log a critical message."""
        ...

    def exception(self, event: str, **kwargs: Any) -> None:
        """Log an exception with traceback."""
        ...


def _escape(text: str, keep: str = "") -> str:
    """Escape characters that a terminal would not print as they are."""
    return "".join(
        char if char.isprintable() or char in keep else char.encode("unicode_escape").decode()
        for char in text
    )


def escape_control_characters(
    _logger: WrappedLogger, _method: str, event_dict: EventDict
) -> EventDict:
    """Stop logged values from controlling the terminal or forging log lines.

    Values can come from callers without a token. ConsoleRenderer prints most strings
    as they are, terminal escape sequences included. It must run after format_exc_info.

    Tracebacks keep their line breaks, but every line is indented,
    so a line break in an exception message cannot start a line that looks like a log entry.
    """
    for key, value in event_dict.items():
        if not isinstance(value, str):
            continue
        if key in ("exception", "stack"):
            event_dict[key] = textwrap.indent(
                _escape(value, keep="\n\t"), "    ", predicate=lambda _line: True
            )
        else:
            event_dict[key] = _escape(value)
    return event_dict


def setup_logging(settings: Settings) -> None:
    """Set up structured logging.

    Args:
        settings: Application settings
    """
    # Configure log level
    log_level = getattr(logging, settings.LOG_LEVEL)

    # Remove existing handlers
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    # Create handler
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(log_level)

    formatter: logging.Formatter
    if settings.LOG_FORMAT == "json":
        # JSON formatter for production
        formatter = jsonlogger.JsonFormatter(
            fmt="%(asctime)s %(name)s %(levelname)s %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    else:
        # Text formatter for development
        formatter = logging.Formatter(
            fmt="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    handler.setFormatter(formatter)

    # Configure root logger
    root_logger.setLevel(log_level)
    root_logger.addHandler(handler)

    # Configure structlog
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            # JSON escapes control characters itself
            *(
                [structlog.processors.JSONRenderer()]
                if settings.LOG_FORMAT == "json"
                else [escape_control_characters, structlog.dev.ConsoleRenderer()]
            ),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    # Suppress noisy loggers
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def get_logger(name: str) -> StructuredLogger:
    """Get a structured logger instance.

    Args:
        name: Logger name (usually __name__)

    Returns:
        Structured logger instance with type hints for IDE support
    """
    return cast(StructuredLogger, structlog.get_logger(name))

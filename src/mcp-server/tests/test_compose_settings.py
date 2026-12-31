"""Tests that the Docker Compose setup passes the server's settings on."""

import re
from pathlib import Path

import pytest

from app.config import Settings

COMPOSE_FILE = Path(__file__).parents[3] / "docker-compose.yml"

NOT_PASSED_ON = {
    # Used by the example clients, not by the server
    "CONFIDENTIAL_CLIENT_ID",
    "CONFIDENTIAL_CLIENT_SECRET",
    "SERVICE_PRINCIPAL_CLIENT_ID",
    "SERVICE_PRINCIPAL_CLIENT_SECRET",
    # The Compose health check uses the default path
    "ENABLE_HEALTH_CHECK",
    "HEALTH_CHECK_PATH",
    "READINESS_CHECK_PATH",
    # Not read by the server
    "REDIS_PASSWORD",
    "REVOCATION_CACHE_TTL_SECONDS",
    "UVICORN_TIMEOUT",
    "UVICORN_WORKERS",
    # Other deployments
    "AGENTCORE_API_KEY",
    "AGENTCORE_PATH_PREFIX",
    "AWS_REGION",
    "CLOUDWATCH_LOG_GROUP",
    "ENABLE_XRAY",
}


@pytest.mark.unit
@pytest.mark.security
def test_compose_passes_every_setting_on() -> None:
    """A setting in .env that Compose drops is ignored without a warning."""
    server = COMPOSE_FILE.read_text().split("\n  mcp-server:\n")[1].split("\n  redis:\n")[0]
    passed_on = set(re.findall(r"^      - ([A-Z_]+)(?:=.*)?$", server, re.MULTILINE))

    assert set(Settings.model_fields) - passed_on == NOT_PASSED_ON

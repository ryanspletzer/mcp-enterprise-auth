"""Tests for the generate_uuid tool."""

import uuid

import pytest

from app.mcp.tools import generate_uuid_tool


@pytest.mark.unit
@pytest.mark.security
def test_version_1_does_not_disclose_the_mac_address() -> None:
    """The node is random and marked as such, not this host's hardware address."""
    nodes = set()
    for _ in range(3):
        text = generate_uuid_tool({"version": 1}).content[0].text
        assert text is not None
        generated = uuid.UUID(text.rsplit(" ", 1)[1])
        assert generated.version == 1
        assert generated.node & (1 << 40)
        assert generated.node != uuid.getnode()
        nodes.add(generated.node)
    assert len(nodes) == 3

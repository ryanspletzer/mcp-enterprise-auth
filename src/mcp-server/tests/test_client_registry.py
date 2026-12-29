"""Tests for DCR client registry redirect URI validation."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.config import Settings
from app.dcr.client_detector import ClientType
from app.dcr.client_registry import ClientRegistry

REGISTRY = ClientRegistry(
    Settings(
        ENTRA_TENANT_ID="test-tenant-id",
        MCP_SERVER_APP_ID="api://test-mcp-server",
        REQUIRED_SCOPE="test.read test.write",
        REQUIRED_ROLE="Test.ReadWrite.All",
        VSCODE_CLIENT_ID="vscode-client-id",
        CLAUDE_DESKTOP_CLIENT_ID="claude-desktop-client-id",
        CLAUDE_CODE_CLIENT_ID="claude-code-client-id",
        CHATGPT_CLIENT_ID="chatgpt-client-id",
        GENERIC_CLIENT_ID="generic-client-id",
    )
)

CLIENT_TYPES = st.sampled_from(sorted(REGISTRY.client_mapping, key=lambda ct: ct.value))
PORTS = st.integers(min_value=0, max_value=65535).map(str)


def allowed_patterns(client_type: ClientType) -> list[str]:
    patterns: list[str] = REGISTRY.client_mapping[client_type]["redirect_uris"]
    return patterns


def is_port(text: str) -> bool:
    return text.isascii() and text.isdigit() and 1 <= len(text) <= 5


def matches_by_definition(pattern: str, uri: str) -> bool:
    """Whether uri is pattern with its one * replaced by a port number.

    Written without regular expressions, so it cannot share a mistake
    with the implementation it checks.
    """
    if "*" not in pattern:
        return uri == pattern
    prefix, suffix = pattern.split("*")
    return (
        len(uri) > len(prefix) + len(suffix)
        and uri.startswith(prefix)
        and uri.endswith(suffix)
        and is_port(uri[len(prefix) : len(uri) - len(suffix)])
    )


@st.composite
def valid_uris(draw: st.DrawFn, client_type: ClientType) -> str:
    """A redirect URI the client type is allowed to use."""
    pattern = draw(st.sampled_from(allowed_patterns(client_type)))
    return pattern.replace("*", draw(PORTS))


# The characters a loose pattern is most likely to let through.
SUSPECT_TEXT = st.one_of(
    st.sampled_from(["\n", "\r\n", ".", "x", "/", "@", "#", "?", ":", "٣", "0", " ", ""]),
    st.text(max_size=2),
)
# Decimal digits of every script, and port-like text that is not a port.
PORT_LIKE = st.one_of(
    st.text(alphabet=st.characters(categories=["Nd"]), max_size=7),
    st.sampled_from(["", "-1", "+80", "80 ", "8_0", "0x50", "80.0", "*"]),
)


@st.composite
def near_misses(draw: st.DrawFn, client_type: ClientType) -> str:
    """An allowed redirect URI changed in a way a loose pattern could let through."""
    pattern = draw(st.sampled_from(allowed_patterns(client_type)))
    uri = pattern.replace("*", draw(st.one_of(PORTS, PORT_LIKE)))
    change = draw(st.sampled_from(["none", "punctuation", "append", "prepend", "edit"]))
    if change == "punctuation":
        # one of the characters a regular expression gives a meaning to
        marks = [i for i, c in enumerate(uri) if not c.isalnum()]
        at = draw(st.sampled_from(marks))
        uri = uri[:at] + draw(SUSPECT_TEXT) + uri[at + 1 :]
    elif change == "append":
        uri += draw(SUSPECT_TEXT)
    elif change == "prepend":
        uri = draw(SUSPECT_TEXT) + uri
    elif change == "edit":
        at = draw(st.integers(min_value=0, max_value=len(uri)))
        removed = draw(st.integers(min_value=0, max_value=1))
        uri = uri[:at] + draw(SUSPECT_TEXT) + uri[at + removed :]
    return uri


@pytest.mark.unit
@pytest.mark.dcr
@pytest.mark.security
class TestValidateRedirectUri:
    """Test ClientRegistry.validate_redirect_uri."""

    @given(data=st.data(), client_type=CLIENT_TYPES)
    def test_allowed_uri_is_accepted(self, data: st.DataObject, client_type: ClientType) -> None:
        """Every allowed pattern is accepted with any port number in place of *."""
        uri = data.draw(valid_uris(client_type))
        assert REGISTRY.validate_redirect_uri(client_type, uri) == (True, None)

    @settings(max_examples=500)
    @given(data=st.data(), client_type=CLIENT_TYPES)
    def test_accepted_uri_is_an_allowed_pattern_with_a_port(
        self, data: st.DataObject, client_type: ClientType
    ) -> None:
        """A URI is accepted exactly when it is an allowed pattern with a port for *."""
        uri = data.draw(st.one_of(near_misses(client_type), st.text(max_size=20)))
        expected = any(
            matches_by_definition(pattern, uri) for pattern in allowed_patterns(client_type)
        )
        is_valid, error = REGISTRY.validate_redirect_uri(client_type, uri)
        assert is_valid == expected, repr(uri)
        assert (error is None) == is_valid

    @pytest.mark.parametrize(
        "uri",
        [
            # an unescaped dot in the pattern would match any character
            "http://127x0y0z1:8080/callback",
            # $ with match() accepts a trailing newline
            "http://localhost:8080/callback\n",
            # \\d matches digits outside ASCII
            "http://localhost:٨٠٨٠/callback",
            "http://localhost:/callback",
            # the pattern itself is not a URI
            "http://localhost:*/callback",
            "http://localhost:8080/callback/extra",
            "http://localhost:8080@evil.example/callback",
            "https://localhost:8080/callback",
            "http://localhost.evil.example:8080/callback",
        ],
    )
    def test_lookalike_uri_is_rejected(self, uri: str) -> None:
        """URIs that resemble a loopback callback are rejected."""
        is_valid, error = REGISTRY.validate_redirect_uri(ClientType.CLAUDE_CODE, uri)
        assert not is_valid
        assert error == "Redirect URI not allowed for Claude Code MCP Client"

    def test_unknown_client_type_is_rejected(self) -> None:
        """A client type missing from the mapping is rejected with an error."""
        registry = ClientRegistry(REGISTRY.settings)
        del registry.client_mapping[ClientType.CHATGPT]
        is_valid, error = registry.validate_redirect_uri(
            ClientType.CHATGPT, "https://chat.openai.com/mcp/callback"
        )
        assert not is_valid
        assert error is not None

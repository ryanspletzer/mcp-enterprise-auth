"""Property tests for DCR client detection.

Each piece of evidence here is built to point at one client type, so the
expected answer is known by construction: the redirect URI decides first,
then the User-Agent, then the client name, and nothing else decides at all.
"""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.dcr.client_detector import ClientDetector, ClientType

DETECTOR = ClientDetector()
KNOWN = [ClientType.VSCODE, ClientType.CLAUDE_DESKTOP, ClientType.CLAUDE_CODE, ClientType.CHATGPT]
TYPES = st.sampled_from(KNOWN)

PATHS = st.from_regex(r"[a-z0-9._/-]{0,20}", fullmatch=True)
PORTS = st.integers(min_value=0, max_value=99999).map(str)


def cased(text: str) -> st.SearchStrategy[str]:
    return st.sampled_from([text, text.upper(), text.title()])


def uris(client_type: ClientType) -> st.SearchStrategy[str]:
    """Redirect URIs that belong to one client type."""
    return {
        ClientType.VSCODE: st.builds(
            "{}://{}".format, st.sampled_from(["vscode", "VSCode", "vscode-insiders"]), PATHS
        ),
        ClientType.CLAUDE_DESKTOP: st.builds(
            "{}://{}".format, st.sampled_from(["claude", "Claude"]), PATHS
        ),
        ClientType.CLAUDE_CODE: st.builds(
            "http://{}:{}/callback".format, st.sampled_from(["localhost", "127.0.0.1"]), PORTS
        ),
        ClientType.CHATGPT: st.builds(
            "{}://chat.openai.com/{}".format, st.sampled_from(["https", "http"]), PATHS
        ),
    }[client_type]


USER_AGENTS = {
    ClientType.VSCODE: ["vscode/1.96.0", "Visual Studio Code 1.96", "Mozilla/5.0 VSCode/1.96"],
    ClientType.CLAUDE_DESKTOP: ["Claude-Desktop/1.2", "Anthropic Desktop 0.9"],
    ClientType.CLAUDE_CODE: ["claude-code/2.1.0", "Claude CLI 2.1", "anthropic-cli/1.0"],
    ClientType.CHATGPT: ["ChatGPT-User/1.0", "OpenAI-MCP/1.0"],
}
CLIENT_NAMES = {
    ClientType.VSCODE: ["VSCode MCP", "Visual Studio Code", "My VS Code client"],
    ClientType.CLAUDE_DESKTOP: ["Claude Desktop", "desktop app by claude"],
    ClientType.CLAUDE_CODE: ["Claude Code", "claude cli"],
    ClientType.CHATGPT: ["ChatGPT", "OpenAI connector"],
}
# Evidence that points at no client type.
NO_URI = st.sampled_from(
    [None, "", "https://app.example.com/callback", "myapp://callback", "localhost:8080/callback"]
)
NO_USER_AGENT = st.sampled_from([None, "", "Mozilla/5.0", "curl/8.4.0", "python-httpx/0.28.1"])
NO_NAME = st.sampled_from([None, "", "My MCP Client", "inspector", "Cursor"])
ANY_USER_AGENT = st.one_of(
    NO_USER_AGENT, st.sampled_from([ua for uas in USER_AGENTS.values() for ua in uas])
)
ANY_NAME = st.one_of(
    NO_NAME, st.sampled_from([name for names in CLIENT_NAMES.values() for name in names])
)
TEXT = st.one_of(st.none(), st.text(max_size=40))


@pytest.mark.unit
@pytest.mark.dcr
class TestClientDetectionProperties:
    """Test ClientDetector over generated request metadata."""

    @given(st.data(), TYPES, ANY_USER_AGENT, ANY_NAME)
    def test_the_redirect_uri_decides_first(
        self, data: st.DataObject, client_type: ClientType, user_agent: str | None, name: str | None
    ) -> None:
        """A redirect URI of one client type wins over any User-Agent and name."""
        uri = data.draw(uris(client_type))
        assert DETECTOR.detect(uri, user_agent, name) == client_type

    @given(st.data(), TYPES, NO_URI, ANY_NAME)
    def test_the_user_agent_decides_when_the_redirect_uri_does_not(
        self, data: st.DataObject, client_type: ClientType, uri: str | None, name: str | None
    ) -> None:
        """Without a telling redirect URI, the User-Agent wins over any name."""
        user_agent = data.draw(st.sampled_from(USER_AGENTS[client_type]).flatmap(cased))
        assert DETECTOR.detect(uri, user_agent, name) == client_type

    @given(st.data(), TYPES, NO_URI, NO_USER_AGENT)
    def test_the_client_name_decides_last(
        self, data: st.DataObject, client_type: ClientType, uri: str | None, user_agent: str | None
    ) -> None:
        """The client name is used when neither of the others tells."""
        name = data.draw(st.sampled_from(CLIENT_NAMES[client_type]).flatmap(cased))
        assert DETECTOR.detect(uri, user_agent, name) == client_type

    @given(NO_URI, NO_USER_AGENT, NO_NAME)
    def test_no_evidence_means_the_generic_client(
        self, uri: str | None, user_agent: str | None, name: str | None
    ) -> None:
        """Metadata that points nowhere falls back to the generic client, with no confidence."""
        assert DETECTOR.detect(uri, user_agent, name) == ClientType.GENERIC
        assert DETECTOR.get_confidence_score(uri, user_agent, name) == (ClientType.GENERIC, 0.0)

    @given(
        st.sampled_from(["localhost", "127.0.0.1"]),
        PORTS,
        st.sampled_from(["/", "?code=1", "#x", "/../admin", "\n", " ", "back", ".evil.example"]),
        NO_USER_AGENT,
        NO_NAME,
    )
    def test_a_loopback_lookalike_is_not_claude_code(
        self, host: str, port: str, extra: str, user_agent: str | None, name: str | None
    ) -> None:
        """Only the exact loopback callback counts; anything added to it does not."""
        uri = f"http://{host}:{port}/callback{extra}"
        assert DETECTOR.detect(uri, user_agent, name) == ClientType.GENERIC

    @given(
        st.sampled_from(
            [
                "http://localhost.evil.example:{}/callback",
                "http://evil.example/http://localhost:{}/callback",
                "https://localhost:{}/callback",
                "http://localhost:{}0000000/callback",
                "http://localhost:{}/callback/more",
                "http://127.0.0.1.evil.example:{}/callback",
                "http://127a0b0c1:{}/callback",
            ]
        ),
        PORTS,
    )
    def test_another_host_dressed_as_loopback_is_not_claude_code(
        self, shape: str, port: str
    ) -> None:
        """A host that merely contains the loopback name, or a longer port, is refused."""
        assert DETECTOR.detect(shape.format(port)) == ClientType.GENERIC

    @given(TEXT, TEXT, TEXT)
    def test_detection_and_confidence_agree_on_any_input(
        self, uri: str | None, user_agent: str | None, name: str | None
    ) -> None:
        """Both entry points name the same client, and only a generic one scores zero."""
        detected = DETECTOR.detect(uri, user_agent, name)
        scored, confidence = DETECTOR.get_confidence_score(uri, user_agent, name)
        assert scored == detected
        assert 0.0 <= confidence <= 1.0
        assert (confidence == 0.0) == (detected == ClientType.GENERIC)

    @given(st.data(), TYPES)
    def test_agreeing_evidence_raises_confidence_and_stronger_evidence_scores_higher(
        self, data: st.DataObject, client_type: ClientType
    ) -> None:
        """URI beats User-Agent beats name, and each agreeing source adds confidence."""
        uri = data.draw(uris(client_type))
        user_agent = data.draw(st.sampled_from(USER_AGENTS[client_type]))
        name = data.draw(st.sampled_from(CLIENT_NAMES[client_type]))

        def confidence(*evidence: str | None) -> float:
            scored, value = DETECTOR.get_confidence_score(*evidence)
            assert scored == client_type
            return value

        by_name = confidence(None, None, name)
        by_user_agent = confidence(None, user_agent, None)
        by_uri = confidence(uri, None, None)
        assert 0.0 < by_name < by_user_agent < by_uri
        assert by_uri < confidence(uri, user_agent, None) <= confidence(uri, user_agent, name) <= 1
        assert by_user_agent <= confidence(None, user_agent, name)

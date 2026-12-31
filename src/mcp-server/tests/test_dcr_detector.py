"""Tests for DCR client detector module."""

import pytest

from app.dcr.client_detector import ClientDetector, ClientType


@pytest.mark.unit
@pytest.mark.dcr
class TestClientDetector:
    """Test ClientDetector class."""

    @pytest.fixture
    def detector(self) -> ClientDetector:
        """Create client detector instance."""
        return ClientDetector()

    def test_detect_vscode_by_redirect_uri(self, detector: ClientDetector) -> None:
        """Test VS Code detection by redirect URI."""
        client_type = detector.detect(redirect_uri="vscode://mcp-auth/callback")
        assert client_type == ClientType.VSCODE

    def test_detect_vscode_insiders_by_redirect_uri(self, detector: ClientDetector) -> None:
        """Test VS Code Insiders detection by redirect URI."""
        client_type = detector.detect(redirect_uri="vscode-insiders://mcp-auth/callback")
        assert client_type == ClientType.VSCODE

    def test_detect_claude_desktop_by_redirect_uri(self, detector: ClientDetector) -> None:
        """Test Claude Desktop detection by redirect URI."""
        client_type = detector.detect(redirect_uri="claude://mcp-auth/callback")
        assert client_type == ClientType.CLAUDE_DESKTOP

    def test_detect_claude_code_by_redirect_uri(self, detector: ClientDetector) -> None:
        """Test Claude Code detection by redirect URI."""
        client_type = detector.detect(redirect_uri="http://localhost:8080/callback")
        assert client_type == ClientType.CLAUDE_CODE

    @pytest.mark.parametrize(
        "redirect_uri",
        [
            "http://localhost:8080/callback\n",
            "http://localhost:٨٠٨٠/callback",
            "http://127.0.0.1:123456/callback",
            "http://127x0.0.1:8080/callback",
            "http://localhost:/callback",
        ],
    )
    def test_loopback_lookalike_is_not_claude_code(
        self, detector: ClientDetector, redirect_uri: str
    ) -> None:
        """Test a URI that only resembles a loopback callback is not Claude Code."""
        assert detector.detect(redirect_uri=redirect_uri) == ClientType.GENERIC

    def test_detect_chatgpt_by_redirect_uri(self, detector: ClientDetector) -> None:
        """Test ChatGPT detection by redirect URI."""
        client_type = detector.detect(redirect_uri="https://chat.openai.com/mcp/callback")
        assert client_type == ClientType.CHATGPT

    def test_detect_vscode_by_user_agent(self, detector: ClientDetector) -> None:
        """Test VS Code detection by User-Agent."""
        client_type = detector.detect(user_agent="VSCode-MCP/1.0")
        assert client_type == ClientType.VSCODE

    def test_detect_claude_desktop_by_user_agent(self, detector: ClientDetector) -> None:
        """Test Claude Desktop detection by User-Agent."""
        client_type = detector.detect(user_agent="Claude Desktop/1.0")
        assert client_type == ClientType.CLAUDE_DESKTOP

    def test_detect_claude_code_by_user_agent(self, detector: ClientDetector) -> None:
        """Test Claude Code detection by User-Agent."""
        client_type = detector.detect(user_agent="Claude-CLI/1.0")
        assert client_type == ClientType.CLAUDE_CODE

    def test_detect_chatgpt_by_user_agent(self, detector: ClientDetector) -> None:
        """Test ChatGPT detection by User-Agent."""
        client_type = detector.detect(user_agent="ChatGPT/1.0")
        assert client_type == ClientType.CHATGPT

    def test_detect_by_client_name(self, detector: ClientDetector) -> None:
        """Test detection by client name."""
        client_type = detector.detect(client_name="VS Code MCP Client")
        assert client_type == ClientType.VSCODE

    def test_detect_generic_fallback(self, detector: ClientDetector) -> None:
        """Test generic fallback for unknown client."""
        client_type = detector.detect(
            redirect_uri="http://unknown.com/callback",
            user_agent="Unknown Client/1.0",
        )
        assert client_type == ClientType.GENERIC

    def test_detect_priority_redirect_uri_over_user_agent(self, detector: ClientDetector) -> None:
        """Test redirect URI has priority over User-Agent."""
        # VS Code redirect URI, but ChatGPT user agent
        client_type = detector.detect(
            redirect_uri="vscode://mcp-auth/callback",
            user_agent="ChatGPT/1.0",
        )
        assert client_type == ClientType.VSCODE

    def test_get_confidence_score_high_for_redirect_uri(self, detector: ClientDetector) -> None:
        """Test high confidence for redirect URI match."""
        client_type, confidence = detector.get_confidence_score(
            redirect_uri="vscode://mcp-auth/callback"
        )
        assert client_type == ClientType.VSCODE
        assert confidence >= 0.9

    def test_get_confidence_score_medium_for_user_agent(self, detector: ClientDetector) -> None:
        """Test medium confidence for User-Agent match."""
        client_type, confidence = detector.get_confidence_score(user_agent="VSCode-MCP/1.0")
        assert client_type == ClientType.VSCODE
        assert 0.7 <= confidence < 0.9

    def test_get_confidence_score_boost_for_multiple_matches(
        self, detector: ClientDetector
    ) -> None:
        """Test confidence boost when multiple indicators match."""
        client_type, confidence = detector.get_confidence_score(
            redirect_uri="vscode://mcp-auth/callback",
            user_agent="VSCode-MCP/1.0",
        )
        assert client_type == ClientType.VSCODE
        assert confidence >= 0.9

    def test_get_confidence_score_low_for_generic(self, detector: ClientDetector) -> None:
        """Test low confidence for generic fallback."""
        client_type, confidence = detector.get_confidence_score(
            redirect_uri="http://unknown.com/callback"
        )
        assert client_type == ClientType.GENERIC
        assert confidence == 0.0


@pytest.mark.unit
@pytest.mark.dcr
class TestClientDetectorEdgeCases:
    """Test ClientDetector edge cases."""

    @pytest.fixture
    def detector(self) -> ClientDetector:
        """Create client detector instance."""
        return ClientDetector()

    def test_detect_case_insensitive_redirect_uri(self, detector: ClientDetector) -> None:
        """Test case-insensitive redirect URI matching."""
        client_type = detector.detect(redirect_uri="VSCODE://mcp-auth/callback")
        assert client_type == ClientType.VSCODE

    def test_detect_case_insensitive_user_agent(self, detector: ClientDetector) -> None:
        """Test case-insensitive User-Agent matching."""
        client_type = detector.detect(user_agent="vscode-mcp/1.0")
        assert client_type == ClientType.VSCODE

    def test_detect_with_none_values(self, detector: ClientDetector) -> None:
        """Test detection with None values."""
        client_type = detector.detect(redirect_uri=None, user_agent=None)
        assert client_type == ClientType.GENERIC

    def test_detect_with_empty_strings(self, detector: ClientDetector) -> None:
        """Test detection with empty strings."""
        client_type = detector.detect(redirect_uri="", user_agent="")
        assert client_type == ClientType.GENERIC

    def test_detect_localhost_with_claude_user_agent(self, detector: ClientDetector) -> None:
        """Test localhost redirect with Claude user agent detects Claude Code."""
        client_type = detector.detect(
            redirect_uri="http://localhost:8080/callback",
            user_agent="Claude-CLI/1.0",
        )
        assert client_type == ClientType.CLAUDE_CODE

    def test_detect_localhost_without_claude_user_agent(self, detector: ClientDetector) -> None:
        """Test localhost redirect without Claude user agent."""
        client_type = detector.detect(
            redirect_uri="http://localhost:8080/callback",
            user_agent="Other Client/1.0",
        )
        # Should still detect as Claude Code based on redirect_uri
        assert client_type == ClientType.CLAUDE_CODE

    @pytest.mark.parametrize(
        ("user_agent", "expected"),
        [
            ("Claude/1.0 (Desktop)", ClientType.CLAUDE_DESKTOP),
            ("Anthropic app for desktop", ClientType.CLAUDE_DESKTOP),
            ("claude claude/2.1 code", ClientType.CLAUDE_CODE),
            ("Anthropic/1.0 CLI", ClientType.CLAUDE_CODE),
            ("VisualStudio  Code/1.96", ClientType.VSCODE),
            # The words count only in this order.
            ("desktop claude", ClientType.GENERIC),
            ("code cli claude anthropic", ClientType.GENERIC),
            ("claude", ClientType.GENERIC),
        ],
    )
    def test_detect_user_agent_words_in_order(
        self, detector: ClientDetector, user_agent: str, expected: ClientType
    ) -> None:
        """Test that a User-Agent's words may be apart but must be in order."""
        assert detector.detect(user_agent=user_agent) == expected

    @pytest.mark.security
    @pytest.mark.timeout(10)
    @pytest.mark.parametrize("word", ["claude", "anthropic", "visual ", "visual studio "])
    def test_detect_long_repetitive_user_agent_is_fast(
        self, detector: ClientDetector, word: str
    ) -> None:
        """Test that a long User-Agent repeating a first word takes linear time.

        This takes milliseconds; quadratic matching would run far past the timeout.
        """
        user_agent = word * 100_000
        assert detector.get_confidence_score("x", user_agent) == (ClientType.GENERIC, 0.0)

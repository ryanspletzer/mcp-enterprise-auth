"""Property tests for the PKCE and request validation utilities.

The token endpoint hands these whatever a client sent, so each is asked
two things: does it accept exactly what RFC 7636 or the exact-match rule
says it should, and does it answer, rather than raise, for any other text?
"""

import base64
import hashlib

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.utils.pkce import (
    generate_code_challenge,
    generate_code_verifier,
    validate_code_challenge_method,
    verify_code_challenge,
)
from app.utils.validators import parse_scope, validate_redirect_uri, validate_scope

UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
URL_SAFE = UNRESERVED.replace(".", "").replace("~", "")
# RFC 7636 section 4.1: 43 to 128 unreserved characters.
VERIFIERS = st.text(alphabet=UNRESERVED, min_size=43, max_size=128)
METHODS = st.sampled_from(["S256", "plain"])
# RFC 7636 appendix B.
RFC_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
RFC_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


@pytest.mark.unit
class TestPkceProperties:
    """Test PKCE generation and verification over every valid verifier."""

    def test_s256_matches_the_rfc_example(self) -> None:
        """The worked example of RFC 7636 comes out as the RFC gives it."""
        assert generate_code_challenge(RFC_VERIFIER, "S256") == RFC_CHALLENGE
        assert verify_code_challenge(RFC_VERIFIER, RFC_CHALLENGE, "S256") is True

    @given(VERIFIERS, METHODS)
    def test_a_verifier_proves_its_own_challenge(self, verifier: str, method: str) -> None:
        """The challenge made from a verifier is verified by that verifier."""
        challenge = generate_code_challenge(verifier, method)
        assert verify_code_challenge(verifier, challenge, method) is True

    @given(VERIFIERS)
    def test_an_s256_challenge_is_the_unpadded_base64url_sha256(self, verifier: str) -> None:
        """An S256 challenge is 43 base64url characters that decode to the digest."""
        challenge = generate_code_challenge(verifier, "S256")
        assert len(challenge) == 43
        assert set(challenge) <= set(URL_SAFE)
        digest = base64.urlsafe_b64decode(challenge + "=")
        assert digest == hashlib.sha256(verifier.encode()).digest()

    @given(VERIFIERS, VERIFIERS, METHODS)
    def test_another_verifier_does_not_prove_the_challenge(
        self, verifier: str, other: str, method: str
    ) -> None:
        """Only the verifier the challenge was made from is accepted."""
        challenge = generate_code_challenge(verifier, method)
        assert verify_code_challenge(other, challenge, method) is (other == verifier)

    @given(VERIFIERS)
    def test_a_challenge_is_not_accepted_under_the_other_method(self, verifier: str) -> None:
        """An S256 challenge cannot be replayed as a plain verifier, nor the reverse."""
        s256 = generate_code_challenge(verifier, "S256")
        assert verify_code_challenge(s256, s256, "S256") is False
        assert verify_code_challenge(verifier, s256, "plain") is False
        assert verify_code_challenge(verifier, verifier, "S256") is False

    @given(VERIFIERS, st.text(max_size=10).filter(lambda method: method not in ("S256", "plain")))
    def test_an_unknown_method_verifies_nothing(self, verifier: str, method: str) -> None:
        """A method other than S256 or plain is invalid and never verifies."""
        assert validate_code_challenge_method(method) is False
        assert verify_code_challenge(verifier, verifier, method) is False
        with pytest.raises(ValueError, match="Invalid code challenge method"):
            generate_code_challenge(verifier, method)

    @given(st.text(max_size=140), st.text(max_size=60), st.one_of(METHODS, st.text(max_size=8)))
    def test_verification_answers_for_any_text(
        self, verifier: str, challenge: str, method: str
    ) -> None:
        """Whatever a client sends is refused with False, never with an exception."""
        result = verify_code_challenge(verifier, challenge, method)
        assert isinstance(result, bool)
        if method == "plain":
            assert result is (verifier == challenge)

    @given(st.integers(min_value=43, max_value=128))
    def test_a_generated_verifier_has_the_length_asked_for(self, length: int) -> None:
        """Every length RFC 7636 allows gives a verifier of exactly that length."""
        verifier = generate_code_verifier(length)
        assert len(verifier) == length
        assert set(verifier) <= set(URL_SAFE)
        assert verify_code_challenge(verifier, generate_code_challenge(verifier)) is True

    @given(
        st.one_of(st.integers(max_value=42), st.integers(min_value=129)).filter(
            lambda length: abs(length) < 10**6
        )
    )
    def test_a_length_outside_the_rfc_range_is_refused(self, length: int) -> None:
        """Lengths below 43 or above 128 raise."""
        with pytest.raises(ValueError, match="between 43 and 128"):
            generate_code_verifier(length)


URIS = st.sampled_from(
    [
        "http://localhost:8080/callback",
        "http://127.0.0.1:3000/callback",
        "vscode://mcp-auth/callback",
        "claude://mcp-auth/callback",
        "https://app.example.com/oauth/callback",
    ]
)
# Ways to turn an allowed URI into a different one that looks like it.
LOOKALIKES = st.sampled_from(
    [
        lambda uri: uri + "/",
        lambda uri: uri + "?next=https://evil.example",
        lambda uri: uri + "#fragment",
        lambda uri: uri + "/../admin",
        lambda uri: uri + "\n",
        lambda uri: " " + uri,
        lambda uri: uri.upper(),
        lambda uri: uri.replace("://", "://evil.example@", 1),
        lambda uri: uri.replace("/callback", ".evil.example/callback", 1),
        lambda uri: uri[:-1],
        lambda uri: "https://evil.example/?" + uri,
    ]
)
SCOPE_WORDS = st.from_regex(r"[A-Za-z0-9:/._-]{1,20}", fullmatch=True)
WHITESPACE = st.sampled_from([" ", "  ", "\t", "\n", " \t "])


@pytest.mark.unit
class TestValidatorProperties:
    """Test redirect URI and scope validation."""

    @given(st.lists(URIS, min_size=1, max_size=4, unique=True), st.data())
    def test_a_registered_redirect_uri_is_accepted(
        self, allowed: list[str], data: st.DataObject
    ) -> None:
        """Each URI registered for the client is valid."""
        assert validate_redirect_uri(data.draw(st.sampled_from(allowed)), allowed) is True

    @given(st.lists(URIS, min_size=1, max_size=4, unique=True), st.data(), LOOKALIKES)
    def test_a_lookalike_redirect_uri_is_rejected(
        self, allowed: list[str], data: st.DataObject, disguise: object
    ) -> None:
        """A URI that differs from every registered one, however slightly, is invalid."""
        assert callable(disguise)
        uri = disguise(data.draw(st.sampled_from(allowed)))
        assert validate_redirect_uri(uri, allowed) is False

    @given(st.text(max_size=60), st.lists(st.text(max_size=60), max_size=4))
    def test_only_an_exact_match_is_a_valid_redirect_uri(
        self, uri: str, allowed: list[str]
    ) -> None:
        """For any text, validity is membership; an empty URI is never valid."""
        assert validate_redirect_uri(uri, allowed) is (uri != "" and uri in allowed)

    @given(st.lists(SCOPE_WORDS, max_size=6), WHITESPACE, WHITESPACE)
    def test_scopes_are_read_back_whatever_separates_them(
        self, scopes: list[str], separator: str, padding: str
    ) -> None:
        """A scope string parses to its scopes in order, and is valid when it holds one."""
        scope = padding + separator.join(scopes) + padding
        assert parse_scope(scope) == scopes
        assert validate_scope(scope) is bool(scopes)

    @given(st.text(max_size=60))
    def test_a_scope_is_valid_exactly_when_it_parses_to_something(self, scope: str) -> None:
        """Validation and parsing agree on every string."""
        parsed = parse_scope(scope)
        assert validate_scope(scope) is bool(parsed)
        assert all(word and not any(char.isspace() for char in word) for word in parsed)

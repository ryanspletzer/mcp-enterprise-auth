"""Property tests for token validation.

Two questions are asked of generated input, with the answer known by
construction instead of computed by the code under test:

- Permissions: for claims of any JSON shape, are they granted only when
  the scope or role claim really holds what is required, and refused with
  AuthorizationError otherwise, never with a stray exception?
- Signature and claims: is a token accepted exactly when it is a validly
  signed token whose claims meet every rule? Tokens here are signed with a
  real RSA key, so PyJWT's verification runs unmocked.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any
from unittest.mock import AsyncMock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from hypothesis import given, settings
from hypothesis import strategies as st

from app.auth.jwks_cache import JWKSCache
from app.auth.jwt_validator import JWTValidator
from app.auth.token_validator import TokenType, TokenValidator
from app.config import Settings
from app.utils.exceptions import AuthorizationError, TokenExpiredError, TokenInvalidError

SETTINGS = Settings(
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

JSON_VALUES = st.recursive(
    st.one_of(
        st.none(),
        st.booleans(),
        st.integers(min_value=-(2**40), max_value=2**40),
        st.floats(allow_nan=False, allow_infinity=False),
        st.text(max_size=12),
    ),
    lambda children: st.one_of(
        st.lists(children, max_size=4),
        st.dictionaries(st.text(max_size=6), children, max_size=4),
    ),
    max_leaves=8,
)

# --- Permissions ---------------------------------------------------------------

PERMISSIONS = TokenValidator(SETTINGS)
REQUIRED_SCOPES = PERMISSIONS.required_scopes
REQUIRED_ROLES = PERMISSIONS.required_roles

SCOPE_WORDS = st.sampled_from(
    [*REQUIRED_SCOPES, "other.read", "test.readX", "Xtest.write", "test", "bad scope!", "\n"]
)
SCOPE_CLAIMS = st.one_of(
    st.lists(SCOPE_WORDS, max_size=5).map(" ".join),
    # shapes Entra ID does not issue: a list of scopes, or anything else
    st.lists(SCOPE_WORDS, max_size=5),
    JSON_VALUES,
)
ROLE_WORDS = st.sampled_from(
    [*REQUIRED_ROLES, "Other.Read.All", "Test.ReadWrite.AllX", "XTest.ReadWrite.All", "bad role!"]
)
ROLE_CLAIMS = st.one_of(
    st.lists(ROLE_WORDS, max_size=4),
    # a bare string holding a required role, exactly or as a substring
    ROLE_WORDS,
    st.lists(st.one_of(ROLE_WORDS, JSON_VALUES), max_size=4),
    JSON_VALUES,
)
PERMISSION_CLAIMS = st.fixed_dictionaries(
    {},
    optional={
        "idtyp": st.one_of(st.sampled_from(["app", "user"]), JSON_VALUES),
        "scp": SCOPE_CLAIMS,
        "roles": ROLE_CLAIMS,
        "oid": JSON_VALUES,
        "appid": JSON_VALUES,
    },
)


def holds_required_scopes(scp: object) -> bool:
    if not isinstance(scp, str):
        return False
    held = scp.split()
    quantifier = all if PERMISSIONS.validate_scopes_all else any
    return quantifier(scope in held for scope in REQUIRED_SCOPES)


def holds_required_roles(roles: object) -> bool:
    if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
        return False
    if PERMISSIONS.validate_roles_any:
        return any(role in roles for role in REQUIRED_ROLES)
    return REQUIRED_ROLES[0] in roles


@pytest.mark.unit
@pytest.mark.auth
@pytest.mark.security
class TestPermissionProperties:
    """Test TokenValidator against claims of any shape."""

    @settings(max_examples=500)
    @given(PERMISSION_CLAIMS)
    def test_permissions_are_granted_only_when_held(self, claims: dict[str, Any]) -> None:
        """Claims pass only with the required scope or role; all else is AuthorizationError."""
        token_type = PERMISSIONS.detect_token_type(claims)
        try:
            permissions = PERMISSIONS.validate_permissions(claims, token_type)
        except AuthorizationError:
            return
        if token_type == TokenType.USER:
            assert holds_required_scopes(claims.get("scp")), claims
            assert permissions["scopes"] == claims["scp"].split()
        else:
            assert holds_required_roles(claims.get("roles")), claims
            assert permissions["roles"] == claims["roles"]

    @given(st.lists(st.sampled_from(["other.read", "x"]), max_size=3), st.randoms())
    def test_well_formed_user_claims_with_the_scopes_pass(
        self, extra: list[str], random: Any
    ) -> None:
        """A scope string that holds every required scope, in any order, is accepted."""
        scopes = [*REQUIRED_SCOPES, *extra]
        random.shuffle(scopes)
        claims = {"scp": " ".join(scopes)}
        assert PERMISSIONS.detect_token_type(claims) == TokenType.USER
        assert PERMISSIONS.validate_permissions(claims, TokenType.USER)["scopes"] == scopes

    @given(st.lists(st.sampled_from(["Other.Read.All", "X"]), max_size=3), st.randoms())
    def test_well_formed_app_claims_with_the_role_pass(self, extra: list[str], random: Any) -> None:
        """A role list that holds a required role, in any position, is accepted."""
        roles = [REQUIRED_ROLES[0], *extra]
        random.shuffle(roles)
        claims = {"roles": roles, "idtyp": "app"}
        assert PERMISSIONS.detect_token_type(claims) == TokenType.APP_ONLY
        assert PERMISSIONS.validate_permissions(claims, TokenType.APP_ONLY)["roles"] == roles


# --- Signature and claims --------------------------------------------------------

KID = "test-key-id-1"
SKEW = SETTINGS.JWT_CLOCK_SKEW_SECONDS
AUDIENCE = SETTINGS.MCP_SERVER_APP_ID
ISSUER = f"{SETTINGS.ENTRA_AUTHORITY}/v2.0"
TENANT = SETTINGS.ENTRA_TENANT_ID


def new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


SIGNING_KEY = new_key()
OTHER_KEY = new_key()
PUBLIC_JWK = {
    **jwt.algorithms.RSAAlgorithm.to_jwk(SIGNING_KEY.public_key(), as_dict=True),
    "kid": KID,
    "use": "sig",
}
PUBLIC_PEM = SIGNING_KEY.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
)


async def key_by_kid(kid: str) -> dict[str, Any] | None:
    return PUBLIC_JWK if kid == KID else None


JWKS = AsyncMock(spec=JWKSCache)
JWKS.get_key_by_kid.side_effect = key_by_kid
VALIDATOR = JWTValidator(SETTINGS, JWKS)


def valid_claims() -> dict[str, Any]:
    now = int(time.time())
    return {
        "aud": AUDIENCE,
        "iss": ISSUER,
        "iat": now - 60,
        "nbf": now - 60,
        "exp": now + 3600,
        "sub": "test-user-subject",
        "oid": "test-user-oid",
        "tid": TENANT,
        "scp": "test.read test.write",
        "ver": "2.0",
    }


def sign(
    claims: dict[str, Any], key: rsa.RSAPrivateKey = SIGNING_KEY, kid: str | None = KID
) -> str:
    """Sign claims as they are; jwt.encode would refuse some of the malformed ones."""
    headers = {"typ": "JWT", **({"kid": kid} if kid is not None else {})}
    payload = json.dumps(claims, separators=(",", ":")).encode()
    return jwt.api_jws.encode(payload, key, algorithm="RS256", headers=headers)


def segment(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def with_claim(name: str, value: object) -> str:
    return sign({**valid_claims(), name: value})


def without_claim(name: str) -> str:
    claims = valid_claims()
    del claims[name]
    return sign(claims)


def hmac_with_public_key() -> str:
    """The algorithm-confusion forgery: HS256 keyed with the published public key."""
    signed = f"{segment({'alg': 'HS256', 'typ': 'JWT', 'kid': KID})}.{segment(valid_claims())}"
    mac = hmac.new(PUBLIC_PEM, signed.encode(), hashlib.sha256).digest()
    return f"{signed}.{base64.urlsafe_b64encode(mac).rstrip(b'=').decode()}"


def unsigned() -> str:
    return f"{segment({'alg': 'none', 'typ': 'JWT', 'kid': KID})}.{segment(valid_claims())}."


def payload_swapped(name: str, value: object) -> str:
    """A valid token whose payload was replaced after signing."""
    header, _, signature = sign(valid_claims()).split(".")
    return f"{header}.{segment({**valid_claims(), name: value})}.{signature}"


FAR = st.integers(min_value=SKEW + 60, max_value=10**8)
NEAR = st.integers(min_value=0, max_value=SKEW - 60)
EXTRA_CLAIMS = st.dictionaries(
    st.text(max_size=6).map(lambda name: f"x_{name}"), JSON_VALUES, max_size=4
)
NOT_TEXT = JSON_VALUES.filter(lambda value: not isinstance(value, str))

# Each strategy yields a function that builds the token at call time, so its
# timestamps are taken when the test runs, not when the example was drawn.
ACCEPTED: st.SearchStrategy[Callable[[], str]] = st.one_of(
    st.just(lambda: sign(valid_claims())),
    EXTRA_CLAIMS.map(lambda extra: lambda: sign({**valid_claims(), **extra})),
    st.just(lambda: with_claim("aud", [AUDIENCE, "api://another"])),
    # inside the clock-skew allowance
    NEAR.map(lambda ago: lambda: with_claim("exp", int(time.time()) - ago)),
    NEAR.map(lambda ahead: lambda: with_claim("nbf", int(time.time()) + ahead)),
    NEAR.map(lambda ahead: lambda: with_claim("iat", int(time.time()) + ahead)),
)

REJECTED: st.SearchStrategy[Callable[[], str]] = st.one_of(
    # a required claim is absent
    st.sampled_from(["iss", "aud", "exp", "iat", "sub", "tid", "ver"]).map(
        lambda name: lambda: without_claim(name)
    ),
    # a claim names someone else
    st.tuples(st.sampled_from(["iss", "aud", "tid", "ver"]), st.text(max_size=40))
    .filter(lambda pair: pair[1] not in (ISSUER, AUDIENCE, TENANT, "2.0"))
    .map(lambda pair: lambda: with_claim(*pair)),
    st.sampled_from(
        [
            ("iss", ISSUER + "/"),
            ("iss", ISSUER.replace("https", "http")),
            ("aud", AUDIENCE + "x"),
            ("aud", ["api://another"]),
            ("tid", TENANT.upper()),
            ("tid", TENANT + " "),
            ("ver", "1.0"),
            ("ver", 2.0),
        ]
    ).map(lambda pair: lambda: with_claim(*pair)),
    # a claim has the wrong JSON type
    st.tuples(st.sampled_from(["iss", "tid", "ver"]), NOT_TEXT).map(
        lambda pair: lambda: with_claim(*pair)
    ),
    st.tuples(
        st.sampled_from(["exp", "iat", "nbf"]),
        st.one_of(st.none(), st.text(max_size=8), st.lists(JSON_VALUES, max_size=2)),
    ).map(lambda pair: lambda: with_claim(*pair)),
    # outside the clock-skew allowance
    FAR.map(lambda ago: lambda: with_claim("exp", int(time.time()) - ago)),
    FAR.map(lambda ahead: lambda: with_claim("nbf", int(time.time()) + ahead)),
    FAR.map(lambda ahead: lambda: with_claim("iat", int(time.time()) + ahead)),
    # the signature does not come from the tenant's key
    st.just(lambda: sign(valid_claims(), key=OTHER_KEY)),
    st.just(lambda: sign(valid_claims(), kid="unknown-key")),
    st.just(lambda: sign(valid_claims(), kid=None)),
    st.just(hmac_with_public_key),
    st.just(unsigned),
    st.sampled_from(
        [("scp", "admin"), ("sub", "someone-else"), ("roles", ["Test.ReadWrite.All"])]
    ).map(lambda pair: lambda: payload_swapped(*pair)),
    st.integers(min_value=0, max_value=2).map(
        lambda count: lambda: ".".join(sign(valid_claims()).split(".")[:count])
    ),
    st.text(max_size=60).map(lambda text: lambda: text),
)


def validate(token: str) -> dict[str, Any]:
    return asyncio.run(VALIDATOR.validate_token(token))


@pytest.mark.unit
@pytest.mark.jwt
@pytest.mark.security
class TestJwtProperties:
    """Test JWTValidator with really signed tokens."""

    @settings(deadline=None)
    @given(ACCEPTED)
    def test_a_valid_token_is_accepted(self, build: Callable[[], str]) -> None:
        """A token signed by the tenant's key whose claims meet every rule is accepted."""
        token = build()
        assert validate(token) == jwt.decode(token, options={"verify_signature": False})

    @settings(deadline=None, max_examples=300)
    @given(REJECTED)
    def test_an_invalid_token_is_rejected(self, build: Callable[[], str]) -> None:
        """A token that breaks any one rule is refused with a token error."""
        with pytest.raises((TokenInvalidError, TokenExpiredError)):
            validate(build())

    @settings(deadline=None)
    @given(FAR)
    def test_an_expired_token_is_reported_as_expired(self, ago: int) -> None:
        """Expiry gets its own error, so clients know to refresh."""
        with pytest.raises(TokenExpiredError):
            validate(with_claim("exp", int(time.time()) - ago))

import pytest

from app.main import ALLOWED


@pytest.mark.parametrize(
    ("method", "path", "may"),
    [
        ("GET", "/v1/connection-accounts/a/positions/BTC%2FUSD", True),
        ("POST", "/v1/streaming/sessions", True),
        ("POST", "/v1/connection-accounts/a/orders", False),
        ("DELETE", "/v1/strategies/a", False),
        ("GET", "/v1/../oauth/token", False),
    ],
)
def test_the_client_may_read_and_not_trade(method: str, path: str, may: bool) -> None:
    """What the client may call, and what is next to it."""
    assert any(one.matches(method, path) for one in ALLOWED) is may

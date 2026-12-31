import asyncio
import json
import re
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from traderspost.oauth import code_challenge

from app import gate
from app.main import make

pytestmark = pytest.mark.anyio

HERE = "http://server.test"
CLIENT = "com.example.app://signed-in"
VERIFIER = "v" * 43
ACCOUNT = {
    "id": "00000000-0000-4000-b000-000000000001",
    "name": "Test account",
    "status": "paid",
    "timezone": "America/New_York",
    "is_active": True,
}


class FakeTradersPost:
    """Answers as TradersPost does. Each sign-in and each renewal gives new tokens, and a refresh token works once."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.count = 0
        self.refresh_tokens: set[str] = set()
        self.lasts = 3600
        self.answers = True
        self.ended = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        at = "https://api.test"
        if path == "/.well-known/oauth-authorization-server":
            names = {"authorization": "authorize", "token": "token", "registration": "register", "revocation": "revoke"}
            return httpx.Response(
                200, json={"issuer": at, **{f"{k}_endpoint": f"{at}/oauth/{v}" for k, v in names.items()}}
            )
        if path == "/oauth/register":
            return httpx.Response(201, json={"client_id": "tp-app"})
        if path == "/oauth/token":
            sent = parse_qs(request.content.decode())
            if sent["grant_type"] == ["refresh_token"]:
                if not self.answers:
                    raise httpx.ReadTimeout("no answer")
                if sent["refresh_token"][0] not in self.refresh_tokens:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                self.refresh_tokens.remove(sent["refresh_token"][0])
            self.count += 1
            self.refresh_tokens.add(f"refresh-{self.count}")
            tokens = {"access_token": f"access-{self.count}", "refresh_token": f"refresh-{self.count}"}
            return httpx.Response(200, json={**tokens, "expires_in": self.lasts, "scope": "read:account"})
        if path == "/oauth/revoke":
            return httpx.Response(200)
        if not self.answers:
            raise httpx.ReadTimeout("no answer")
        if self.ended:
            problem = {
                "type": "about:blank",
                "title": "Unauthorized",
                "status": 401,
                "code": "unauthorized",
                "detail": "Over.",
            }
            return httpx.Response(401, json=problem, headers={"content-type": "application/problem+json"})
        if path == "/v1/account":
            return httpx.Response(200, json=ACCOUNT)
        return httpx.Response(
            200, json={"path": request.url.raw_path.decode().partition("?")[0], "query": request.url.query.decode()}
        )

    def to(self, path: str) -> list[httpx.Request]:
        return [call for call in self.calls if call.url.path == path]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def fake() -> FakeTradersPost:
    return FakeTradersPost()


@pytest.fixture
async def client(fake: FakeTradersPost) -> AsyncIterator[httpx.AsyncClient]:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    app = make(api="https://api.test", address=HERE, client_addresses=[CLIENT, "http://localhost/"], http=http)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=HERE) as client:
        yield client


def query(answer: httpx.Response) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(answer.headers["location"]).query).items()}


async def ask(client: httpx.AsyncClient, address: str = CLIENT, scope: str = "read:account") -> httpx.Response:
    asked = {"redirect_uri": address, "state": "mine", "scope": scope, "code_challenge": code_challenge(VERIFIER)}
    return await client.get("/oauth/authorize", params={**asked, "code_challenge_method": "S256"})


async def come_back(client: httpx.AsyncClient, **answer: str) -> httpx.Response:
    asked = query(await ask(client))
    return await client.get("/oauth/back", params={"state": asked["state"], "iss": "https://api.test", **answer})


async def take(client: httpx.AsyncClient, code: str, verifier: str = VERIFIER) -> httpx.Response:
    return await client.post("/oauth/token", data={"code": code, "redirect_uri": CLIENT, "code_verifier": verifier})


async def sign_in(client: httpx.AsyncClient) -> dict[str, str]:
    token = (await take(client, query(await come_back(client, code="tp-code"))["code"])).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_the_client_gets_a_token_of_this_server_and_never_one_of_traderspost(
    client: httpx.AsyncClient, fake: FakeTradersPost
) -> None:
    back = await come_back(client, code="tp-code")
    assert back.headers["location"].startswith(f"{CLIENT}?")
    assert (query(back)["state"], query(back)["iss"]) == ("mine", HERE)
    answer = await take(client, query(back)["code"])
    assert "access-1" not in answer.text and "refresh" not in answer.text

    headers = {"Authorization": f"Bearer {answer.json()['access_token']}"}
    assert (await client.get("/v1/account", headers=headers)).json() == ACCOUNT
    assert (await client.get("/hello", headers=headers)).json() == {"hello": "Test account"}
    assert {call.headers["authorization"] for call in fake.to("/v1/account")} == {"Bearer access-1"}


async def test_a_sign_in_only_goes_back_to_the_client(client: httpx.AsyncClient) -> None:
    for address in [
        "https://evil.test/",
        "com.example.app://other",
        "http://localhost.evil.test/",
        "http://localhost/x",
        "",
    ]:
        assert (await ask(client, address)).status_code == 400, address
    assert (await ask(client, "http://localhost:8081")).status_code == 302


async def test_it_never_asks_for_real_money(client: httpx.AsyncClient) -> None:
    asked = query(await ask(client, scope="read:account write:trading:live write:trading:paper"))
    assert asked["scope"] == "read:account write:trading:paper"


async def test_a_code_works_once_and_only_for_who_asked(client: httpx.AsyncClient) -> None:
    code = query(await come_back(client, code="tp-code"))["code"]
    assert (await take(client, code, "w" * 43)).json() == {"error": "invalid_grant"}
    code = query(await come_back(client, code="tp-code"))["code"]
    assert (await take(client, code)).status_code == 200
    assert (await take(client, code)).status_code == 400


async def test_the_person_can_say_no(client: httpx.AsyncClient) -> None:
    assert query(await come_back(client, error="access_denied"))["error"] == "access_denied"
    assert (await client.get("/oauth/back", params={"state": "invented", "code": "x"})).status_code == 400


async def test_only_allowed_calls_are_passed_on(client: httpx.AsyncClient, fake: FakeTradersPost) -> None:
    assert (await client.get("/v1/account")).status_code == 401
    assert (await client.get("/hello", headers={"Authorization": "Bearer invented"})).status_code == 401
    headers = await sign_in(client)
    passed = await client.get("/v1/connection-accounts/abc/positions/BTC%2FUSD?cursor=a%2Fb&limit=5", headers=headers)
    assert passed.json() == {"path": "/v1/connection-accounts/abc/positions/BTC%2FUSD", "query": "cursor=a%2Fb&limit=5"}
    before = len(fake.calls)
    for method, path in [
        ("POST", "/v1/connection-accounts/abc/orders"),
        ("DELETE", "/v1/strategies/abc"),
        ("GET", "/v1/%2e%2e/oauth/token"),
        ("GET", "/v1//evil"),
    ]:
        assert (await client.request(method, path, headers=headers)).status_code == 403, path
    assert len(fake.calls) == before


async def test_a_call_is_sent_once_even_without_an_answer(
    client: httpx.AsyncClient, fake: FakeTradersPost, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gate, "ALLOWED", [("POST", re.compile(r"/v1/orders"))])
    headers = await sign_in(client)
    fake.answers = False
    answer = await client.post("/v1/orders", headers={**headers, "Idempotency-Key": "one"}, json={"symbol": "AAPL"})
    assert (answer.status_code, answer.json()["code"]) == (504, "no_answer")
    [sent] = fake.to("/v1/orders")
    assert (sent.headers["idempotency-key"], json.loads(sent.content)) == ("one", {"symbol": "AAPL"})


async def test_calls_that_come_together_share_one_renewal(client: httpx.AsyncClient, fake: FakeTradersPost) -> None:
    fake.lasts = 30
    headers = await sign_in(client)
    fake.lasts = 3600
    answers = await asyncio.gather(*(client.get("/v1/account", headers=headers) for _ in range(5)))
    assert [answer.status_code for answer in answers] == [200] * 5
    assert len(fake.to("/oauth/token")) == 2
    assert {call.headers["authorization"] for call in fake.to("/v1/account")} == {"Bearer access-2"}


async def test_a_refresh_token_is_never_sent_twice(client: httpx.AsyncClient, fake: FakeTradersPost) -> None:
    fake.lasts = 30
    headers = await sign_in(client)
    fake.answers = False
    assert (await client.get("/v1/account", headers=headers)).status_code == 504
    fake.answers = True
    assert (await client.get("/v1/account", headers=headers)).status_code == 401
    assert (await client.get("/hello", headers=headers)).status_code == 401
    assert len(fake.to("/oauth/token")) == 2


async def test_signing_out_ends_it_at_traderspost_too(client: httpx.AsyncClient, fake: FakeTradersPost) -> None:
    headers = await sign_in(client)
    await client.post("/oauth/revoke", data={"token": headers["Authorization"].removeprefix("Bearer ")})
    assert b"refresh-1" in fake.to("/oauth/revoke")[0].content
    assert (await client.get("/v1/account", headers=headers)).status_code == 401


async def test_what_traderspost_refuses_is_refused_here_too(client: httpx.AsyncClient, fake: FakeTradersPost) -> None:
    headers = await sign_in(client)
    fake.ended = True
    for path in ["/hello", "/v1/account"]:
        answer = await client.get(path, headers=headers)
        assert (answer.status_code, answer.headers["content-type"]) == (401, "application/problem+json"), path


async def test_it_registers_again_before_traderspost_forgets_it(
    client: httpx.AsyncClient, fake: FakeTradersPost, monkeypatch: pytest.MonkeyPatch
) -> None:
    await sign_in(client)
    await sign_in(client)
    assert len(fake.to("/oauth/register")) == 1
    monkeypatch.setattr(gate, "REGISTERED_SECONDS", -1)
    await sign_in(client)
    await sign_in(client)
    assert len(fake.to("/oauth/register")) == 2

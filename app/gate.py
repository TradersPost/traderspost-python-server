"""Stands between the client of this app and TradersPost.

To the client it looks like TradersPost: the same sign-in and the same calls, so the client only needs this address in place of the real one.
But the tokens of TradersPost stay here. The client gets a token of this server, which opens nothing else. It is sent in a header and never in a
cookie, so no other page can use it and there is nothing to forge.
"""

import asyncio
import re
import secrets
import time
from dataclasses import dataclass, field, replace
from hashlib import sha256
from urllib.parse import parse_qs, urlencode

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from traderspost import AsyncClient, OAuthError, Scope, TokenSet, TradersPostError, parse_callback
from traderspost.oauth import AsyncOAuth, OAuthConfig, code_challenge

# What the client may call: it can read everything, and open the live stream. Anything else is refused, orders too. Add what your app needs, one line
# each, such as ("POST", re.compile(r"/v1/connection-accounts/[^/]+/orders")).
ALLOWED = [
    ("GET", re.compile(r"/v1(/[A-Za-z0-9%][A-Za-z0-9._~:=!%-]*)+")),
    ("POST", re.compile(r"/v1/streaming/sessions")),
]
# What the client may ask for. Trading with real money is not in it.
SCOPES = [Scope.READ_ACCOUNT, Scope.READ_TRADING, Scope.WRITE_TRADING_PAPER, Scope.STREAM_MARKET, Scope.STREAM_TRADING]

SENT_ON = ["accept", "content-type", "idempotency-key"]
SENT_BACK = ["content-type", "retry-after", "x-request-id"]
SIGN_IN_SECONDS = 600
SESSION_SECONDS = 30 * 24 * 3600
# TradersPost deletes an app that nobody signed in to for 30 days.
REGISTERED_SECONDS = 29 * 24 * 3600


class Refused(Exception):
    """An answer that says no, as TradersPost writes it."""

    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.answer = JSONResponse(
            {"type": "about:blank", "title": detail, "status": status, "code": code, "detail": detail},
            status,
            media_type="application/problem+json",
        )


@dataclass
class Registered:
    """This server, as an app that TradersPost knows. Tokens are only renewed by the app they were given to."""

    oauth: AsyncOAuth
    issuer: str
    ends: float = field(default_factory=lambda: time.monotonic() + REGISTERED_SECONDS)


@dataclass
class SignIn:
    """What is kept while the person is at TradersPost: what the client asked, and what this server asked for it."""

    client_address: str
    client_state: str
    client_challenge: str
    traderspost: Registered
    state: str
    code_verifier: str = field(repr=False)
    tokens: TokenSet | None = None
    ends: float = field(default_factory=lambda: time.monotonic() + SIGN_IN_SECONDS)


@dataclass
class Session:
    """Somebody who is signed in."""

    oauth: AsyncOAuth
    tokens: TokenSet
    ends: float = field(default_factory=lambda: time.monotonic() + SESSION_SECONDS)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class Gate:
    """`address` is that of this server, and `client_addresses` are the only ones a sign-in goes back to: a scheme of the app or a page.

    Everything is kept in memory: after a restart people sign in again. To keep it, use a store that encrypts it, and one lock for all processes.
    """

    def __init__(
        self, *, api: str, address: str, name: str, client_addresses: list[str], http: httpx.AsyncClient
    ) -> None:
        self.api = api
        self.address = address
        self.name = name
        self.client_addresses = [_without_port(one) for one in client_addresses]
        self.http = http
        self.sign_ins: dict[str, SignIn] = {}
        self.sessions: dict[str, Session] = {}
        self.registered: Registered | None = None
        self.routes = [
            Route("/.well-known/oauth-authorization-server", self.about),
            Route("/oauth/register", self.register, methods=["POST"]),
            Route("/oauth/authorize", self.authorize),
            Route("/oauth/back", self.back),
            Route("/oauth/token", self.token, methods=["POST"]),
            Route("/oauth/revoke", self.revoke, methods=["POST"]),
            Route("/v1/{path:path}", self.pass_on, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]),
        ]

    # --- For your own calls -----------------------------------------------------------------------------------------------------------

    async def traderspost(self, request: Request) -> AsyncClient:
        """The SDK for the person who sent the request. Raises a 401 when nobody is signed in, or when the sign-in has ended."""
        session = self._session(request)
        await self._access_token(session)

        return AsyncClient(token_provider=lambda: self._access_token(session), base_url=self.api, http_client=self.http)

    # --- The sign-in, as the client sees it -------------------------------------------------------------------------------------------

    async def about(self, _: Request) -> Response:
        at = f"{self.address}/oauth"

        return JSONResponse(
            {
                "issuer": self.address,
                "authorization_endpoint": f"{at}/authorize",
                "token_endpoint": f"{at}/token",
                "registration_endpoint": f"{at}/register",
                "revocation_endpoint": f"{at}/revoke",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["none"],
                "authorization_response_iss_parameter_supported": True,
            }
        )

    async def register(self, _: Request) -> Response:
        """There is one client, this app's own."""
        return JSONResponse({"client_id": "client", "token_endpoint_auth_method": "none"}, 201)

    async def authorize(self, request: Request) -> Response:
        """Sends the person on to TradersPost. The client proves with its challenge that it is the one that asked."""
        asked = request.query_params
        address = asked.get("redirect_uri", "")
        if _without_port(address) not in self.client_addresses:
            raise Refused(400, "invalid_request", "This address is not one of the client of this app.")
        if asked.get("code_challenge_method") != "S256" or not asked.get("code_challenge"):
            raise Refused(400, "invalid_request", "A sign-in needs a code challenge.")
        traderspost = await self._register()
        wanted = asked.get("scope", "").split()
        scopes = [scope for scope in SCOPES if scope.value in wanted]
        ours = traderspost.oauth.new_authorization_request(f"{self.address}/oauth/back", scopes or [Scope.READ_ACCOUNT])
        self._forget_old()
        self.sign_ins[ours.state] = SignIn(
            address, asked.get("state", ""), asked["code_challenge"], traderspost, ours.state, ours.code_verifier
        )

        return RedirectResponse(ours.url, 302)

    async def back(self, request: Request) -> Response:
        """TradersPost sends the person here. The tokens stay, and the client gets a code of this server."""
        self._forget_old()
        sign_in = self.sign_ins.pop(request.query_params.get("state", ""), None)
        if sign_in is None:
            raise Refused(400, "invalid_request", "This sign-in is over. Start it again.")
        traderspost = sign_in.traderspost
        answer = {"state": sign_in.client_state, "iss": self.address}
        try:
            code = parse_callback(str(request.url), sign_in.state, traderspost.issuer)
            sign_in.tokens = await traderspost.oauth.exchange(code, f"{self.address}/oauth/back", sign_in.code_verifier)
        except TradersPostError as error:
            answer["error"] = "access_denied" if error.code == "access_denied" else "server_error"
        else:
            traderspost.ends = time.monotonic() + REGISTERED_SECONDS
            answer["code"] = secrets.token_urlsafe(32)
            self.sign_ins[_hash(answer["code"])] = sign_in
        mark = "&" if "?" in sign_in.client_address else "?"

        return RedirectResponse(f"{sign_in.client_address}{mark}{urlencode(answer)}", 302)

    async def token(self, request: Request) -> Response:
        """Takes the code, once, for a token of this server."""
        self._forget_old()
        sent = await _form(request)
        sign_in = self.sign_ins.pop(_hash(sent.get("code", "")), None)
        if (
            sign_in is None
            or sign_in.tokens is None
            or sent.get("redirect_uri") != sign_in.client_address
            or not secrets.compare_digest(
                code_challenge(sent.get("code_verifier", "")).encode(), sign_in.client_challenge.encode()
            )
        ):
            return JSONResponse({"error": "invalid_grant"}, 400)
        token = secrets.token_urlsafe(32)
        self.sessions[_hash(token)] = Session(sign_in.traderspost.oauth, sign_in.tokens)

        return JSONResponse(
            {
                "access_token": token,
                "token_type": "Bearer",
                "expires_in": SESSION_SECONDS,
                "scope": " ".join(sign_in.tokens.scopes),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def revoke(self, request: Request) -> Response:
        """Signs out: here, and at TradersPost."""
        session = self.sessions.pop(_hash((await _form(request)).get("token", "")), None)
        if session is not None:
            async with session.lock:
                await session.oauth.revoke(session.tokens.refresh_token or session.tokens.access_token)

        return Response()

    # --- The calls --------------------------------------------------------------------------------------------------------------------

    async def pass_on(self, request: Request) -> Response:
        """Sends an allowed call to TradersPost, once. It is never repeated: an order without an answer may have reached the broker."""
        session = self._session(request)
        path = request.scope["raw_path"].decode("ascii").partition("?")[0]
        if "%2e" in path.lower() or not any(
            request.method == method and pattern.fullmatch(path) for method, pattern in ALLOWED
        ):
            raise Refused(403, "not_allowed_here", "The server of this app does not pass on this call.")
        headers = {name: request.headers[name] for name in SENT_ON if name in request.headers}
        try:
            headers["authorization"] = f"Bearer {await self._access_token(session)}"
            answer = await self.http.request(
                request.method,
                f"{self.api}{path}" + (f"?{request.url.query}" if request.url.query else ""),
                headers=headers,
                content=await request.body(),
                follow_redirects=False,
            )
        except (httpx.TransportError, TradersPostError) as error:
            raise Refused(
                504, "no_answer", "TradersPost did not answer. The call may have arrived: look before you repeat it."
            ) from error

        return Response(
            answer.content,
            answer.status_code,
            {name: answer.headers[name] for name in SENT_BACK if name in answer.headers},
        )

    def _session(self, request: Request) -> Session:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        session = self.sessions.get(_hash(token)) if scheme.lower() == "bearer" else None
        if session is None or session.ends < time.monotonic():
            raise Refused(401, "unauthorized", "Sign in first.")

        return session

    async def _access_token(self, session: Session) -> str:
        """The token for TradersPost, renewed when it is about to end. The renewal goes on when the caller gives up."""
        if session.tokens.expired(60):
            await asyncio.shield(self._renew(session))

        return session.tokens.access_token

    async def _renew(self, session: Session) -> None:
        async with session.lock:
            if not session.tokens.expired(60):
                return
            refresh_token = session.tokens.refresh_token
            if not refresh_token:
                raise Refused(401, "unauthorized", "The sign-in has ended. Sign in again.")
            # Gone before it is sent: sending one twice ends the whole sign-in.
            session.tokens = replace(session.tokens, refresh_token="")
            try:
                session.tokens = await session.oauth.refresh(refresh_token)
            except OAuthError as error:
                if not error.retryable:
                    raise Refused(401, "unauthorized", "The sign-in has ended. Sign in again.") from error
                session.tokens = replace(
                    session.tokens, refresh_token=refresh_token
                )  # it was refused before it was spent
                raise

    async def _register(self) -> Registered:
        """Makes this server known to TradersPost, at the first sign-in."""
        if self.registered is None or self.registered.ends < time.monotonic():
            config = OAuthConfig(base_url=self.api, http_client=self.http)
            metadata = await AsyncOAuth(config).discover()
            app = await AsyncOAuth(config).register(self.name, f"{self.address}/oauth/back")
            config = replace(config, client_id=app.client_id).with_metadata(metadata)
            self.registered = Registered(AsyncOAuth(config), metadata.issuer)

        return self.registered

    def _forget_old(self) -> None:
        now = time.monotonic()
        self.sign_ins = {key: one for key, one in self.sign_ins.items() if one.ends > now}
        self.sessions = {key: one for key, one in self.sessions.items() if one.ends > now}


def _hash(secret: str) -> str:
    return sha256(secret.encode()).hexdigest()


def _without_port(address: str) -> str:
    """On this computer the port can change, so it does not count there."""
    here = re.fullmatch(r"(http://(?:localhost|127\.0\.0\.1))(?::[0-9]+)?/?", address)

    return f"{here[1]}/" if here else address


async def _form(request: Request) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}

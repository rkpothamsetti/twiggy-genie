"""Sign in with Google: send the browser there, then ask Google who came back."""

import base64
import hashlib
import json
import logging
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx2

from app.config import Settings
from app.errors import AppError

log = logging.getLogger("twiggy.google")
SIGN_IN_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CALLBACK = "/api/auth/google/callback"


@dataclass(frozen=True)
class GoogleUser:
    google_id: str
    email: str


def _derive(ticket: str, purpose: str) -> str:
    digest = hashlib.sha256(f"{purpose}:{ticket}".encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class GoogleSignIn:
    """The browser keeps one random secret, the ticket, in a cookie. Everything that must match
    when it returns is made from it, so a sign-in started by someone else can never be finished
    here."""

    def __init__(self, settings: Settings, http_client: httpx2.AsyncClient | None = None):
        self._id = settings.google_client_id
        self._secret = settings.google_client_secret.get_secret_value()
        self._return_to = settings.public_base_url + CALLBACK
        self._http = http_client

    @property
    def is_on(self) -> bool:
        return bool(self._id and self._secret)

    def start(self) -> tuple[str, str]:
        """The ticket for the cookie, and Google's address to send the browser to."""
        if not self.is_on:
            raise AppError("NOT_SET_UP", "Google sign-in is not set up here.", status=503)
        ticket = secrets.token_urlsafe(32)
        challenge = hashlib.sha256(ticket.encode()).digest()
        query = {
            "client_id": self._id,
            "redirect_uri": self._return_to,
            "response_type": "code",
            "scope": "openid email",
            "state": _derive(ticket, "state"),
            "nonce": _derive(ticket, "nonce"),
            "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
        return ticket, f"{SIGN_IN_URL}?{urlencode(query)}"

    async def finish(self, ticket: str, state: str, code: str) -> GoogleUser:
        right_state = _derive(ticket, "state")
        if not ticket or not secrets.compare_digest(state.encode(), right_state.encode()):
            raise _failed("wrong state")
        self._http = self._http or httpx2.AsyncClient(timeout=10)
        try:
            answer = await self._http.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self._id,
                    "client_secret": self._secret,
                    "redirect_uri": self._return_to,
                    "grant_type": "authorization_code",
                    "code_verifier": ticket,
                },
            )
            # It comes straight from Google over HTTPS, so its signature needs no check. This is
            # what Google's own guide says. A token from a browser would need one.
            body = answer.raise_for_status().json()["id_token"].split(".")[1]
            facts = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            return self._check(facts, _derive(ticket, "nonce"))
        except (httpx2.HTTPError, KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
            raise _failed(type(e).__name__) from e

    def _check(self, facts: dict, nonce: str) -> GoogleUser:
        problems = {
            "issuer": facts["iss"] not in ISSUERS,
            "audience": facts["aud"] != self._id,
            "expired": facts["exp"] < time.time(),
            "nonce": facts["nonce"] != nonce,
            "unverified email": facts.get("email_verified") is not True,
        }
        if wrong := [name for name, is_wrong in problems.items() if is_wrong]:
            raise _failed(", ".join(wrong))
        google_id, email = facts["sub"], facts["email"].lower()
        if not google_id or not 0 < len(email) <= 254:
            raise _failed("no identity")
        return GoogleUser(google_id, email)


def _failed(reason: str) -> AppError:
    log.warning("google sign-in refused: %s", reason)
    return AppError("GOOGLE_FAILED", "Google sign-in did not work.", status=401)

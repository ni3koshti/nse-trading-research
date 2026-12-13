"""Read-only Angel One SmartAPI adapter for the provider pilot."""
from __future__ import annotations

from getpass import getpass
import os
import time
from typing import Iterable

import requests


LOGIN_URL = "https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword"
HISTORICAL_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData"


class AngelOnePilotError(RuntimeError):
    pass


class AngelOneReadOnlyClient:
    ALLOWED_URLS = {LOGIN_URL, HISTORICAL_URL}

    def __init__(self, api_key: str | None = None, client_code: str | None = None,
                 session: requests.Session | None = None) -> None:
        self.api_key = api_key or os.getenv("ANGELONE_API_KEY")
        self.client_code = client_code or os.getenv("ANGELONE_CLIENT_CODE")
        self.session = session or requests.Session()
        self.access_token: str | None = None
        self.session_error: dict | None = None

    def authenticate_interactive(self) -> dict:
        if not self.api_key:
            raise AngelOnePilotError("ANGELONE_API_KEY is not configured")
        if not self.client_code:
            raise AngelOnePilotError("ANGELONE_CLIENT_CODE is not configured")
        pin = getpass("Angel One PIN (hidden): ")
        totp = getpass("Angel One current TOTP (hidden): ")
        if not pin or not totp:
            raise AngelOnePilotError("Interactive PIN and TOTP are required")

        payload = {
            "clientcode": self.client_code,
            "password": pin,
            "totp": "".join(totp.split()),
        }
        response = self.session.post(
            LOGIN_URL,
            headers={
                "X-PrivateKey": self.api_key,
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-SourceID": "WEB",
            },
            json=payload,
            timeout=30,
        )
        if response.status_code == 401:
            raise AngelOnePilotError("Authentication rejected (HTTP 401)")
        if response.status_code == 403:
            raise AngelOnePilotError("Authentication forbidden (HTTP 403)")
        if not response.ok:
            raise AngelOnePilotError(
                f"Authentication failed (HTTP {response.status_code})"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise AngelOnePilotError("Authentication returned invalid JSON") from exc
        if body.get("status") is False:
            message = body.get("message") or "unknown authentication error"
            raise AngelOnePilotError(f"Authentication rejected: {message}")
        data = body.get("data") or {}
        token = data.get("jwtToken")
        if not token:
            raise AngelOnePilotError("Authentication response did not contain a JWT")
        self.access_token = token
        # PIN and TOTP exist only in local variables; never persist or expose them.
        return {
            "status": "authenticated",
            "client_code_present": bool(self.client_code),
            "refresh_token_present": bool(data.get("refreshToken")),
            "feed_token_present": bool(data.get("feedToken")),
        }

    def get_historical(self, symbol_token: str, from_date: str, to_date: str,
                       *, interval: str = "ONE_DAY") -> list:
        if not self.access_token:
            raise AngelOnePilotError("A read-only session is required")
        if interval != "ONE_DAY":
            raise AngelOnePilotError("This pilot allows only ONE_DAY")
        response = self._request_historical(symbol_token, from_date, to_date)
        body = response.json()
        if response.status_code == 401:
            raise AngelOnePilotError("Session expired (HTTP 401)")
        if response.status_code == 403:
            raise AngelOnePilotError("Market-data request forbidden (HTTP 403)")
        if response.status_code == 429:
            raise AngelOnePilotError("Rate limit reached (HTTP 429)")
        if not response.ok:
            raise AngelOnePilotError(
                f"Historical candle request failed (HTTP {response.status_code})"
            )
        if body.get("status") is False:
            raise AngelOnePilotError(
                f"Historical candle request rejected: {body.get('message') or 'unknown error'}"
            )
        return body.get("data") or []

    def _request_historical(self, symbol_token: str, from_date: str, to_date: str,
                            *, max_attempts: int = 4) -> requests.Response:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "X-PrivateKey": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        payload = {
            "exchange": "NSE",
            "symboltoken": str(symbol_token),
            "interval": "ONE_DAY",
            "fromdate": f"{from_date} 09:15",
            "todate": f"{to_date} 15:30",
        }
        delay = 1.0
        last_error: requests.Response | None = None
        for attempt in range(max_attempts):
            try:
                response = self.session.post(
                    HISTORICAL_URL,
                    headers=headers,
                    json=payload,
                    timeout=30,
                )
            except requests.RequestException as exc:
                last_error = None
                if attempt == max_attempts - 1:
                    raise AngelOnePilotError(f"Historical request transport error: {exc}") from exc
                time.sleep(delay)
                delay *= 2
                continue
            if response.status_code not in {429, 500, 502, 503, 504}:
                return response
            last_error = response
            if attempt == max_attempts - 1:
                return response
            time.sleep(delay)
            delay *= 2
        if last_error is not None:
            return last_error
        raise AngelOnePilotError("Historical request retry loop exhausted")


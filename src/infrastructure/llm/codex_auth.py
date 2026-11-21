"""The ChatGPT OAuth session behind the `codex` provider.

Same protocol and same file as forge-videos (`forge/services/codex_auth.py`,
itself adapted from Hermes Agent, MIT): by default the official Codex login at
`~/.codex/auth.json`, read and refreshed in place — never copied. The lock is
`<file>.lock` through `filelock`, the same one forge takes, so the two projects
never rotate the refresh token at the same time. Tokens are never printed or
logged.

There is no login command here on purpose: `codex login` (or
`forge auth codex login` pointed at another file) owns that.
"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import time
from pathlib import Path

import requests
from filelock import FileLock

from infrastructure.llm.base import LLMAuthError

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
TOKEN_URL = "https://auth.openai.com/oauth/token"
_LOGIN = "ChatGPT session missing or invalid; run `codex login` and try again"
_REFRESH_MARGIN = 120


def token_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return claims if isinstance(claims, dict) else {}
    except (ValueError, IndexError, UnicodeError):
        return {}


def request_headers(token: str) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "AcervoResearch/2.0.0",
        "originator": "acervo-research",
    }
    auth = token_claims(token).get("https://api.openai.com/auth", {})
    if isinstance(auth, dict):
        account = auth.get("chatgpt_account_id")
        residency = auth.get("chatgpt_data_residency") or auth.get("chatgpt_compute_residency")
        if isinstance(account, str) and account:
            headers["ChatGPT-Account-ID"] = account
        if isinstance(residency, str) and residency.strip():
            headers["x-openai-internal-codex-residency"] = residency.strip()
    return headers


class CodexCredentials:
    def __init__(self, path: Path, *, session: requests.Session | None = None):
        self.path = Path(path)
        self.session = session

    def _read(self) -> dict:
        try:
            store = json.loads(self.path.read_text(encoding="utf-8"))
            token = store["tokens"]["access_token"]
            if (store.get("auth_mode") not in (None, "chatgpt")
                    or not isinstance(token, str) or not token.strip()):
                raise ValueError("no OAuth token")
            return store
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise LLMAuthError(f"{_LOGIN} (auth file: {self.path})") from error

    def _save(self, store: dict) -> None:
        fd, name = tempfile.mkstemp(prefix=".oauth-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(store, output, ensure_ascii=False)
                output.flush()
                os.fsync(output.fileno())
            os.chmod(name, 0o600)
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def access_token(self) -> str:
        """A token valid for at least two more minutes, refreshing if needed."""
        self._read()  # a missing login creates no lock file
        with FileLock(str(self.path) + ".lock", timeout=30):
            store = self._read()
            tokens = store["tokens"]
            token = tokens["access_token"].strip()
            expiry = token_claims(token).get("exp", tokens.get("expires_at", 0))
            if isinstance(expiry, (int, float)) and expiry > time.time() + _REFRESH_MARGIN:
                return token
            refresh = tokens.get("refresh_token")
            if not isinstance(refresh, str) or not refresh.strip():
                raise LLMAuthError(_LOGIN)
            post = (self.session or requests).post
            try:
                response = post(TOKEN_URL, json={"grant_type": "refresh_token",
                                                 "refresh_token": refresh,
                                                 "client_id": CLIENT_ID}, timeout=20)
                response.raise_for_status()
                updated = response.json()
                token = updated["access_token"]
                if not isinstance(token, str) or not token.strip():
                    raise ValueError("no refreshed access token")
            except (requests.RequestException, ValueError, KeyError, TypeError):
                raise LLMAuthError("could not refresh the ChatGPT session; "
                                   "run `codex login`") from None
            tokens["access_token"] = token.strip()
            for key in ("refresh_token", "id_token"):
                if isinstance(updated.get(key), str) and updated[key].strip():
                    tokens[key] = updated[key].strip()
            if isinstance(updated.get("expires_in"), (int, float)):
                tokens["expires_at"] = time.time() + updated["expires_in"]
            store["last_refresh"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self._save(store)
            return token.strip()

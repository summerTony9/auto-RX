from __future__ import annotations

import base64
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .config import Config, ConfigError, normalize_authorization

LOGGER = logging.getLogger(__name__)

DEFAULT_RSA_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAlmiKwI2pAQ+FslDScqto
fNe870QbT7FRhmkNvu9Yshzbn9bgXoOILFUJglWj2NMzh1YLFvb4NNJDij7xOhm6
nk0LcXD9aO6HNbZ5h7ld9m27RI9tlkKI0KSOUIz+F/rqJRsZ0PR72LrHZhVRRRPI
AW6+UF6KtW9/sNmhmYJklYd/EpVHwKBLOSIBiI4FoHe1d+BZ+smpNF1AsIbGjlF2
7ESs7AkU1FD6NEOk4W9BzkozCquDGZ7IZHN02vrlcOZ0qE3Bbl4zsUc9uh+rhxEb
6EXPkMTCfKkl9arsMV0MrLtduSGZY96tYZAzDxoZ/cDcj7ej8WXMgHR2GtVmEmcl
RQIDAQAB
-----END PUBLIC KEY-----"""

PostRequestCallable = Callable[
    [str, Mapping[str, str], bytes, float],
    tuple[int, Mapping[str, str], str],
]


class AuthRefreshError(RuntimeError):
    """The monitor could not obtain a fresh authorization token."""


def default_post_requester(
    url: str,
    headers: Mapping[str, str],
    body: bytes,
    timeout: float,
) -> tuple[int, Mapping[str, str], str]:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = getattr(response, "status", response.getcode())
        charset = response.headers.get_content_charset() or "utf-8"
        text = response.read().decode(charset, errors="replace")
        return int(status), dict(response.headers.items()), text


class AuthManager:
    def __init__(
        self,
        config: Config,
        login_requester: PostRequestCallable | None = None,
    ) -> None:
        self.config = config
        self.login_requester = login_requester or default_post_requester
        self._authorization: str | None = None

    def can_refresh(self) -> bool:
        return self.config.has_login_credentials()

    def get_authorization(self) -> str:
        if self._authorization:
            return self._authorization
        return self.config.get_authorization()

    def refresh_authorization(self) -> str:
        if not self.can_refresh():
            raise AuthRefreshError(
                "SME_LOGIN_USERNAME and SME_LOGIN_PASSWORD are required"
            )

        payload = {
            "username": self.config.login_username,
            "password": self._encode_password(self.config.login_password),
        }
        if self.config.login_request_format == "json":
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            content_type = "application/json;charset=UTF-8"
        else:
            body = urllib.parse.urlencode(payload).encode("utf-8")
            content_type = "application/x-www-form-urlencoded;charset=UTF-8"

        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": content_type,
            "Origin": "https://www.smeservice.com",
            "Referer": "https://www.smeservice.com/wx-xcx/jrjgd/login",
            "User-Agent": "sme-monitor/0.1",
        }

        try:
            status, _headers, text = self.login_requester(
                self.config.login_url,
                headers,
                body,
                float(self.config.request_timeout_seconds),
            )
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AuthRefreshError(f"login request failed: {exc}") from exc
        except Exception as exc:  # defensive: requester may be test or custom code
            raise AuthRefreshError(f"unexpected login request failure: {exc}") from exc

        if status in (401, 403):
            raise AuthRefreshError(f"login rejected with HTTP {status}")
        if status >= 400:
            raise AuthRefreshError(f"login failed with HTTP {status}")

        try:
            response_payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise AuthRefreshError("login response is not valid JSON") from exc
        if not isinstance(response_payload, dict):
            raise AuthRefreshError("login response root is not an object")

        if not _response_is_success(response_payload):
            raise AuthRefreshError(_response_message(response_payload))

        token = _find_token(response_payload)
        if not token:
            raise AuthRefreshError("login response did not include a token")

        authorization = normalize_authorization(token)
        self._authorization = authorization
        self._write_authorization_file(authorization)
        LOGGER.info("Refreshed SME authorization token")
        return authorization

    def _write_authorization_file(self, authorization: str) -> None:
        if self.config.authorization_file is None:
            return
        try:
            self.config.authorization_file.parent.mkdir(parents=True, exist_ok=True)
            self.config.authorization_file.write_text(
                f"{authorization}\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise ConfigError(
                f"Cannot write SME_AUTHORIZATION_FILE: {self.config.authorization_file}"
            ) from exc

    def _encode_password(self, password: str) -> str:
        if self.config.login_password_encoding == "plain":
            return password
        if self.config.login_password_encoding == "base64":
            return base64.b64encode(password.encode("utf-8")).decode("ascii")
        if self.config.login_password_encoding == "rsa":
            return _rsa_encrypt(password, self.config.login_rsa_public_key)
        raise AuthRefreshError(
            f"unsupported password encoding: {self.config.login_password_encoding}"
        )


def _response_is_success(payload: Mapping[str, Any]) -> bool:
    code = payload.get("code", payload.get("status"))
    if code is None:
        return bool(_find_token(payload))
    return str(code) in {"200", "200000"}


def _response_message(payload: Mapping[str, Any]) -> str:
    message = payload.get("message") or payload.get("msg") or payload.get("error")
    if message:
        return str(message)
    code = payload.get("code", payload.get("status", "unknown"))
    return f"login response code {code}"


def _find_token(value: Any) -> str | None:
    token_keys = {"token", "access_token", "accesstoken", "authorization"}
    if isinstance(value, dict):
        for key in ("token", "TOKEN", "access_token", "accessToken", "Authorization"):
            token = value.get(key)
            if isinstance(token, str) and token.strip():
                return token.strip()
        for key, nested in value.items():
            if str(key).lower() in token_keys and isinstance(nested, str) and nested.strip():
                return nested.strip()
            found = _find_token(nested)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_token(item)
            if found:
                return found
    return None


def _rsa_encrypt(value: str, configured_public_key: str) -> str:
    public_key_text = configured_public_key.strip() or DEFAULT_RSA_PUBLIC_KEY
    if "BEGIN PUBLIC KEY" not in public_key_text:
        public_key_text = _format_public_key(public_key_text)
    try:
        public_key = serialization.load_pem_public_key(public_key_text.encode("ascii"))
        encrypted = public_key.encrypt(value.encode("utf-8"), padding.PKCS1v15())
    except Exception as exc:
        raise AuthRefreshError("RSA password encryption failed") from exc
    return base64.b64encode(encrypted).decode("ascii")


def _format_public_key(value: str) -> str:
    compact = "".join(value.split())
    lines = [compact[index : index + 64] for index in range(0, len(compact), 64)]
    return "-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----"

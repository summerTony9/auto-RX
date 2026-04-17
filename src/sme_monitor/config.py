from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


class ConfigError(ValueError):
    """Invalid environment configuration."""


@dataclass(frozen=True)
class Config:
    authorization: str = ""
    authorization_file: Path | None = None
    login_username: str = ""
    login_password: str = ""
    login_url: str = "https://www.smeservice.com/wx-xcx/rxapi/sys/auth/api/login"
    login_password_encoding: str = "rsa"
    login_request_format: str = "json"
    login_rsa_public_key: str = ""

    notify_mode: str = "smtp"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: list[str] = field(default_factory=list)
    cookie: str | None = None
    api_url: str = "https://www.smeservice.com/wx-xcx/rxapi/buildView"
    hall_url: str = "https://www.smeservice.com/wx-xcx/jrjgd/jrcp/xqgl/hall/tab/router"
    poll_seconds: int = 300
    page_size: int = 20
    max_pages: int = 5
    state_path: Path = Path("/data/state.json")
    request_timeout_seconds: int = 20
    request_retries: int = 3
    smtp_mode: str = "starttls"
    send_baseline: bool = True
    error_notify_cooldown_seconds: int = 3600
    offline_failure_threshold: int = 1

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        notify_mode = _get(env, "SME_NOTIFY_MODE", "smtp").lower()
        if notify_mode not in {"smtp", "console"}:
            raise ConfigError("SME_NOTIFY_MODE must be one of: smtp, console")

        authorization = _get(env, "SME_AUTHORIZATION")
        authorization_file_raw = _get(env, "SME_AUTHORIZATION_FILE")
        authorization_file = Path(authorization_file_raw) if authorization_file_raw else None
        login_username = _get(env, "SME_LOGIN_USERNAME")
        login_password = _get(env, "SME_LOGIN_PASSWORD")

        required: list[str] = []
        if login_username and not login_password:
            required.append("SME_LOGIN_PASSWORD")
        if login_password and not login_username:
            required.append("SME_LOGIN_USERNAME")
        if not authorization and authorization_file is None and not (
            login_username and login_password
        ):
            required.append(
                "SME_AUTHORIZATION or SME_AUTHORIZATION_FILE or SME_LOGIN_USERNAME/SME_LOGIN_PASSWORD"
            )
        if notify_mode == "smtp":
            required.extend(
                [
                    "SMTP_HOST",
                    "SMTP_PORT",
                    "SMTP_USER",
                    "SMTP_PASSWORD",
                    "SMTP_FROM",
                    "SMTP_TO",
                ]
            )
        missing = [name for name in required if not _get(env, name)]
        if missing:
            raise ConfigError(
                "Missing required environment variables: " + ", ".join(sorted(missing))
            )

        smtp_mode = _get(env, "SME_SMTP_MODE", "starttls").lower()
        if smtp_mode not in {"starttls", "ssl", "plain"}:
            raise ConfigError("SME_SMTP_MODE must be one of: starttls, ssl, plain")

        login_password_encoding = _get(
            env,
            "SME_LOGIN_PASSWORD_ENCODING",
            "rsa",
        ).lower()
        if login_password_encoding not in {"rsa", "base64", "plain"}:
            raise ConfigError(
                "SME_LOGIN_PASSWORD_ENCODING must be one of: rsa, base64, plain"
            )

        login_request_format = _get(env, "SME_LOGIN_REQUEST_FORMAT", "json").lower()
        if login_request_format not in {"json", "form"}:
            raise ConfigError("SME_LOGIN_REQUEST_FORMAT must be one of: json, form")

        return cls(
            authorization=normalize_authorization(authorization),
            authorization_file=authorization_file,
            login_username=login_username,
            login_password=login_password,
            login_url=_get(
                env,
                "SME_LOGIN_URL",
                "https://www.smeservice.com/wx-xcx/rxapi/sys/auth/api/login",
            ),
            login_password_encoding=login_password_encoding,
            login_request_format=login_request_format,
            login_rsa_public_key=_get(env, "SME_LOGIN_RSA_PUBLIC_KEY"),
            notify_mode=notify_mode,
            cookie=_get(env, "SME_COOKIE") or None,
            smtp_host=_get(env, "SMTP_HOST"),
            smtp_port=_int_env(env, "SMTP_PORT", 587, minimum=1),
            smtp_user=_get(env, "SMTP_USER"),
            smtp_password=_get(env, "SMTP_PASSWORD"),
            smtp_from=_get(env, "SMTP_FROM"),
            smtp_to=_list_env(env, "SMTP_TO") if notify_mode == "smtp" else [],
            poll_seconds=_int_env(env, "SME_POLL_SECONDS", 300, minimum=1),
            page_size=_int_env(env, "SME_PAGE_SIZE", 20, minimum=1),
            max_pages=_int_env(env, "SME_MAX_PAGES", 5, minimum=1),
            state_path=Path(_get(env, "SME_STATE_PATH", "/data/state.json")),
            request_timeout_seconds=_int_env(
                env,
                "SME_REQUEST_TIMEOUT_SECONDS",
                20,
                minimum=1,
            ),
            request_retries=_int_env(env, "SME_REQUEST_RETRIES", 3, minimum=1),
            smtp_mode=smtp_mode,
            send_baseline=_bool_env(env, "SME_SEND_BASELINE", True),
            error_notify_cooldown_seconds=_int_env(
                env,
                "SME_ERROR_NOTIFY_COOLDOWN_SECONDS",
                3600,
                minimum=0,
            ),
            offline_failure_threshold=_int_env(
                env,
                "SME_OFFLINE_FAILURE_THRESHOLD",
                1,
                minimum=1,
            ),
        )

    def get_authorization(self) -> str:
        if self.authorization_file is not None:
            try:
                file_value = self.authorization_file.read_text(encoding="utf-8").strip()
            except OSError as exc:
                if self.authorization:
                    return self.authorization
                raise ConfigError(
                    f"Cannot read SME_AUTHORIZATION_FILE: {self.authorization_file}"
                ) from exc

            if file_value:
                return normalize_authorization(file_value)
            if self.authorization:
                return self.authorization
            raise ConfigError(f"SME_AUTHORIZATION_FILE is empty: {self.authorization_file}")

        if self.authorization:
            return self.authorization
        raise ConfigError("Missing login token: set SME_AUTHORIZATION or SME_AUTHORIZATION_FILE")

    def has_login_credentials(self) -> bool:
        return bool(self.login_username and self.login_password)


def _get(env: Mapping[str, str], name: str, default: str = "") -> str:
    value = env.get(name, default)
    return value.strip() if isinstance(value, str) else str(value).strip()


def _int_env(env: Mapping[str, str], name: str, default: int, minimum: int) -> int:
    value = _get(env, name, str(default))
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if parsed < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return parsed


def _bool_env(env: Mapping[str, str], name: str, default: bool) -> bool:
    value = _get(env, name, "true" if default else "false").lower()
    if value in {"1", "true", "yes", "y", "on"}:
        return True
    if value in {"0", "false", "no", "n", "off"}:
        return False
    raise ConfigError(f"{name} must be a boolean")


def _list_env(env: Mapping[str, str], name: str) -> list[str]:
    values = [item.strip() for item in _get(env, name).split(",") if item.strip()]
    if not values:
        raise ConfigError(f"{name} must contain at least one email address")
    return values


def normalize_authorization(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if value.lower().startswith("bearer "):
        return value
    return f"Bearer {value}"

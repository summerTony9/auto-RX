import base64
import json

import pytest

from sme_monitor.auth import AuthManager, AuthRefreshError, _rsa_encrypt
from sme_monitor.config import Config


def make_config(tmp_path, **overrides):
    values = dict(
        authorization_file=tmp_path / "authorization.txt",
        login_username="user",
        login_password="password",
        login_url="https://auth.example/login",
        login_password_encoding="plain",
        login_request_format="json",
        notify_mode="console",
        request_timeout_seconds=7,
    )
    values.update(overrides)
    return Config(**values)


def test_auth_manager_logs_in_and_writes_authorization_file(tmp_path):
    calls = []

    def requester(url, headers, body, timeout):
        calls.append((url, headers, json.loads(body.decode("utf-8")), timeout))
        return 200, {}, json.dumps({"code": 200, "token": "new.token"})

    config = make_config(tmp_path)
    manager = AuthManager(config, login_requester=requester)

    authorization = manager.refresh_authorization()

    assert authorization == "Bearer new.token"
    assert config.authorization_file.read_text(encoding="utf-8") == "Bearer new.token\n"
    assert manager.get_authorization() == "Bearer new.token"
    assert calls == [
        (
            "https://auth.example/login",
            {
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json;charset=UTF-8",
                "Origin": "https://www.smeservice.com",
                "Referer": "https://www.smeservice.com/wx-xcx/jrjgd/login",
                "User-Agent": "sme-monitor/0.1",
            },
            {"username": "user", "password": "password"},
            7.0,
        )
    ]


def test_auth_manager_base64_encodes_password_by_default(tmp_path):
    calls = []

    def requester(url, headers, body, timeout):
        calls.append(json.loads(body.decode("utf-8")))
        return 200, {}, json.dumps({"code": 200, "token": "new.token"})

    manager = AuthManager(
        make_config(tmp_path, login_password_encoding="base64"),
        login_requester=requester,
    )

    manager.refresh_authorization()

    assert calls == [{"username": "user", "password": "cGFzc3dvcmQ="}]


def test_auth_manager_can_send_form_login_request(tmp_path):
    calls = []

    def requester(url, headers, body, timeout):
        calls.append((headers["Content-Type"], body.decode("utf-8")))
        return 200, {}, json.dumps({"code": 200, "token": "new.token"})

    manager = AuthManager(
        make_config(tmp_path, login_request_format="form"),
        login_requester=requester,
    )

    manager.refresh_authorization()

    assert calls == [
        ("application/x-www-form-urlencoded;charset=UTF-8", "username=user&password=password")
    ]


def test_rsa_password_encoding_returns_base64_ciphertext():
    encrypted = _rsa_encrypt("password", "")

    decoded = base64.b64decode(encrypted)
    assert len(decoded) == 256
    assert encrypted != "password"
    assert encrypted != "cGFzc3dvcmQ="


def test_auth_manager_extracts_nested_token(tmp_path):
    def requester(url, headers, body, timeout):
        return 200, {}, json.dumps({"code": 200, "result": {"TOKEN": "nested.token"}})

    manager = AuthManager(make_config(tmp_path), login_requester=requester)

    assert manager.refresh_authorization() == "Bearer nested.token"


def test_auth_manager_reports_login_rejection(tmp_path):
    def requester(url, headers, body, timeout):
        return 200, {}, json.dumps({"code": 500, "msg": "bad credentials"})

    manager = AuthManager(make_config(tmp_path), login_requester=requester)

    with pytest.raises(AuthRefreshError, match="bad credentials"):
        manager.refresh_authorization()

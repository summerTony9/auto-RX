import pytest

from sme_monitor.config import Config, ConfigError


def test_config_reports_missing_required_values():
    with pytest.raises(ConfigError) as exc_info:
        Config.from_env({})

    message = str(exc_info.value)
    assert "SME_AUTHORIZATION or SME_AUTHORIZATION_FILE" in message
    assert "SMTP_HOST" in message
    assert "SMTP_TO" in message


def test_config_parses_required_and_optional_values(tmp_path):
    config = Config.from_env(
        {
            "SME_AUTHORIZATION": "Bearer token",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": "465",
            "SMTP_USER": "user",
            "SMTP_PASSWORD": "password",
            "SMTP_FROM": "from@example.com",
            "SMTP_TO": "a@example.com, b@example.com",
            "SME_STATE_PATH": str(tmp_path / "state.json"),
            "SME_SMTP_MODE": "ssl",
            "SME_SEND_BASELINE": "true",
            "SME_OFFLINE_FAILURE_THRESHOLD": "2",
        }
    )

    assert config.smtp_port == 465
    assert config.smtp_to == ["a@example.com", "b@example.com"]
    assert config.state_path == tmp_path / "state.json"
    assert config.smtp_mode == "ssl"
    assert config.send_baseline is True
    assert config.offline_failure_threshold == 2


def test_console_notify_mode_does_not_require_smtp(tmp_path):
    config = Config.from_env(
        {
            "SME_AUTHORIZATION": "Bearer token",
            "SME_NOTIFY_MODE": "console",
            "SME_STATE_PATH": str(tmp_path / "state.json"),
        }
    )

    assert config.notify_mode == "console"
    assert config.smtp_to == []


def test_config_reads_authorization_from_file(tmp_path):
    token_file = tmp_path / "authorization.txt"
    token_file.write_text("abc.def.ghi\n", encoding="utf-8")

    config = Config.from_env(
        {
            "SME_AUTHORIZATION_FILE": str(token_file),
            "SME_NOTIFY_MODE": "console",
        }
    )

    assert config.get_authorization() == "Bearer abc.def.ghi"

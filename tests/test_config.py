from pathlib import Path

import pytest

from app.config import (
    DEFAULT_API_BASE_URL,
    DEFAULT_API_FILE_BASE_URL,
    ConfigError,
    load_config,
)


def base_env(**overrides: str) -> dict[str, str]:
    env = {
        "TELEGRAM_BOT_TOKEN": "123456:test-token",
        "TELEGRAM_ALLOWED_USER_IDS": "111, 222",
        "TELEGRAM_AUTH_USER_IDS": "222",
        "INSTAGRAM_COOKIES_FILE": "C:/private/instagram_cookies.txt",
        "MAX_UPLOAD_MB": "75",
    }
    env.update(overrides)
    return env


def test_load_config_parses_values():
    config = load_config(
        base_env(TELEGRAM_ALLOWED_GROUP_IDS="-1001234567890, -99887766")
    )

    assert config.telegram_bot_token == "123456:test-token"
    assert config.allowed_user_ids == frozenset({111, 222})
    assert config.auth_user_ids == frozenset({222})
    assert config.allowed_group_ids == frozenset({-1001234567890, -99887766})
    assert config.instagram_cookies_file == Path("C:/private/instagram_cookies.txt")
    assert config.max_upload_bytes == 75 * 1024 * 1024
    assert config.max_upload_mb == 75
    assert config.telegram_api_base_url == DEFAULT_API_BASE_URL
    assert config.telegram_api_file_base_url == DEFAULT_API_FILE_BASE_URL


def test_defaults_for_optional_settings():
    env = base_env()
    for key in (
        "TELEGRAM_AUTH_USER_IDS",
        "TELEGRAM_ALLOWED_GROUP_IDS",
        "INSTAGRAM_COOKIES_FILE",
        "MAX_UPLOAD_MB",
    ):
        env.pop(key, None)
    config = load_config(env)

    assert config.auth_user_ids == frozenset()
    assert config.allowed_group_ids == frozenset()
    assert config.instagram_cookies_file is None
    assert config.max_upload_mb == 50


def test_blank_optional_values_are_treated_as_unset():
    config = load_config(
        base_env(
            TELEGRAM_AUTH_USER_IDS="  ",
            TELEGRAM_ALLOWED_GROUP_IDS=" ",
            INSTAGRAM_COOKIES_FILE=" ",
        )
    )
    assert config.auth_user_ids == frozenset()
    assert config.allowed_group_ids == frozenset()
    assert config.instagram_cookies_file is None


def test_custom_telegram_api_urls_are_used_for_local_server_mode():
    config = load_config(
        base_env(
            TELEGRAM_API_BASE_URL="http://127.0.0.1:8081/bot",
            TELEGRAM_API_FILE_BASE_URL="http://127.0.0.1:8081/file/bot",
            MAX_UPLOAD_MB="2000",
        )
    )
    assert config.telegram_api_base_url == "http://127.0.0.1:8081/bot"
    assert config.telegram_api_file_base_url == "http://127.0.0.1:8081/file/bot"
    assert config.max_upload_mb == 2000


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        (base_env(TELEGRAM_BOT_TOKEN=""), "TELEGRAM_BOT_TOKEN is required"),
        (base_env(TELEGRAM_ALLOWED_USER_IDS=""), "TELEGRAM_ALLOWED_USER_IDS must contain"),
        (base_env(TELEGRAM_ALLOWED_USER_IDS="111,abc"), "not a numeric Telegram user ID"),
        (base_env(TELEGRAM_ALLOWED_USER_IDS="111,,222"), "has an empty entry"),
        (base_env(TELEGRAM_ALLOWED_USER_IDS="0"), "not a positive Telegram user ID"),
        (base_env(TELEGRAM_AUTH_USER_IDS="222,333"), "333"),
        (base_env(TELEGRAM_ALLOWED_GROUP_IDS="abc"), "not a numeric Telegram group chat ID"),
        (base_env(TELEGRAM_ALLOWED_GROUP_IDS="111"), "not a negative Telegram group chat ID"),
        (base_env(TELEGRAM_ALLOWED_GROUP_IDS="-1,, -2"), "has an empty entry"),
        (base_env(MAX_UPLOAD_MB="abc"), "whole number"),
        (base_env(MAX_UPLOAD_MB="0"), "between 1 and 2000"),
        (base_env(MAX_UPLOAD_MB="2001"), "between 1 and 2000"),
        (base_env(TELEGRAM_API_BASE_URL="api.telegram.org"), "must start with https:// or http://"),
        (base_env(TELEGRAM_API_FILE_BASE_URL="ftp://example.com"), "must start with https:// or http://"),
    ],
)
def test_invalid_configuration_is_rejected(env, expected):
    with pytest.raises(ConfigError) as exc_info:
        load_config(env)
    assert expected in str(exc_info.value)


def test_missing_token_error_does_not_echo_other_values():
    env = base_env(TELEGRAM_BOT_TOKEN="")
    with pytest.raises(ConfigError) as exc_info:
        load_config(env)
    assert "111" not in str(exc_info.value)


def test_load_config_reads_dotenv_when_no_mapping_given(tmp_path, monkeypatch):
    for key in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_ALLOWED_USER_IDS",
        "TELEGRAM_AUTH_USER_IDS",
        "TELEGRAM_ALLOWED_GROUP_IDS",
        "INSTAGRAM_COOKIES_FILE",
        "MAX_UPLOAD_MB",
        "TELEGRAM_API_BASE_URL",
        "TELEGRAM_API_FILE_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "TELEGRAM_BOT_TOKEN=123:from-dotenv\nTELEGRAM_ALLOWED_USER_IDS=111\n"
        "TELEGRAM_ALLOWED_GROUP_IDS=-100777\n",
        encoding="utf-8",
    )

    config = load_config()

    assert config.telegram_bot_token == "123:from-dotenv"
    assert config.allowed_user_ids == frozenset({111})
    assert config.allowed_group_ids == frozenset({-100777})

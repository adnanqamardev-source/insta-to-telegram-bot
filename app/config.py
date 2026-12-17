"""Load and validate environment configuration."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_API_BASE_URL = "https://api.telegram.org/bot"
DEFAULT_API_FILE_BASE_URL = "https://api.telegram.org/file/bot"
DEFAULT_MAX_UPLOAD_MB = 50
MAX_UPLOAD_MB_CEILING = 2000
BYTES_PER_MB = 1024 * 1024


class ConfigError(ValueError):
    """Raised when local configuration is missing or invalid."""


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    allowed_user_ids: frozenset[int]
    auth_user_ids: frozenset[int]
    instagram_cookies_file: Path | None
    max_upload_bytes: int
    telegram_api_base_url: str = DEFAULT_API_BASE_URL
    telegram_api_file_base_url: str = DEFAULT_API_FILE_BASE_URL
    allowed_group_ids: frozenset[int] = frozenset()

    @property
    def max_upload_mb(self) -> int:
        return self.max_upload_bytes // BYTES_PER_MB


def _optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_user_ids(raw: str | None, name: str, *, required: bool) -> frozenset[int]:
    if raw is None or not raw.strip():
        if required:
            raise ConfigError(f"{name} must contain at least one numeric Telegram user ID.")
        return frozenset()

    ids: set[int] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            raise ConfigError(
                f"{name} has an empty entry. Use comma-separated numeric IDs, e.g. 123456789,987654321."
            )
        try:
            value = int(token)
        except ValueError:
            raise ConfigError(f"{name} contains {token!r}, which is not a numeric Telegram user ID.") from None
        if value <= 0:
            raise ConfigError(f"{name} contains {value}, which is not a positive Telegram user ID.")
        ids.add(value)
    return frozenset(ids)


def _parse_group_ids(raw: str | None) -> frozenset[int]:
    """Parse optional negative Telegram group/supergroup chat IDs open to all members."""
    if raw is None or not raw.strip():
        return frozenset()

    ids: set[int] = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            raise ConfigError(
                "TELEGRAM_ALLOWED_GROUP_IDS has an empty entry. Use comma-separated negative group chat IDs, "
                "e.g. -1001234567890."
            )
        try:
            value = int(token)
        except ValueError:
            raise ConfigError(
                f"TELEGRAM_ALLOWED_GROUP_IDS contains {token!r}, which is not a numeric Telegram group chat ID."
            ) from None
        if value >= 0:
            raise ConfigError(
                f"TELEGRAM_ALLOWED_GROUP_IDS contains {value}, which is not a negative Telegram group chat ID."
            )
        ids.add(value)
    return frozenset(ids)


def _parse_base_url(raw: str | None, name: str, default: str) -> str:
    value = _optional(raw) or default
    if not value.startswith(("https://", "http://")):
        raise ConfigError(f"{name} must start with https:// or http://.")
    return value


def load_config(env: Mapping[str, str] | None = None) -> Config:
    """Build Config from the provided mapping, or from .env and the process environment."""
    if env is None:
        load_dotenv(dotenv_path=Path.cwd() / ".env", override=False)
        env = os.environ

    token = _optional(env.get("TELEGRAM_BOT_TOKEN"))
    if token is None:
        raise ConfigError(
            "TELEGRAM_BOT_TOKEN is required. Copy .env.example to .env and add the token from @BotFather."
        )

    allowed = _parse_user_ids(env.get("TELEGRAM_ALLOWED_USER_IDS"), "TELEGRAM_ALLOWED_USER_IDS", required=True)
    auth = _parse_user_ids(env.get("TELEGRAM_AUTH_USER_IDS"), "TELEGRAM_AUTH_USER_IDS", required=False)
    allowed_groups = _parse_group_ids(env.get("TELEGRAM_ALLOWED_GROUP_IDS"))

    extra_auth_ids = auth - allowed
    if extra_auth_ids:
        joined = ", ".join(str(user_id) for user_id in sorted(extra_auth_ids))
        raise ConfigError(
            "TELEGRAM_AUTH_USER_IDS contains IDs that are missing from TELEGRAM_ALLOWED_USER_IDS: " + joined
        )

    cookies_raw = _optional(env.get("INSTAGRAM_COOKIES_FILE"))
    cookies_file = Path(os.path.expandvars(cookies_raw)).expanduser() if cookies_raw else None

    max_mb_raw = _optional(env.get("MAX_UPLOAD_MB"))
    if max_mb_raw is None:
        max_mb = DEFAULT_MAX_UPLOAD_MB
    else:
        try:
            max_mb = int(max_mb_raw)
        except ValueError:
            raise ConfigError("MAX_UPLOAD_MB must be a whole number of megabytes.") from None
        if not 1 <= max_mb <= MAX_UPLOAD_MB_CEILING:
            raise ConfigError(f"MAX_UPLOAD_MB must be between 1 and {MAX_UPLOAD_MB_CEILING}.")

    api_base_url = _parse_base_url(env.get("TELEGRAM_API_BASE_URL"), "TELEGRAM_API_BASE_URL", DEFAULT_API_BASE_URL)
    api_file_base_url = _parse_base_url(
        env.get("TELEGRAM_API_FILE_BASE_URL"), "TELEGRAM_API_FILE_BASE_URL", DEFAULT_API_FILE_BASE_URL
    )

    return Config(
        telegram_bot_token=token,
        allowed_user_ids=allowed,
        auth_user_ids=auth,
        instagram_cookies_file=cookies_file,
        max_upload_bytes=max_mb * BYTES_PER_MB,
        telegram_api_base_url=api_base_url,
        telegram_api_file_base_url=api_file_base_url,
        allowed_group_ids=allowed_groups,
    )

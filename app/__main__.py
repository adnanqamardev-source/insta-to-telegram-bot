"""Run the bot with `python -m app`."""

from __future__ import annotations

import sys

from .bot import BotStartupError, configure_logging, run_bot
from .config import ConfigError, load_config


def main() -> int:
    configure_logging()
    try:
        config = load_config()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1
    try:
        run_bot(config)
    except BotStartupError as exc:
        print(f"Startup error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

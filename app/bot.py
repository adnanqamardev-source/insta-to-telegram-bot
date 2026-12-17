"""Telegram handlers and application wiring."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
import traceback
from pathlib import Path
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .captions import build_caption_plan, credit_block
from .config import BYTES_PER_MB, Config
from .instagram import (
    DownloadedPost,
    InstagramDownloader,
    InstagramError,
    InvalidInstagramLinkError,
    check_instagram_cookie_file,
    extract_instagram_urls,
)

logger = logging.getLogger(__name__)

_GENERIC_ERROR = "Something went wrong while handling that link. Check the bot log and try again."
_DOWNLOADING_STATUS = "Downloading the video…"
_UPLOADING_STATUS = "Uploading to Telegram…"
_PROGRESS_EDIT_INTERVAL = 3.0
_MAX_REMEMBERED_POSTS = 1000
MAX_QUEUED_PER_USER = 5
_SUPPORTED_CHAT_TYPES = frozenset({"private", "group", "supergroup"})
_GROUP_CHAT_TYPES = frozenset({"group", "supergroup"})
_GROUP_NOT_ENABLED_TEXT = (
    "This group isn't enabled for the bot yet. Ask the bot owner to add this chat ID to "
    "TELEGRAM_ALLOWED_GROUP_IDS in .env and restart the bot:\n{chat_id}"
)


class BotStartupError(RuntimeError):
    """A startup or runtime failure with a message that is safe to print."""


def _redact_text(text: str, secret: str | None) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


class _SecretRedactionFilter(logging.Filter):
    """Scrub a secret from log messages, arguments, and formatted tracebacks."""

    def __init__(self, secret: str) -> None:
        super().__init__()
        self.secret = secret

    def _scrub(self, value: Any) -> Any:
        if isinstance(value, str):
            return _redact_text(value, self.secret)
        try:
            text = str(value)
        except Exception:
            return value
        redacted = _redact_text(text, self.secret)
        return redacted if redacted != text else value

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _redact_text(record.msg, self.secret)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {key: self._scrub(value) for key, value in record.args.items()}
            else:
                record.args = tuple(self._scrub(value) for value in record.args)
        if record.exc_info:
            record.exc_text = _redact_text(logging.Formatter().formatException(record.exc_info), self.secret)
        elif record.exc_text:
            record.exc_text = _redact_text(record.exc_text, self.secret)
        return True


class DeliveryError(InstagramError):
    def __init__(self, source_url: str, *, stage: str) -> None:
        if stage == "video":
            message = (
                "Telegram didn't accept the video upload. It may be over Telegram's current limit, "
                "use an unsupported format, or the connection dropped.\n"
                f"Source: {source_url}"
            )
        else:
            message = (
                "The video was sent, but the rest of the long caption couldn't be delivered. "
                "Send the link again if you need the full caption.\n"
                f"Source: {source_url}"
            )
        super().__init__(message)


def _queued_status(ahead: int) -> str:
    if ahead == 1:
        return "Queued — 1 link ahead of this one…"
    return f"Queued — {ahead} links ahead of this one…"


def _format_progress_text(info: dict[str, Any]) -> str | None:
    downloaded = info.get("downloaded_bytes")
    if not isinstance(downloaded, (int, float)) or downloaded <= 0:
        return None
    total = info.get("total_bytes") or info.get("total_bytes_estimate")
    if isinstance(total, (int, float)) and total > 0:
        percent = min(100, int(downloaded * 100 / total))
        return (
            f"Downloading the video… {downloaded / BYTES_PER_MB:.1f} / "
            f"{total / BYTES_PER_MB:.1f} MB ({percent}%)"
        )
    return f"Downloading the video… {downloaded / BYTES_PER_MB:.1f} MB"


def _format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _ytdlp_version() -> str:
    try:
        from yt_dlp.version import __version__

        return str(__version__)
    except Exception:
        return "unknown"


class BotHandlers:
    """Handlers for private and group chats, with serialized downloads and overlapping uploads."""

    def __init__(
        self,
        *,
        downloader: InstagramDownloader,
        allowed_user_ids: frozenset[int],
        auth_user_ids: frozenset[int],
        max_upload_bytes: int,
        cookies_file: Path | None = None,
        ytdlp_version: str | None = None,
        started_at: float | None = None,
        max_queued_per_user: int = MAX_QUEUED_PER_USER,
        allowed_group_ids: frozenset[int] = frozenset(),
    ) -> None:
        self._downloader = downloader
        self._allowed_user_ids = allowed_user_ids
        self._auth_user_ids = auth_user_ids
        self._max_upload_bytes = max_upload_bytes
        self._cookies_file = cookies_file
        self._ytdlp_version = ytdlp_version
        self._started_at = started_at if started_at is not None else time.monotonic()
        self._max_queued_per_user = max_queued_per_user
        self._allowed_group_ids = allowed_group_ids
        self._download_lock = asyncio.Lock()
        self._pending = 0
        self._active_by_user: dict[int, int] = {}
        self._sent_posts: dict[str, tuple[int, list[tuple[int, int]]]] = {}

    @property
    def _max_upload_mb(self) -> int:
        return self._max_upload_bytes // BYTES_PER_MB

    def _can_use(self, user_id: int, chat: Any) -> bool:
        """Allowlisted users can use the bot anywhere; open group chats allow every member."""
        if user_id in self._allowed_user_ids:
            return True
        chat_type = getattr(chat, "type", None)
        return chat_type in _GROUP_CHAT_TYPES and getattr(chat, "id", None) in self._allowed_group_ids

    def _has_auth_access(self, user_id: int, chat: Any = None) -> bool:
        """Auth users and every member of an enabled group get the logged-in cookie fallback."""
        if user_id in self._auth_user_ids:
            return True
        if not self._auth_user_ids:
            return False
        chat_type = getattr(chat, "type", None)
        return chat_type in _GROUP_CHAT_TYPES and getattr(chat, "id", None) in self._allowed_group_ids

    @staticmethod
    async def _deny_access(message: Any, chat: Any, user_id: int, purpose: str) -> None:
        logger.info(
            "Ignored %s from Telegram user %s in chat %s: no access",
            purpose,
            user_id,
            chat.id,
        )
        if chat.type in _GROUP_CHAT_TYPES:
            try:
                await message.reply_text(
                    _GROUP_NOT_ENABLED_TEXT.format(chat_id=chat.id),
                    disable_web_page_preview=True,
                )
            except TelegramError:
                logger.warning("Could not deliver the group-not-enabled message")

    def _access_label(self, user_id: int, chat: Any = None) -> str:
        if self._has_auth_access(user_id, chat):
            return "public links and logged-in Instagram links"
        return "public Instagram links only"

    def _help_text(self, user_id: int, chat: Any = None) -> str:
        return (
            "Send me one or more Instagram post or Reel links and I'll send back the video(s) with the\n"
            "original caption and a source credit.\n\n"
            f"Your access: {self._access_label(user_id, chat)}\n"
            f"Maximum upload size: {self._max_upload_mb} MB per video\n"
            f"Links per message: up to 5 (up to {self._max_queued_per_user} links in progress at once)\n\n"
            "Supported: single-video posts, Reels, and multi-video carousels from instagram.com.\n"
            "Not supported: photo-only posts, photo entries in carousels, Stories, or profile links.\n\n"
            "Use /start for the full feature list and /status to see the bot's current state.\n"
            "In groups I only reply to Instagram links, mentions, or replies to me.\n\n"
            "Only download content you own or have permission to save and share."
        )

    def _start_text(self, user_id: int, chat: Any = None) -> str:
        lines = [
            "Instagram to Telegram bot",
            "",
            "Send me one or more Instagram post or Reel links and I'll send back the video(s) "
            "with the original caption and a source credit.",
            "",
            f"Your access: {self._access_label(user_id, chat)}",
            f"Maximum upload size: {self._max_upload_mb} MB per video",
            f"Links per message: up to 5; up to {self._max_queued_per_user} links in progress per user",
            "",
            "Features",
            "- Single-video posts and Reels from instagram.com, www.instagram.com, and m.instagram.com over https.",
            "- Multi-video carousels: every video is sent separately. The first carries the original caption; "
            "the rest are labeled Part 2/N, Part 3/N, each with the credit.",
            "- Up to 5 links in one message: duplicates are collapsed and links are processed in order. "
            "Share text around the links is fine.",
            "- Original caption and credit: the caption is sent with the video when it fits; long captions "
            "continue in full as plain-text messages right after it, with the credit kept intact.",
            "- Live status message: queue position, download progress (MB and %), and the upload stage. "
            "The status message is removed when the job finishes.",
            "- Queueing: downloads run one at a time; an upload overlaps the next link's download. "
            "Up to 5 links per user can be in progress or queued at once.",
            "- Fast repeat sends: successful public downloads are cached for 30 minutes (up to 200 MB), "
            "so resending the same link is nearly instant.",
            "- Large videos: videos over the upload limit are compressed with ffmpeg to fit when possible; "
            "otherwise I reply with the actual size, the limit, and the source link.",
            "- Delete button: the last message of each delivery has a Delete button that removes every "
            "message the bot sent for that post.",
            "- /status: uptime, active/queued jobs, upload limit, yt-dlp version, cookie readiness, "
            "open group chats, and cached download count.",
            "- Groups: I only reply to Instagram links, mentions, or replies to me. In a group enabled "
            "for all members, any member can use me, including the logged-in fallback; otherwise only "
            "allowlisted users can. The Delete button only works for the person who sent the link.",
        ]
        if self._has_auth_access(user_id, chat):
            lines += [
                "",
                "Logged-in fallback",
                "- For each link I try a public download first. If Instagram requires a login, "
                "I retry with the saved Instagram cookies.",
            ]
            if user_id in self._auth_user_ids:
                lines.append(
                    "- Your links can use the saved cookies, and so can every member of an open group."
                )
            else:
                lines.append(
                    "- This group is open to all members, so your links can use the bot owner's saved "
                    "cookies. Only send links you have permission to download."
                )
        lines += [
            "",
            "Not supported",
            "- Photo-only posts and photo entries inside a carousel (the video entries in the same "
            "carousel are still sent).",
            "- Stories, highlights, live content, profile links, and non-Instagram sites.",
            "",
            "Use /help for the short summary and /status for the bot's current state.",
            "",
            "Only download content you own or have permission to save and share.",
        ]
        return "\n".join(lines)

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._send_help(update, full=True)

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await self._send_help(update, full=False)

    async def _send_help(self, update: Update, *, full: bool) -> None:
        user = update.effective_user
        chat = update.effective_chat
        message = update.message
        if user is None or chat is None or message is None or chat.type not in _SUPPORTED_CHAT_TYPES:
            return
        if not self._can_use(user.id, chat):
            await self._deny_access(message, chat, user.id, "help request")
            return
        text = self._start_text(user.id, chat) if full else self._help_text(user.id, chat)
        if chat.type in _GROUP_CHAT_TYPES and chat.id not in self._allowed_group_ids:
            logger.info(
                "Help request from user %s in group chat %s (not in TELEGRAM_ALLOWED_GROUP_IDS)",
                user.id,
                chat.id,
            )
            text += (
                f"\n\nGroup chat ID: {chat.id}\n"
                "To let every member of this group use the bot, add this ID to "
                "TELEGRAM_ALLOWED_GROUP_IDS in .env and restart the bot."
            )
        await message.reply_text(text, disable_web_page_preview=True)

    async def _send_chat_text(self, update: Update, text: str) -> None:
        user = update.effective_user
        chat = update.effective_chat
        message = update.message
        if user is None or chat is None or message is None or chat.type not in _SUPPORTED_CHAT_TYPES:
            return
        if not self._can_use(user.id, chat):
            await self._deny_access(message, chat, user.id, "command")
            return
        await message.reply_text(text, disable_web_page_preview=True)

    async def status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lines = [
            "Bot status",
            f"Uptime: {_format_uptime(time.monotonic() - self._started_at)}",
            f"Jobs in progress or queued: {self._pending}",
            f"Upload limit: {self._max_upload_mb} MB per video",
            f"yt-dlp: {self._ytdlp_version or _ytdlp_version()}",
        ]
        if self._auth_user_ids:
            reason = check_instagram_cookie_file(self._cookies_file)
            cookie_state = "ready" if reason is None else f"not usable ({reason})"
            scope = f"{len(self._auth_user_ids)} user(s)"
            if self._allowed_group_ids:
                scope += f" and all members of {len(self._allowed_group_ids)} open group chat(s)"
            lines.append(f"Logged-in fallback: enabled for {scope}, cookies: {cookie_state}")
        else:
            lines.append("Logged-in fallback: disabled (TELEGRAM_AUTH_USER_IDS is empty)")
        if self._allowed_group_ids:
            lines.append(f"Group chats open to all members: {len(self._allowed_group_ids)}")
        cache_count = getattr(self._downloader, "cache_entry_count", None)
        if callable(cache_count):
            try:
                lines.append(f"Cached downloads: {cache_count()}")
            except Exception:
                pass
        await self._send_chat_text(update, "\n".join(lines))

    @staticmethod
    def _is_group_addressed(message: Any, bot: Any) -> bool:
        """In groups, only react to Instagram links, a mention of the bot, or a reply to the bot."""
        text = message.text or ""
        lowered = text.lower()
        if "instagram.com" in lowered:
            return True
        username = (getattr(bot, "username", None) or "").lstrip("@").lower()
        if username and f"@{username}" in lowered:
            return True
        replied = getattr(message, "reply_to_message", None)
        replied_from = getattr(replied, "from_user", None)
        bot_id = getattr(bot, "id", None)
        return replied_from is not None and bot_id is not None and replied_from.id == bot_id

    async def handle_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        chat = update.effective_chat
        message = update.message
        if user is None or chat is None or message is None or not message.text:
            return
        if chat.type not in _SUPPORTED_CHAT_TYPES:
            return
        if chat.type != "private" and not self._is_group_addressed(message, context.bot):
            return
        if not self._can_use(user.id, chat):
            await self._deny_access(message, chat, user.id, "message")
            return

        try:
            urls = extract_instagram_urls(message.text)
        except InvalidInstagramLinkError as exc:
            await message.reply_text(str(exc), disable_web_page_preview=True)
            return

        active = self._active_by_user.get(user.id, 0)
        if active + len(urls) > self._max_queued_per_user:
            await message.reply_text(
                f"You already have {active} link(s) in progress, and the limit is "
                f"{self._max_queued_per_user}. Wait for one to finish and send the rest.",
                disable_web_page_preview=True,
            )
            return

        self._active_by_user[user.id] = active + len(urls)
        allow_auth = self._has_auth_access(user.id, chat)
        try:
            for url in urls:
                await self._process_link(
                    bot=context.bot,
                    chat_id=chat.id,
                    user_id=user.id,
                    reply_target=message,
                    url=url,
                    allow_auth=allow_auth,
                )
        finally:
            remaining = self._active_by_user.get(user.id, len(urls)) - len(urls)
            if remaining > 0:
                self._active_by_user[user.id] = remaining
            else:
                self._active_by_user.pop(user.id, None)

    async def _process_link(
        self,
        *,
        bot: Any,
        chat_id: int,
        user_id: int,
        reply_target: Any,
        url: str,
        allow_auth: bool,
    ) -> None:
        ahead = self._pending
        queued = ahead > 0
        self._pending += 1
        status: Any = None
        post: DownloadedPost | None = None
        started = time.monotonic()
        try:
            status = await reply_target.reply_text(
                _queued_status(ahead) if queued else _DOWNLOADING_STATUS
            )
            logger.info(
                "Link from user %s: status reply sent in %.2fs%s",
                user_id,
                time.monotonic() - started,
                f" (queued, {ahead} ahead)" if queued else "",
            )
            async with self._download_lock:
                if queued:
                    await self._safe_edit(status, _DOWNLOADING_STATUS)
                download_started = time.monotonic()
                post = await self._run_download(status, url, allow_auth)
            downloaded = time.monotonic()
            logger.info("Download finished in %.2fs (%s)", downloaded - download_started, url)
            await self._safe_edit(status, _UPLOADING_STATUS)
            await self._deliver(bot, chat_id, post, user_id=user_id)
            delivered = time.monotonic()
            logger.info("Upload finished in %.2fs (%s)", delivered - downloaded, url)
        except InstagramError as exc:
            detail = exc.detail
            logger.warning(
                "Link failed for user %s in chat %s (%s): %s: %s%s",
                user_id,
                chat_id,
                url,
                type(exc).__name__,
                exc,
                f" | underlying: {detail}" if detail else "",
            )
            await self._show_error(reply_target, status, str(exc))
            return
        except Exception:
            logger.exception("Unexpected error while handling an Instagram link")
            await self._show_error(reply_target, status, _GENERIC_ERROR)
            return
        finally:
            if post is not None:
                post.cleanup()
            self._pending -= 1

        await self._safe_delete(status)
        logger.info("Link handled in %.2fs total for user %s", time.monotonic() - started, user_id)

    async def _run_download(self, status: Any, url: str, allow_auth: bool) -> DownloadedPost:
        loop = asyncio.get_running_loop()
        progress_state: dict[str, Any] = {"last_edit": 0.0, "future": None, "loop": loop}

        def on_progress(info: dict[str, Any]) -> None:
            text = _format_progress_text(info)
            if text is None:
                return
            now = time.monotonic()
            if now - progress_state["last_edit"] < _PROGRESS_EDIT_INTERVAL:
                return
            progress_state["last_edit"] = now
            progress_state["future"] = asyncio.run_coroutine_threadsafe(
                self._safe_edit(status, text), loop
            )

        try:
            return await asyncio.to_thread(
                self._downloader.download_for_user, url, allow_auth=allow_auth, progress=on_progress
            )
        finally:
            future = progress_state["future"]
            if future is not None:
                try:
                    await asyncio.wrap_future(future)
                except Exception:
                    logger.debug("Progress message update failed", exc_info=True)

    def _remember_post(
        self, post_id: str, user_id: int, refs: list[tuple[int, int]]
    ) -> None:
        self._sent_posts[post_id] = (user_id, refs)
        while len(self._sent_posts) > _MAX_REMEMBERED_POSTS:
            oldest = next(iter(self._sent_posts))
            self._sent_posts.pop(oldest, None)

    async def _deliver(
        self, bot: Any, chat_id: int, post: DownloadedPost, *, user_id: int
    ) -> None:
        total = len(post.items)
        actions: list[tuple[str, Any, str | None]] = []
        for index, item in enumerate(post.items):
            if index == 0:
                plan = build_caption_plan(post.caption, post.handle, post.source_url)
                media_caption = plan.media_caption
                followups = plan.followups
            else:
                credit = credit_block(post.handle, post.source_url)
                media_caption = f"Part {index + 1}/{total}\n\n{credit}"
                followups = ()
            actions.append(("video", item.path, media_caption))
            for chunk in followups:
                actions.append(("text", chunk, None))

        post_id = secrets.token_urlsafe(9)
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Delete", callback_data=f"del:{post_id}")]]
        )
        refs: list[tuple[int, int]] = []
        for position, (kind, payload, text) in enumerate(actions):
            is_last = position == len(actions) - 1
            reply_markup = keyboard if is_last else None
            stage = "video" if kind == "video" else "caption"
            try:
                if kind == "video":
                    with payload.open("rb") as video_file:
                        sent = await bot.send_video(
                            chat_id=chat_id,
                            video=video_file,
                            caption=text,
                            supports_streaming=True,
                            reply_markup=reply_markup,
                        )
                else:
                    sent = await bot.send_message(
                        chat_id=chat_id,
                        text=payload,
                        disable_web_page_preview=True,
                        reply_markup=reply_markup,
                    )
            except TelegramError as exc:
                raise DeliveryError(post.source_url, stage=stage) from exc
            refs.append((chat_id, sent.message_id))
        self._remember_post(post_id, user_id, refs)

    async def delete_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        try:
            await query.answer()
        except TelegramError:
            logger.debug("Could not answer the delete callback", exc_info=True)
        user = update.effective_user
        chat = update.effective_chat
        if (
            user is None
            or chat is None
            or chat.type not in _SUPPORTED_CHAT_TYPES
            or not self._can_use(user.id, chat)
        ):
            return
        data = query.data or ""
        if not data.startswith("del:"):
            return
        token = data[len("del:") :]
        entry = self._sent_posts.get(token)
        if entry is None or entry[0] != user.id:
            return
        self._sent_posts.pop(token, None)
        for chat_id, message_id in entry[1]:
            try:
                await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
            except TelegramError:
                logger.debug("Could not delete message %s", message_id, exc_info=True)

    @staticmethod
    async def _safe_edit(status: Any, text: str) -> None:
        if status is None:
            return
        try:
            await status.edit_text(text, disable_web_page_preview=True)
        except TelegramError:
            logger.debug("Could not update the progress message", exc_info=True)

    @staticmethod
    async def _safe_delete(status: Any) -> None:
        if status is None:
            return
        try:
            await status.delete()
        except TelegramError:
            logger.debug("Could not delete the progress message", exc_info=True)

    @staticmethod
    async def _show_error(message: Any, status: Any, text: str) -> None:
        if status is not None:
            try:
                await status.edit_text(text, disable_web_page_preview=True)
                return
            except TelegramError:
                logger.debug("Could not edit the progress message with the error", exc_info=True)
        try:
            await message.reply_text(text, disable_web_page_preview=True)
        except TelegramError:
            logger.warning("Could not deliver an error message to the chat")


def configure_logging(secret: str | None = None) -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
            level=logging.INFO,
        )
    # httpx logs full request URLs at INFO, and Telegram bot URLs contain the bot token.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if secret:
        for handler in root.handlers:
            already_installed = any(
                isinstance(existing, _SecretRedactionFilter) and existing.secret == secret
                for existing in handler.filters
            )
            if not already_installed:
                handler.addFilter(_SecretRedactionFilter(secret))


async def handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log unexpected handler errors safely and tell the private-chat user once."""
    error = getattr(context, "error", None)
    if error is not None:
        logger.error(
            "Unhandled error while processing an update",
            exc_info=(type(error), error, error.__traceback__),
        )
    else:
        logger.error("Unhandled error while processing an update")
    chat = getattr(update, "effective_chat", None) if update is not None else None
    bot = getattr(context, "bot", None)
    if chat is not None and bot is not None and getattr(chat, "type", None) == "private":
        try:
            await bot.send_message(chat_id=chat.id, text=_GENERIC_ERROR)
        except TelegramError:
            logger.warning("Could not deliver an error message to the chat")


def create_application(config: Config, downloader: InstagramDownloader | None = None) -> Application:
    if downloader is None:
        downloader = InstagramDownloader(
            cookies_file=config.instagram_cookies_file,
            max_upload_bytes=config.max_upload_bytes,
        )

    handlers = BotHandlers(
        downloader=downloader,
        allowed_user_ids=config.allowed_user_ids,
        auth_user_ids=config.auth_user_ids,
        max_upload_bytes=config.max_upload_bytes,
        cookies_file=config.instagram_cookies_file,
        allowed_group_ids=config.allowed_group_ids,
    )

    application = (
        Application.builder()
        .token(config.telegram_bot_token)
        .concurrent_updates(True)
        .base_url(config.telegram_api_base_url)
        .base_file_url(config.telegram_api_file_base_url)
        .connect_timeout(15)
        .read_timeout(30)
        .write_timeout(30)
        .media_write_timeout(300)
        .build()
    )

    supported_chats = filters.ChatType.PRIVATE | filters.ChatType.GROUPS
    application.add_handler(CommandHandler("start", handlers.start, filters=supported_chats))
    application.add_handler(CommandHandler("help", handlers.help, filters=supported_chats))
    application.add_handler(CommandHandler("status", handlers.status, filters=supported_chats))
    application.add_handler(
        MessageHandler(
            supported_chats & filters.TEXT & ~filters.COMMAND, handlers.handle_message
        )
    )
    application.add_handler(CallbackQueryHandler(handlers.delete_button, pattern=r"^del:"))
    application.add_error_handler(handle_error)
    return application


def run_bot(config: Config, downloader: InstagramDownloader | None = None) -> None:
    token = config.telegram_bot_token
    configure_logging(token)
    try:
        if config.auth_user_ids:
            cookie_reason = check_instagram_cookie_file(config.instagram_cookies_file)
            if cookie_reason is not None:
                logger.warning(
                    "Logged-in fallback is enabled for %d user(s), but the cookies file isn't usable: %s. "
                    "Posts that need a login will fail until INSTAGRAM_COOKIES_FILE is fixed.",
                    len(config.auth_user_ids),
                    cookie_reason,
                )
        application = create_application(config, downloader)
        logger.info(
            "Bot starting: %d allowed user(s), %d with logged-in Instagram access, %d open group chat(s) "
            "(all members use logged-in fallback), cookies %s, upload limit %d MB",
            len(config.allowed_user_ids),
            len(config.auth_user_ids),
            len(config.allowed_group_ids),
            "configured" if config.instagram_cookies_file else "not configured",
            config.max_upload_mb,
        )
        logger.info("Press Ctrl+C to stop the bot.")
        application.run_polling()
    except InvalidToken:
        raise BotStartupError(
            "Telegram rejected TELEGRAM_BOT_TOKEN. Check that .env contains the full token from @BotFather."
        ) from None
    except Exception as exc:
        safe_message = _redact_text(str(exc), token)
        safe_traceback = _redact_text(traceback.format_exc(), token)
        logger.error("Bot stopped because of an error:\n%s", safe_traceback)
        raise BotStartupError(f"{type(exc).__name__}: {safe_message}") from None

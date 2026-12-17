import asyncio
import io
import logging
import shutil
import threading
from types import SimpleNamespace

import pytest
from telegram import Chat, Message, Update
from telegram.error import InvalidToken, TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler, MessageHandler

from app import bot as bot_module
from app.bot import (
    BotHandlers,
    BotStartupError,
    _SecretRedactionFilter,
    _format_progress_text,
    _format_uptime,
    create_application,
    handle_error,
    run_bot,
)
from app.captions import (
    FULL_CAPTION_PREFIX,
    TELEGRAM_CAPTION_LIMIT,
    TELEGRAM_TEXT_LIMIT,
    telegram_length,
)
from app.config import load_config
from app.instagram import (
    AuthFailedError,
    AuthNotGrantedError,
    AuthNotReadyError,
    DownloadFailedError,
    FileTooLargeError,
    UnsupportedMediaError,
)

URL = "https://www.instagram.com/reel/Code1/"
MB = 1024 * 1024


class FakeStatus:
    def __init__(self, text, *, edit_error=None):
        self.text = text
        self.edits = []
        self.deleted = False
        self._edit_error = edit_error

    async def edit_text(self, text, **kwargs):
        if self._edit_error is not None:
            raise self._edit_error
        self.edits.append(text)
        self.text = text
        return self

    async def delete(self):
        self.deleted = True


class FakeMessage:
    def __init__(self, text, *, user_id=111, chat_id=5555, chat_type="private"):
        self.text = text
        self.replies = []
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.status_edit_error = None
        self.reply_to_message = None

    async def reply_text(self, text, **kwargs):
        reply = FakeStatus(text, edit_error=self.status_edit_error)
        reply.kwargs = kwargs
        self.replies.append(reply)
        return reply


def make_update(text, *, user_id=111, chat_id=5555, chat_type="private"):
    message = FakeMessage(text, user_id=user_id, chat_id=chat_id, chat_type=chat_type)
    update = SimpleNamespace(
        effective_user=message.from_user,
        effective_chat=message.chat,
        message=message,
    )
    return update, message


class FakeBot:
    username = "TestBot"
    id = 42

    def __init__(self, *, video_error=None, message_error=None):
        self.video_error = video_error
        self.message_error = message_error
        self.videos = []
        self.messages = []
        self.deleted = []
        self._next_id = 1

    def _new_id(self):
        message_id = self._next_id
        self._next_id += 1
        return message_id

    async def send_video(self, chat_id, video, caption=None, **kwargs):
        data = video.read()
        if self.video_error is not None:
            raise self.video_error
        message_id = self._new_id()
        self.videos.append(
            {"chat_id": chat_id, "data": data, "caption": caption, "message_id": message_id, **kwargs}
        )
        return SimpleNamespace(message_id=message_id)

    async def send_message(self, chat_id, text, **kwargs):
        if self.message_error is not None:
            raise self.message_error
        message_id = self._new_id()
        self.messages.append({"chat_id": chat_id, "text": text, "message_id": message_id, **kwargs})
        return SimpleNamespace(message_id=message_id)

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))


def make_context(bot=None):
    return SimpleNamespace(bot=bot or FakeBot())


class FakeVideo:
    def __init__(self, path, job_dir, caption, handle, source_url):
        self.path = path
        self.job_dir = job_dir
        self.caption = caption
        self.handle = handle
        self.source_url = source_url
        self.size_bytes = path.stat().st_size
        self.items = [SimpleNamespace(path=path, size_bytes=self.size_bytes)]
        self.cleanup_calls = 0

    def cleanup(self):
        self.cleanup_calls += 1
        shutil.rmtree(self.job_dir, ignore_errors=True)


def make_video(tmp_path, name="a", *, caption="Hello world 🌍", handle="creator", source_url=URL):
    job_dir = tmp_path / f"job-{name}"
    job_dir.mkdir()
    path = job_dir / "video.mp4"
    path.write_bytes(b"fake-video-data")
    return FakeVideo(path, job_dir, caption, handle, source_url)


def make_carousel(tmp_path, names=("a", "b"), *, caption="Carousel caption", handle="creator", source_url=URL):
    job_dir = tmp_path / "job-carousel"
    job_dir.mkdir()
    items = []
    for name in names:
        path = job_dir / f"video-{name}.mp4"
        path.write_bytes(f"video-{name}".encode())
        items.append(SimpleNamespace(path=path, size_bytes=path.stat().st_size))
    post = FakeVideo(items[0].path, job_dir, caption, handle, source_url)
    post.items = items
    return post


class FakeDownloader:
    def __init__(self, *results, on_progress=None):
        self._results = list(results)
        self.calls = []
        self.cache_count = 0
        self._on_progress = on_progress

    def download_for_user(self, url, *, allow_auth, progress=None):
        self.calls.append((url, allow_auth))
        if self._on_progress is not None and progress is not None:
            self._on_progress(progress)
        result = self._results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    def cache_entry_count(self):
        return self.cache_count


def make_handlers(
    downloader, *, allowed=(111,), auth=(), max_upload_mb=50, allowed_groups=(), **kwargs
):
    return BotHandlers(
        downloader=downloader,
        allowed_user_ids=frozenset(allowed),
        auth_user_ids=frozenset(auth),
        max_upload_bytes=max_upload_mb * MB,
        allowed_group_ids=frozenset(allowed_groups),
        **kwargs,
    )


async def test_unauthorized_user_is_ignored():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader, allowed={111})
    update, message = make_update(URL, user_id=999)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert message.replies == []
    assert downloader.calls == []
    assert bot.videos == []


async def test_group_chat_small_talk_is_ignored():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader)
    update, message = make_update("hello everyone", user_id=111, chat_type="group")

    await handlers.handle_message(update, make_context())

    assert message.replies == []
    assert downloader.calls == []


async def test_group_chat_links_are_processed_for_allowed_users(tmp_path):
    video = make_video(tmp_path)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader, allowed={111})
    update, message = make_update(URL, user_id=111, chat_id=-100777, chat_type="supergroup")
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert downloader.calls == [(URL, False)]
    assert len(message.replies) == 1
    assert message.replies[0].deleted is True
    assert len(bot.videos) == 1
    assert bot.videos[0]["chat_id"] == -100777
    assert video.cleanup_calls == 1


async def test_group_chat_not_enabled_replies_with_the_chat_id_instead_of_downloading():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader, allowed={111})
    update, message = make_update(URL, user_id=999, chat_id=-100777, chat_type="group")

    await handlers.handle_message(update, make_context())

    assert downloader.calls == []
    assert len(message.replies) == 1
    assert "TELEGRAM_ALLOWED_GROUP_IDS" in message.replies[0].text
    assert "-100777" in message.replies[0].text


async def test_enabled_group_allows_any_member_to_use_the_logged_in_fallback(tmp_path):
    video_a = make_video(tmp_path, "a")
    video_b = make_video(tmp_path, "b")
    downloader = FakeDownloader(video_a, video_b)
    handlers = make_handlers(
        downloader, allowed={111}, auth={111}, allowed_groups={-100777}
    )
    bot = FakeBot()

    update, message = make_update(URL, user_id=999, chat_id=-100777, chat_type="supergroup")
    await handlers.handle_message(update, make_context(bot))
    assert downloader.calls == [(URL, True)]
    assert message.replies[0].deleted is True
    assert bot.videos[0]["chat_id"] == -100777

    update, message = make_update(URL, user_id=111, chat_id=-100777, chat_type="supergroup")
    await handlers.handle_message(update, make_context(bot))
    assert downloader.calls[-1] == (URL, True)
    assert message.replies[0].deleted is True


async def test_groups_not_enabled_and_private_chats_do_not_get_cookie_fallback_for_others(tmp_path):
    video_a = make_video(tmp_path, "a")
    video_b = make_video(tmp_path, "b")
    video_c = make_video(tmp_path, "c")
    downloader = FakeDownloader(video_a, video_b)
    handlers = make_handlers(
        downloader, allowed={111, 222}, auth={111}, allowed_groups={-100777}
    )
    bot = FakeBot()

    # Allowlisted non-auth user in a group that is not open to all members: public only.
    update, _ = make_update(URL, user_id=222, chat_id=-100555, chat_type="group")
    await handlers.handle_message(update, make_context(bot))
    assert downloader.calls == [(URL, False)]

    # Auth user keeps logged-in fallback anywhere.
    update, _ = make_update(URL, user_id=111, chat_id=-100555, chat_type="group")
    await handlers.handle_message(update, make_context(bot))
    assert downloader.calls[-1] == (URL, True)

    # Enabled group without any TELEGRAM_AUTH_USER_IDS has logged-in fallback disabled.
    disabled_handlers = make_handlers(
        FakeDownloader(video_c), allowed={111}, auth=(), allowed_groups={-100777}
    )
    update, _ = make_update(URL, user_id=999, chat_id=-100777, chat_type="supergroup")
    await disabled_handlers.handle_message(update, make_context(bot))
    assert disabled_handlers._downloader.calls == [(URL, False)]


async def test_enabled_group_members_other_than_the_allowlist_are_still_private_chat_denied():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader, allowed={111}, allowed_groups={-100777})
    update, message = make_update(URL, user_id=999, chat_id=999, chat_type="private")

    await handlers.handle_message(update, make_context())

    assert message.replies == []
    assert downloader.calls == []


async def test_group_chat_mention_without_a_link_gets_a_hint_reply():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader)
    update, message = make_update("@TestBot hello", user_id=111, chat_type="group")

    await handlers.handle_message(update, make_context())

    assert downloader.calls == []
    assert len(message.replies) == 1
    assert "doesn't look like an Instagram link" in message.replies[0].text


async def test_small_talk_in_an_unenabled_group_gets_no_reply_even_from_members():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader, allowed={111})
    update, message = make_update("hello there", user_id=999, chat_type="group")

    await handlers.handle_message(update, make_context())

    assert message.replies == []
    assert downloader.calls == []


async def test_group_chat_reply_to_the_bot_counts_as_addressed():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader)
    update, message = make_update("what can you do?", user_id=111, chat_type="group")
    message.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=42))

    await handlers.handle_message(update, make_context())

    assert len(message.replies) == 1
    assert "doesn't look like an Instagram link" in message.replies[0].text


async def test_group_chat_mention_with_a_link_is_processed(tmp_path):
    video = make_video(tmp_path)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader)
    update, message = make_update(f"@TestBot {URL}", user_id=111, chat_id=-100777, chat_type="group")
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert downloader.calls == [(URL, False)]
    assert len(bot.videos) == 1
    assert bot.videos[0]["chat_id"] == -100777


async def test_public_download_sends_video_with_caption_credit_and_cleans_up(tmp_path):
    video = make_video(tmp_path)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader, allowed={111}, auth=())
    update, message = make_update("Watch this: https://www.instagram.com/reel/Code1/?igsh=abc")
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert downloader.calls == [(URL, False)]
    assert len(message.replies) == 1
    status = message.replies[0]
    assert status.edits[0] == "Uploading to Telegram…"
    assert status.deleted is True
    assert len(bot.videos) == 1

    sent = bot.videos[0]
    assert sent["chat_id"] == 5555
    assert sent["data"] == b"fake-video-data"
    assert sent["caption"] == f"Hello world 🌍\n\nCredit: @creator\nSource: {URL}"
    assert sent["supports_streaming"] is True
    assert "parse_mode" not in sent
    assert bot.messages == []

    assert video.cleanup_calls == 1
    assert not video.job_dir.exists()


async def test_auth_enabled_user_is_flagged_for_logged_in_fallback(tmp_path):
    video = make_video(tmp_path)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader, allowed={111}, auth={111})
    update, _ = make_update(URL)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert downloader.calls == [(URL, True)]
    assert len(bot.videos) == 1
    assert video.cleanup_calls == 1


@pytest.mark.parametrize(
    ("text", "expected_fragment"),
    [
        ("hello there", "doesn't look like an Instagram link"),
        ("https://example.com/reel/Code1/", "Only instagram.com"),
        (
            " ".join(f"https://www.instagram.com/reel/C{i}/" for i in range(6)),
            "at most 5 links",
        ),
        (
            "https://www.instagram.com/reel/A1/ and https://example.com/p/B2/",
            "Only instagram.com",
        ),
    ],
)
async def test_invalid_link_gets_a_reply_without_downloading(text, expected_fragment):
    downloader = FakeDownloader()
    handlers = make_handlers(downloader)
    update, message = make_update(text)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert downloader.calls == []
    assert len(message.replies) == 1
    assert expected_fragment in message.replies[0].text
    assert bot.videos == []


async def test_long_caption_sends_credit_on_video_and_full_text_as_followups(tmp_path):
    caption = "First line\n" + "word " * 600 + "END"
    video = make_video(tmp_path, caption=caption)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert len(bot.videos) == 1
    media_caption = bot.videos[0]["caption"]
    assert telegram_length(media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert media_caption.endswith(f"…\n\nCredit: @creator\nSource: {URL}")

    assert bot.messages
    assert "".join(entry["text"] for entry in bot.messages) == FULL_CAPTION_PREFIX + caption
    for entry in bot.messages:
        assert entry["chat_id"] == 5555
        assert telegram_length(entry["text"]) <= TELEGRAM_TEXT_LIMIT
        assert entry["disable_web_page_preview"] is True
        assert "parse_mode" not in entry
    assert message.replies[0].deleted is True
    assert video.cleanup_calls == 1


@pytest.mark.parametrize(
    "error",
    [
        AuthNotGrantedError(),
        AuthFailedError(),
        AuthNotReadyError("the cookies file is missing"),
        UnsupportedMediaError("This post contains multiple media items (a carousel). Only single-video posts are supported."),
        FileTooLargeError(20 * MB, 10 * MB, URL),
        DownloadFailedError("Instagram didn't return the video. The post may be private, removed, or temporarily blocked."),
    ],
    ids=["not-granted", "auth-failed", "not-ready", "unsupported", "too-large", "download-failed"],
)
async def test_download_errors_are_shown_in_the_status_message(error):
    downloader = FakeDownloader(error)
    handlers = make_handlers(downloader, max_upload_mb=10)
    update, message = make_update(URL)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert len(message.replies) == 1
    status = message.replies[0]
    assert status.edits[-1] == str(error)
    assert status.deleted is False
    assert bot.videos == []


async def test_download_failure_logs_link_and_underlying_error_without_showing_it(caplog):
    error = DownloadFailedError(
        "Instagram didn't return the video. The post may be private, removed, or temporarily blocked. Try again later."
    )
    error.detail = "ERROR: [Instagram] Code1: This content is not available"
    handlers = make_handlers(FakeDownloader(error))
    update, message = make_update(URL)

    with caplog.at_level(logging.WARNING):
        await handlers.handle_message(update, make_context())

    records = [record for record in caplog.records if "Link failed" in record.message]
    assert len(records) == 1
    assert URL in records[0].message
    assert "DownloadFailedError" in records[0].message
    assert "This content is not available" in records[0].message
    status = message.replies[0]
    assert status.edits[-1] == str(error)
    assert "This content is not available" not in status.edits[-1]


async def test_upload_failure_reports_delivery_error_and_cleans_up(tmp_path):
    video = make_video(tmp_path)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    bot = FakeBot(video_error=TelegramError("upload failed"))

    await handlers.handle_message(update, make_context(bot))

    status = message.replies[0]
    assert "Telegram didn't accept the video upload" in status.edits[-1]
    assert URL in status.edits[-1]
    assert status.deleted is False
    assert bot.videos == []
    assert video.cleanup_calls == 1
    assert not video.job_dir.exists()


async def test_followup_failure_reports_partial_delivery_and_cleans_up(tmp_path):
    caption = "Line\n" + "word " * 900
    video = make_video(tmp_path, caption=caption)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    bot = FakeBot(message_error=TelegramError("text failed"))

    await handlers.handle_message(update, make_context(bot))

    assert len(bot.videos) == 1
    status = message.replies[0]
    assert "rest of the long caption couldn't be delivered" in status.edits[-1]
    assert URL in status.edits[-1]
    assert status.deleted is False
    assert video.cleanup_calls == 1


async def test_error_falls_back_to_a_new_reply_when_status_cannot_be_edited():
    error = AuthFailedError()
    downloader = FakeDownloader(error)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    message.status_edit_error = TelegramError("message to edit not found")

    await handlers.handle_message(update, make_context())

    assert len(message.replies) == 2
    assert message.replies[0].edits == []
    assert message.replies[1].text == str(error)


class BlockingDownloader:
    def __init__(self, results):
        self._results = list(results)
        self.calls = []
        self.started = threading.Event()
        self.release = threading.Event()
        self._guard = threading.Lock()
        self.active = 0
        self.max_active = 0

    def download_for_user(self, url, *, allow_auth, progress=None):
        self.calls.append((url, allow_auth))
        with self._guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self.started.set()
        if not self.release.wait(timeout=3.0):
            raise RuntimeError("test gate timed out")
        with self._guard:
            self.active -= 1
        return self._results.pop(0)


async def test_second_download_is_queued_and_downloads_never_overlap(tmp_path):
    video_a = make_video(tmp_path, "a")
    video_b = make_video(tmp_path, "b")
    downloader = BlockingDownloader([video_a, video_b])
    handlers = make_handlers(downloader, allowed={111, 222}, auth=())
    update_a, message_a = make_update(URL, user_id=111, chat_id=5555)
    update_b, message_b = make_update(URL, user_id=222, chat_id=6666)
    bot = FakeBot()
    context = make_context(bot)

    task_a = asyncio.create_task(handlers.handle_message(update_a, context))
    assert await asyncio.to_thread(downloader.started.wait, 2.0)
    task_b = asyncio.create_task(handlers.handle_message(update_b, context))

    for _ in range(200):
        if message_b.replies:
            break
        await asyncio.sleep(0.01)

    try:
        assert message_a.replies[0].text == "Downloading the video…"
        assert message_b.replies[0].text.startswith("Queued")
        assert not task_a.done()
        assert not task_b.done()
    finally:
        downloader.release.set()

    await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=3.0)

    assert downloader.max_active == 1
    assert [entry["chat_id"] for entry in bot.videos] == [5555, 6666]
    assert message_a.replies[0].deleted is True
    assert message_b.replies[0].edits[0] == "Downloading the video…"
    assert message_b.replies[0].deleted is True
    assert video_a.cleanup_calls == 1
    assert video_b.cleanup_calls == 1


async def test_start_and_help_show_access_level_and_upload_limit():
    handlers = make_handlers(FakeDownloader(), allowed={111, 222}, auth={111}, max_upload_mb=50)
    context = make_context()

    update, message = make_update("/start", user_id=111)
    await handlers.start(update, context)
    assert len(message.replies) == 1
    assert "public links and logged-in Instagram links" in message.replies[0].text
    assert "50 MB" in message.replies[0].text

    update, message = make_update("/help", user_id=222)
    await handlers.help(update, context)
    assert "public Instagram links only" in message.replies[0].text
    assert "logged-in Instagram links" not in message.replies[0].text
    assert "50 MB" in message.replies[0].text

    update, message = make_update("/start", user_id=999)
    await handlers.start(update, context)
    assert message.replies == []

    update, message = make_update("/start", user_id=111, chat_type="group")
    await handlers.start(update, context)
    assert len(message.replies) == 1
    assert "public links and logged-in Instagram links" in message.replies[0].text
    assert "Group chat ID: 5555" in message.replies[0].text
    assert "TELEGRAM_ALLOWED_GROUP_IDS" in message.replies[0].text

    open_handlers = make_handlers(
        FakeDownloader(), allowed={111}, auth={111}, allowed_groups={-100777}
    )
    update, message = make_update(
        "/help", user_id=999, chat_id=-100777, chat_type="supergroup"
    )
    await open_handlers.help(update, context)
    assert "public links and logged-in Instagram links" in message.replies[0].text
    assert "Group chat ID" not in message.replies[0].text

    update, message = make_update(
        "/start", user_id=999, chat_id=-100999, chat_type="supergroup"
    )
    await open_handlers.start(update, context)
    assert "-100999" in message.replies[0].text
    assert "TELEGRAM_ALLOWED_GROUP_IDS" in message.replies[0].text


async def test_start_shows_the_full_feature_list_and_help_stays_short():
    handlers = make_handlers(FakeDownloader(), allowed={111, 222}, auth={111}, max_upload_mb=50)
    context = make_context()

    update, message = make_update("/start", user_id=111)
    await handlers.start(update, context)
    text = message.replies[0].text
    for fragment in (
        "Features",
        "Single-video posts and Reels",
        "Multi-video carousels",
        "Up to 5 links in one message",
        "Original caption and credit",
        "Live status message",
        "Queueing",
        "cached for 30 minutes",
        "Large videos",
        "Delete button",
        "/status",
        "Groups",
        "Logged-in fallback",
        "Not supported",
        "Photo-only posts",
        "Stories, highlights, live content",
    ):
        assert fragment in text, fragment
    assert telegram_length(text) <= TELEGRAM_TEXT_LIMIT

    update, message = make_update("/start", user_id=222)
    await handlers.start(update, context)
    text = message.replies[0].text
    assert "public Instagram links only" in text
    assert "Logged-in fallback" not in text

    open_handlers = make_handlers(
        FakeDownloader(), allowed={111}, auth={111}, allowed_groups={-100777}
    )
    update, message = make_update(
        "/start", user_id=999, chat_id=-100777, chat_type="supergroup"
    )
    await open_handlers.start(update, context)
    text = message.replies[0].text
    assert "public links and logged-in Instagram links" in text
    assert "Logged-in fallback" in text
    assert "bot owner's saved" in text
    assert telegram_length(text) <= TELEGRAM_TEXT_LIMIT

    update, message = make_update("/help", user_id=111)
    await handlers.help(update, context)
    help_text = message.replies[0].text
    assert "Features" not in help_text
    assert "/start for the full feature list" in help_text


async def test_create_application_registers_private_handlers_without_network():
    config = load_config(
        {
            "TELEGRAM_BOT_TOKEN": "123456:test-token",
            "TELEGRAM_ALLOWED_USER_IDS": "111,222",
            "TELEGRAM_AUTH_USER_IDS": "111",
            "MAX_UPLOAD_MB": "50",
        }
    )

    application = create_application(config, FakeDownloader())

    handlers = application.handlers[0]
    assert len(handlers) == 5
    assert sum(isinstance(handler, CommandHandler) for handler in handlers) == 3
    assert sum(isinstance(handler, MessageHandler) for handler in handlers) == 1
    assert sum(isinstance(handler, CallbackQueryHandler) for handler in handlers) == 1
    assert application.bot.base_url == "https://api.telegram.org/bot123456:test-token"


def test_application_message_handler_accepts_private_and_group_text_but_not_channels():
    config = load_config(
        {
            "TELEGRAM_BOT_TOKEN": "123456:test-token",
            "TELEGRAM_ALLOWED_USER_IDS": "111",
            "TELEGRAM_AUTH_USER_IDS": "",
            "MAX_UPLOAD_MB": "50",
        }
    )
    application = create_application(config, FakeDownloader())
    message_handler = next(
        handler for handler in application.handlers[0] if isinstance(handler, MessageHandler)
    )
    for chat_type, chat_id in (("private", 5555), ("group", -777), ("supergroup", -100777)):
        message = Message(
            message_id=1, date=None, chat=Chat(id=chat_id, type=chat_type), text=URL
        )
        assert message_handler.check_update(Update(update_id=1, message=message)), chat_type

    channel_post = Message(
        message_id=1, date=None, chat=Chat(id=-100888, type="channel"), text=URL
    )
    assert not message_handler.check_update(Update(update_id=1, channel_post=channel_post))


def test_secret_redaction_filter_scrubs_messages_args_and_tracebacks():
    secret = "123456:secret-token-value"
    logger = logging.getLogger("tests.redaction")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.addFilter(_SecretRedactionFilter(secret))
    logger.addHandler(handler)
    try:
        logger.info("POST https://api.telegram.org/bot%s/getMe", secret)
        logger.info("startup failed for token %s", secret)
        try:
            raise RuntimeError(f"The token `{secret}` was rejected")
        except RuntimeError:
            logger.exception("traceback follows")
    finally:
        logger.removeHandler(handler)
        handler.close()

    output = stream.getvalue()
    assert secret not in output
    assert output.count("[REDACTED]") >= 3
    assert "traceback follows" in output
    assert "RuntimeError" in output


def test_run_bot_turns_invalid_token_into_safe_startup_error(monkeypatch):
    token = "123456:very-secret-token"
    config = load_config(
        {
            "TELEGRAM_BOT_TOKEN": token,
            "TELEGRAM_ALLOWED_USER_IDS": "111",
        }
    )

    class FailingApplication:
        def run_polling(self):
            raise InvalidToken(f"The token `{token}` was rejected by the server.")

    monkeypatch.setattr(
        bot_module, "create_application", lambda cfg, downloader=None: FailingApplication()
    )

    with pytest.raises(BotStartupError) as exc_info:
        run_bot(config, downloader=FakeDownloader())

    message = str(exc_info.value)
    assert token not in message
    assert "TELEGRAM_BOT_TOKEN" in message


def test_run_bot_scrubs_token_from_unexpected_startup_failure(monkeypatch):
    token = "123456:very-secret-token"
    config = load_config(
        {
            "TELEGRAM_BOT_TOKEN": token,
            "TELEGRAM_ALLOWED_USER_IDS": "111",
        }
    )

    class FailingApplication:
        def run_polling(self):
            raise RuntimeError(f"connection failed for https://api.telegram.org/bot{token}/getMe")

    monkeypatch.setattr(
        bot_module, "create_application", lambda cfg, downloader=None: FailingApplication()
    )

    with pytest.raises(BotStartupError) as exc_info:
        run_bot(config, downloader=FakeDownloader())

    message = str(exc_info.value)
    assert token not in message
    assert "[REDACTED]" in message
    assert "RuntimeError" in message

async def test_multiple_links_in_one_message_are_processed_in_order(tmp_path):
    video_a = make_video(tmp_path, "a")
    video_b = make_video(tmp_path, "b", source_url="https://www.instagram.com/p/B2/")
    downloader = FakeDownloader(video_a, video_b)
    handlers = make_handlers(downloader)
    text = "Two: https://www.instagram.com/reel/A1/ https://www.instagram.com/p/B2/?igsh=x"
    update, message = make_update(text)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert downloader.calls == [
        ("https://www.instagram.com/reel/A1/", False),
        ("https://www.instagram.com/p/B2/", False),
    ]
    assert len(message.replies) == 2
    assert all(reply.deleted for reply in message.replies)
    assert len(bot.videos) == 2
    assert video_a.cleanup_calls == 1
    assert video_b.cleanup_calls == 1


async def test_status_edit_shows_progress_and_upload_stage(tmp_path):
    video = make_video(tmp_path)

    def report_progress(progress):
        progress({"downloaded_bytes": 5 * MB, "total_bytes": 10 * MB})

    downloader = FakeDownloader(video, on_progress=report_progress)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    edits = message.replies[0].edits
    assert any("Downloading the video… 5.0 / 10.0 MB (50%)" in edit for edit in edits)
    assert "Uploading to Telegram…" in edits
    assert message.replies[0].deleted is True


def test_format_progress_text_handles_unknown_totals():
    assert _format_progress_text({"downloaded_bytes": 2 * MB}) == "Downloading the video… 2.0 MB"
    assert _format_progress_text({"downloaded_bytes": 0}) is None
    assert _format_progress_text({"status": "finished"}) is None


def test_format_uptime_variants():
    assert _format_uptime(5) == "5s"
    assert _format_uptime(65) == "1m 05s"
    assert _format_uptime(3725) == "1h 02m"


async def test_upload_overlaps_with_next_download(tmp_path):
    video_a = make_video(tmp_path, "a")
    video_b = make_video(tmp_path, "b")
    downloader = FakeDownloader(video_a, video_b)
    handlers = make_handlers(downloader, allowed={111, 222})
    update_a, _ = make_update(URL, user_id=111, chat_id=5555)
    update_b, _ = make_update("https://www.instagram.com/p/B2/", user_id=222, chat_id=6666)
    bot = FakeBot()
    context = make_context(bot)

    released = asyncio.Event()
    entered_upload = asyncio.Event()

    original_send_video = bot.send_video

    async def slow_send_video(chat_id, video, caption=None, **kwargs):
        entered_upload.set()
        await released.wait()
        return await original_send_video(chat_id, video, caption=caption, **kwargs)

    bot.send_video = slow_send_video

    task_a = asyncio.create_task(handlers.handle_message(update_a, context))
    await asyncio.wait_for(entered_upload.wait(), timeout=2.0)
    task_b = asyncio.create_task(handlers.handle_message(update_b, context))

    for _ in range(200):
        if len(downloader.calls) == 2:
            break
        await asyncio.sleep(0.01)
    try:
        assert downloader.calls == [
            (URL, False),
            ("https://www.instagram.com/p/B2/", False),
        ]
        assert len(bot.videos) == 0
    finally:
        released.set()
    await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=2.0)
    assert len(bot.videos) == 2


async def test_download_lock_is_released_before_upload(tmp_path):
    video = make_video(tmp_path)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader)
    update, _ = make_update(URL)
    bot = FakeBot()

    entered_upload = asyncio.Event()
    release_upload = asyncio.Event()
    original_send_video = bot.send_video

    async def slow_send_video(chat_id, video, caption=None, **kwargs):
        entered_upload.set()
        await release_upload.wait()
        return await original_send_video(chat_id, video, caption=caption, **kwargs)

    bot.send_video = slow_send_video
    task = asyncio.create_task(handlers.handle_message(update, make_context(bot)))
    await asyncio.wait_for(entered_upload.wait(), timeout=2.0)

    assert not handlers._download_lock.locked()

    release_upload.set()
    await asyncio.wait_for(task, timeout=2.0)
    assert not handlers._download_lock.locked()


async def test_per_user_queue_cap_rejects_extra_links(tmp_path):
    video_a = make_video(tmp_path, "a")
    downloader = BlockingDownloader([video_a])
    handlers = make_handlers(downloader, max_queued_per_user=1)
    bot = FakeBot()

    update_a, message_a = make_update(URL)
    task_a = asyncio.create_task(handlers.handle_message(update_a, make_context(bot)))
    assert await asyncio.to_thread(downloader.started.wait, 2.0)

    update_b, message_b = make_update("https://www.instagram.com/reel/Other1/")
    try:
        await handlers.handle_message(update_b, make_context(bot))
        assert len(message_b.replies) == 1
        assert "limit is 1" in message_b.replies[0].text
        assert "https://www.instagram.com/reel/Other1/" not in [c[0] for c in downloader.calls]
    finally:
        downloader.release.set()
    await asyncio.wait_for(task_a, timeout=2.0)
    assert len(bot.videos) == 1


async def test_carousel_sends_each_video_with_credit_and_parts(tmp_path):
    post = make_carousel(tmp_path, ("a", "b"))
    downloader = FakeDownloader(post)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    assert len(bot.videos) == 2
    first, second = bot.videos
    assert first["caption"] == f"Carousel caption\n\nCredit: @creator\nSource: {URL}"
    assert second["caption"] == f"Part 2/2\n\nCredit: @creator\nSource: {URL}"
    assert first["data"] == b"video-a"
    assert second["data"] == b"video-b"
    assert first["reply_markup"] is None
    assert second["reply_markup"] is not None
    assert post.cleanup_calls == 1


async def test_delete_button_removes_all_messages_of_a_post(tmp_path):
    caption = "Line\n" + "word " * 900
    video = make_video(tmp_path, caption=caption)
    downloader = FakeDownloader(video)
    handlers = make_handlers(downloader)
    update, message = make_update(URL)
    bot = FakeBot()

    await handlers.handle_message(update, make_context(bot))

    last = bot.messages[-1]
    keyboard = last["reply_markup"]
    assert keyboard is not None
    callback_data = keyboard.inline_keyboard[0][0].callback_data
    assert callback_data.startswith("del:")

    answered = []

    class FakeQuery:
        data = callback_data

        async def answer(self):
            answered.append(True)

    class FakeCallbackUpdate:
        callback_query = FakeQuery()
        effective_user = SimpleNamespace(id=111)
        effective_chat = SimpleNamespace(id=5555, type="private")

    await handlers.delete_button(FakeCallbackUpdate(), make_context(bot))

    assert answered == [True]
    expected = [(5555, video_ref["message_id"]) for video_ref in bot.videos]
    expected += [(5555, msg["message_id"]) for msg in bot.messages]
    assert sorted(bot.deleted) == sorted(expected)

    bot.deleted.clear()
    await handlers.delete_button(FakeCallbackUpdate(), make_context(bot))
    assert bot.deleted == []


async def test_delete_button_ignores_unauthorized_users(tmp_path):
    video = make_video(tmp_path)
    handlers = make_handlers(FakeDownloader(video))
    update, message = make_update(URL)
    bot = FakeBot()
    await handlers.handle_message(update, make_context(bot))
    callback_data = bot.videos[0]["reply_markup"].inline_keyboard[0][0].callback_data

    class FakeQuery:
        data = callback_data

        async def answer(self):
            pass

    class FakeCallbackUpdate:
        callback_query = FakeQuery()
        effective_user = SimpleNamespace(id=999)
        effective_chat = SimpleNamespace(id=999, type="private")

    await handlers.delete_button(FakeCallbackUpdate(), make_context(bot))
    assert bot.deleted == []


async def test_status_command_reports_state_without_secrets():
    downloader = FakeDownloader()
    downloader.cache_count = 2
    handlers = make_handlers(
        downloader, auth=(), cookies_file=None, ytdlp_version="2026.12.12", started_at=0.0
    )
    update, message = make_update("/status")
    await handlers.status(update, make_context())
    text = message.replies[0].text
    assert "Bot status" in text
    assert "Upload limit: 50 MB" in text
    assert "yt-dlp: 2026.12.12" in text
    assert "Logged-in fallback: disabled" in text
    assert "Cached downloads: 2" in text

    handlers_auth = make_handlers(
        FakeDownloader(), auth={111}, cookies_file=None, ytdlp_version="1"
    )
    update, message = make_update("/status")
    await handlers_auth.status(update, make_context())
    assert "enabled for 1 user(s)" in message.replies[0].text
    assert "no cookies file is configured" in message.replies[0].text

    handlers_group = make_handlers(
        FakeDownloader(), auth={111}, allowed_groups={-100777}, cookies_file=None
    )
    update, message = make_update("/status", user_id=999, chat_id=-100777, chat_type="supergroup")
    await handlers_group.status(update, make_context())
    text = message.replies[0].text
    assert "enabled for 1 user(s) and all members of 1 open group chat(s)" in text

    update, message = make_update("/status", user_id=999)
    await handlers_auth.status(update, make_context())
    assert message.replies == []


async def test_handle_error_notifies_private_chat_and_logs(caplog):
    bot = FakeBot()
    context = SimpleNamespace(bot=bot, error=RuntimeError("boom"))
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=5555, type="private"))
    with caplog.at_level(logging.ERROR):
        await handle_error(update, context)
    assert any("Unhandled error" in record.message for record in caplog.records)
    assert len(bot.messages) == 1
    assert bot.messages[0]["chat_id"] == 5555

    bot2 = FakeBot()
    await handle_error(None, SimpleNamespace(bot=bot2, error=RuntimeError("boom")))
    assert bot2.messages == []


class _CallbackQuery:
    def __init__(self, data):
        self.data = data
        self.answered = 0

    async def answer(self):
        self.answered += 1


def make_callback_update(data, *, user_id, chat_id, chat_type):
    return SimpleNamespace(
        callback_query=_CallbackQuery(data),
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(id=chat_id, type=chat_type),
    )


async def test_group_delete_button_works_only_for_the_requester(tmp_path):
    video = make_video(tmp_path)
    handlers = make_handlers(FakeDownloader(video), allowed={111, 222})
    update, message = make_update(URL, user_id=111, chat_id=-100777, chat_type="supergroup")
    bot = FakeBot()
    await handlers.handle_message(update, make_context(bot))
    callback_data = bot.videos[0]["reply_markup"].inline_keyboard[0][0].callback_data

    other = make_callback_update(callback_data, user_id=222, chat_id=-100777, chat_type="supergroup")
    await handlers.delete_button(other, make_context(bot))
    assert other.callback_query.answered == 1
    assert bot.deleted == []

    outsider = make_callback_update(callback_data, user_id=999, chat_id=-100777, chat_type="supergroup")
    await handlers.delete_button(outsider, make_context(bot))
    assert bot.deleted == []

    owner = make_callback_update(callback_data, user_id=111, chat_id=-100777, chat_type="supergroup")
    await handlers.delete_button(owner, make_context(bot))
    assert bot.deleted == [(-100777, bot.videos[0]["message_id"])]

    again = make_callback_update(callback_data, user_id=111, chat_id=-100777, chat_type="supergroup")
    await handlers.delete_button(again, make_context(bot))
    assert len(bot.deleted) == 1


async def test_open_group_delete_button_works_for_non_allowlisted_requester_only(tmp_path):
    video = make_video(tmp_path)
    handlers = make_handlers(
        FakeDownloader(video), allowed={111}, allowed_groups={-100777}
    )
    update, _ = make_update(URL, user_id=999, chat_id=-100777, chat_type="supergroup")
    bot = FakeBot()
    await handlers.handle_message(update, make_context(bot))
    callback_data = bot.videos[0]["reply_markup"].inline_keyboard[0][0].callback_data

    allowlisted_other = make_callback_update(
        callback_data, user_id=111, chat_id=-100777, chat_type="supergroup"
    )
    await handlers.delete_button(allowlisted_other, make_context(bot))
    assert bot.deleted == []

    requester = make_callback_update(
        callback_data, user_id=999, chat_id=-100777, chat_type="supergroup"
    )
    await handlers.delete_button(requester, make_context(bot))
    assert bot.deleted == [(-100777, bot.videos[0]["message_id"])]


async def test_channel_messages_are_ignored():
    downloader = FakeDownloader()
    handlers = make_handlers(downloader)
    update, message = make_update(URL, user_id=111, chat_id=-100888, chat_type="channel")

    await handlers.handle_message(update, make_context())

    assert message.replies == []
    assert downloader.calls == []

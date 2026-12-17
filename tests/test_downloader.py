import json
from pathlib import Path

import pytest
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from app.instagram import (
    CACHE_DIR_NAME,
    JOB_DIR_PREFIX,
    AuthFailedError,
    AuthNotGrantedError,
    AuthNotReadyError,
    DownloadedPost,
    DownloadFailedError,
    FileTooLargeError,
    InstagramDownloader,
    UnsupportedMediaError,
    _build_ydl_params,
)

URL = "https://www.instagram.com/reel/Code1/"
MB = 1024 * 1024
COOKIE_FILE_TEXT = (
    "# Netscape HTTP Cookie File\n"
    "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\tsecret-session\n"
)
CSRF_ONLY_COOKIE_TEXT = (
    "# Netscape HTTP Cookie File\n"
    "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t1999999999\tcsrftoken\tsecret-csrf\n"
)
LOGIN_ERROR = (
    "ERROR: [Instagram] Code1: This content is only available for registered users who follow this account. "
    "Use --cookies-from-browser or --cookies for the authentication."
)
AUDIENCE_RESTRICTED_ERROR = (
    "ERROR: [Instagram] Code1: This content isn't available to everyone: "
    "It can't be seen by certain audiences."
)


class FakeYDL:
    def __init__(self, params, results, calls):
        self.params = params
        self._results = results
        self._calls = calls

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        # Real yt-dlp writes the cookiefile back on close. The original must never be that file.
        cookie_file = self.params.get("cookiefile")
        if cookie_file:
            Path(cookie_file).write_text("rewritten by fake ydl\n", encoding="utf-8")
        return False

    def extract_info(self, url, download=True):
        self._calls.append({"url": url, "download": download, "params": dict(self.params)})
        assert self._results, "unexpected extra download attempt"
        result = self._results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result(self.params, url)


def make_factory(results):
    calls = []

    def factory(params):
        return FakeYDL(params, results, calls)

    factory.calls = calls
    return factory


def make_downloader(
    tmp_path,
    results,
    *,
    cookies_file=None,
    max_upload_bytes=MB,
    ffmpeg_finder=lambda: None,
    ffmpeg_runner=None,
    **kwargs,
):
    factory = make_factory(results)
    downloader = InstagramDownloader(
        cookies_file=cookies_file,
        max_upload_bytes=max_upload_bytes,
        temp_root=tmp_path,
        ydl_factory=factory,
        ffmpeg_finder=ffmpeg_finder,
        ffmpeg_runner=ffmpeg_runner or (lambda command: 1),
        **kwargs,
    )
    return downloader, factory


def job_dir_for_call(call):
    return Path(call["params"]["outtmpl"]).parent


def assert_all_job_dirs_cleaned(calls):
    assert calls
    for call in calls:
        assert not job_dir_for_call(call).exists(), "temporary job directory was left behind"


def write_cookie_file(tmp_path, text=COOKIE_FILE_TEXT, name="instagram_cookies.txt"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def file_writer(
    *,
    size=64,
    ext="mp4",
    caption="Hello caption",
    channel="creator_handle",
    uploader="Creator Name",
    uploader_id="12345",
    duration=12.5,
    requested=True,
    filename=None,
    reported_path=None,
):
    def behavior(params, url):
        job_dir = Path(params["outtmpl"]).parent
        actual_path = job_dir / (filename or f"media.{ext}")
        actual_path.write_bytes(b"0" * size)
        info = {
            "description": caption,
            "channel": channel,
            "uploader": uploader,
            "uploader_id": uploader_id,
            "duration": duration,
            "ext": ext,
        }
        if requested:
            info["requested_downloads"] = [{"filepath": reported_path or str(actual_path)}]
        return info

    return behavior


def carousel_writer(count=2, *, failed_index=None):
    def behavior(params, url):
        job_dir = Path(params["outtmpl"]).parent
        entries = []
        for index in range(count):
            if index == failed_index:
                entries.append(None)
                continue
            path = job_dir / f"media-{index}.mp4"
            path.write_bytes(b"0" * 64)
            entries.append(
                {
                    "description": f"caption {index}",
                    "channel": "creator",
                    "requested_downloads": [{"filepath": str(path)}],
                }
            )
        return {"_type": "playlist", "description": "carousel", "channel": "creator", "entries": entries}

    return behavior


def test_public_download_returns_metadata_and_cleans_up(tmp_path):
    downloader, factory = make_downloader(tmp_path, [file_writer()])

    post = downloader.download_for_user(URL, allow_auth=False)

    assert isinstance(post, DownloadedPost)
    item = post.items[0]
    assert item.path.read_bytes() == b"0" * 64
    assert post.caption == "Hello caption"
    assert post.handle == "creator_handle"
    assert post.source_url == URL
    assert item.size_bytes == 64
    assert post.job_dir.is_dir()
    assert post.job_dir.parent == tmp_path

    assert len(factory.calls) == 1
    call = factory.calls[0]
    assert call["url"] == URL
    assert call["download"] is True
    assert "cookiefile" not in call["params"]
    assert call["params"]["format"] == "best[ext=mp4]/best"
    assert call["params"]["quiet"] is True
    assert call["params"]["no_warnings"] is True
    assert call["params"]["ignoreerrors"] is True
    assert call["params"]["outtmpl"].startswith(str(tmp_path))

    post.cleanup()
    assert not post.job_dir.exists()
    post.cleanup()


def test_progress_hook_is_forwarded_to_ytdlp(tmp_path):
    downloader, factory = make_downloader(tmp_path, [file_writer()])
    events = []

    post = downloader.download_for_user(URL, allow_auth=False, progress=events.append)
    try:
        hooks = factory.calls[0]["params"]["progress_hooks"]
        assert len(hooks) == 1
        hooks[0]({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2})
        assert events == [{"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2}]
    finally:
        post.cleanup()


def test_real_youtubedl_accepts_generated_params(tmp_path):
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    cookies = write_cookie_file(tmp_path)

    params = _build_ydl_params(job_dir, cookies)

    with YoutubeDL(params) as ydl:
        assert ydl.params["cookiefile"] == str(cookies)
        assert ydl.params["format"] == "best[ext=mp4]/best"
        assert ydl.params["socket_timeout"] == 20
        assert ydl.params["extractor_retries"] == 1
        assert ydl.params["ignoreerrors"] is True
        assert ydl.params["outtmpl"]["default"] == str(
            job_dir / "media-%(playlist_index|0)s.%(ext)s"
        )


@pytest.mark.parametrize(
    ("channel", "uploader", "uploader_id", "expected"),
    [
        ("handle_from_channel", "Display Name", "12345", "handle_from_channel"),
        (None, "handle_from_uploader", "12345", "handle_from_uploader"),
        ("Display Name", "Another Name", "12345", None),
        (None, "Display Name", "12345", None),
    ],
)
def test_handle_is_taken_only_from_username_like_metadata(tmp_path, channel, uploader, uploader_id, expected):
    behavior = file_writer(channel=channel, uploader=uploader, uploader_id=uploader_id)
    downloader, _ = make_downloader(tmp_path, [behavior])

    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert post.handle == expected
    finally:
        post.cleanup()


def test_download_without_reported_filepath_uses_only_video_in_job_dir(tmp_path):
    downloader, _ = make_downloader(tmp_path, [file_writer(requested=False, filename="clip.mp4")])

    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert post.items[0].path.name == "clip.mp4"
    finally:
        post.cleanup()


def test_reported_path_outside_job_dir_is_not_trusted(tmp_path):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside")

    def behavior(params, url):
        job_dir = Path(params["outtmpl"]).parent
        inside = job_dir / "media.mp4"
        inside.write_bytes(b"inside")
        return {
            "description": "Hello",
            "channel": "creator",
            "requested_downloads": [{"filepath": str(outside)}],
        }

    downloader, _ = make_downloader(tmp_path, [behavior])
    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert post.items[0].path.read_bytes() == b"inside"
        assert post.items[0].path.parent == post.job_dir
    finally:
        post.cleanup()


def test_image_post_is_unsupported_and_cleaned(tmp_path):
    downloader, factory = make_downloader(tmp_path, [file_writer(ext="jpg")])

    with pytest.raises(UnsupportedMediaError) as exc_info:
        downloader.download_for_user(URL, allow_auth=False)

    assert "doesn't contain a downloadable video" in str(exc_info.value)
    assert_all_job_dirs_cleaned(factory.calls)


def test_no_video_error_is_unsupported_without_auth_retry(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path,
        [DownloadError("ERROR: [Instagram] Code1: There is no video in this post")],
        cookies_file=cookies,
    )

    with pytest.raises(UnsupportedMediaError):
        downloader.download_for_user(URL, allow_auth=True)

    assert len(factory.calls) == 1
    assert "cookiefile" not in factory.calls[0]["params"]
    assert_all_job_dirs_cleaned(factory.calls)


def test_empty_ytdlp_result_is_classified_from_captured_errors(tmp_path):
    def behavior(params, url):
        params["logger"].error("ERROR: [Instagram] Code1: This content is only available for registered users")
        return None

    downloader, factory = make_downloader(tmp_path, [behavior])

    with pytest.raises(AuthNotGrantedError):
        downloader.download_for_user(URL, allow_auth=False)

    assert_all_job_dirs_cleaned(factory.calls)


def test_oversized_video_without_ffmpeg_is_rejected_and_cleaned(tmp_path):
    downloader, factory = make_downloader(
        tmp_path, [file_writer(size=MB + 1)], max_upload_bytes=MB
    )

    with pytest.raises(FileTooLargeError) as exc_info:
        downloader.download_for_user(URL, allow_auth=False)

    message = str(exc_info.value)
    assert "1.0 MB" in message
    assert "1 MB" in message
    assert URL in message
    assert exc_info.value.size_bytes == MB + 1
    assert len(factory.calls) == 1
    assert_all_job_dirs_cleaned(factory.calls)


def test_oversized_video_is_compressed_when_ffmpeg_is_available(tmp_path):
    commands = []

    def runner(command):
        commands.append(command)
        Path(command[-1]).write_bytes(b"c" * 32)
        return 0

    downloader, factory = make_downloader(
        tmp_path,
        [file_writer(size=2 * MB, duration=30)],
        max_upload_bytes=MB,
        ffmpeg_finder=lambda: "ffmpeg",
        ffmpeg_runner=runner,
    )

    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert post.items[0].path.name == "media-compressed.mp4"
        assert post.items[0].size_bytes == 32
        assert commands and commands[0][0] == "ffmpeg"
        assert "-b:v" in commands[0]
    finally:
        post.cleanup()
    assert_all_job_dirs_cleaned(factory.calls)


def test_failed_compression_falls_back_to_file_too_large(tmp_path):
    downloader, factory = make_downloader(
        tmp_path,
        [file_writer(size=2 * MB, duration=30)],
        max_upload_bytes=MB,
        ffmpeg_finder=lambda: "ffmpeg",
        ffmpeg_runner=lambda command: 1,
    )

    with pytest.raises(FileTooLargeError):
        downloader.download_for_user(URL, allow_auth=False)

    assert_all_job_dirs_cleaned(factory.calls)


def test_compression_is_skipped_without_a_known_duration(tmp_path):
    downloader, factory = make_downloader(
        tmp_path,
        [file_writer(size=2 * MB, duration=None)],
        max_upload_bytes=MB,
        ffmpeg_finder=lambda: "ffmpeg",
        ffmpeg_runner=lambda command: 0,
    )

    with pytest.raises(FileTooLargeError):
        downloader.download_for_user(URL, allow_auth=False)

    assert_all_job_dirs_cleaned(factory.calls)


def test_zero_byte_video_is_rejected(tmp_path):
    downloader, factory = make_downloader(tmp_path, [file_writer(size=0)])

    with pytest.raises(DownloadFailedError) as exc_info:
        downloader.download_for_user(URL, allow_auth=False)

    assert "empty" in str(exc_info.value)
    assert_all_job_dirs_cleaned(factory.calls)


def test_multi_video_carousel_returns_every_video(tmp_path):
    downloader, factory = make_downloader(tmp_path, [carousel_writer(count=3)])

    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert len(post.items) == 3
        assert all(item.path.is_file() for item in post.items)
        assert post.caption == "carousel"
        assert post.handle == "creator"
    finally:
        post.cleanup()
    assert not post.job_dir.exists()
    assert_all_job_dirs_cleaned(factory.calls)


def test_carousel_with_a_failed_photo_entry_keeps_the_videos(tmp_path):
    downloader, factory = make_downloader(tmp_path, [carousel_writer(count=2, failed_index=1)])

    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert len(post.items) == 1
    finally:
        post.cleanup()
    assert_all_job_dirs_cleaned(factory.calls)


def test_playlist_where_no_entry_downloaded_is_unsupported(tmp_path):
    def behavior(params, url):
        return {"_type": "playlist", "description": "photos", "entries": [None, None]}

    downloader, factory = make_downloader(tmp_path, [behavior])

    with pytest.raises(UnsupportedMediaError) as exc_info:
        downloader.download_for_user(URL, allow_auth=False)

    assert "doesn't contain a downloadable video" in str(exc_info.value)
    assert_all_job_dirs_cleaned(factory.calls)


def test_single_entry_playlist_is_unwrapped(tmp_path):
    def behavior(params, url):
        job_dir = Path(params["outtmpl"]).parent
        path = job_dir / "media.mp4"
        path.write_bytes(b"single")
        entry = {
            "description": "Single entry caption",
            "channel": "creator",
            "requested_downloads": [{"filepath": str(path)}],
        }
        return {"_type": "playlist", "entries": [entry]}

    downloader, _ = make_downloader(tmp_path, [behavior])
    post = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert post.caption == "Single entry caption"
        assert post.handle == "creator"
        assert post.items[0].path.read_bytes() == b"single"
    finally:
        post.cleanup()


def test_public_downloads_are_cached_and_reused(tmp_path):
    downloader, factory = make_downloader(tmp_path, [file_writer(caption="cached caption")])

    first = downloader.download_for_user(URL, allow_auth=False)
    first.cleanup()
    assert downloader.cache_entry_count() == 1
    cache_dir = tmp_path / CACHE_DIR_NAME
    assert (cache_dir / next(iter(cache_dir.iterdir())).name / "entry.json").is_file()

    second = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert len(factory.calls) == 1
        assert second.caption == "cached caption"
        assert second.handle == "creator_handle"
        assert second.items[0].path.read_bytes() == b"0" * 64
        assert second.job_dir != first.job_dir
    finally:
        second.cleanup()
    assert downloader.cache_entry_count() == 1


def test_cache_entries_expire_after_the_ttl(tmp_path):
    downloader, factory = make_downloader(
        tmp_path, [file_writer(), file_writer(caption="fresh")], cache_ttl_seconds=-1
    )

    first = downloader.download_for_user(URL, allow_auth=False)
    first.cleanup()
    second = downloader.download_for_user(URL, allow_auth=False)
    try:
        assert len(factory.calls) == 2
        assert second.caption == "fresh"
    finally:
        second.cleanup()


def test_oversized_downloads_are_not_cached(tmp_path):
    downloader, factory = make_downloader(
        tmp_path,
        [file_writer(size=512), file_writer(size=512)],
        max_upload_bytes=MB,
        cache_max_bytes=64,
    )

    first = downloader.download_for_user(URL, allow_auth=False)
    first.cleanup()
    assert downloader.cache_entry_count() == 0
    second = downloader.download_for_user(URL, allow_auth=False)
    second.cleanup()
    assert len(factory.calls) == 2


def test_authenticated_downloads_are_not_cached(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, _ = make_downloader(
        tmp_path,
        [DownloadError(LOGIN_ERROR), file_writer(caption="private caption")],
        cookies_file=cookies,
    )

    post = downloader.download_for_user(URL, allow_auth=True)
    try:
        assert post.caption == "private caption"
    finally:
        post.cleanup()
    assert downloader.cache_entry_count() == 0


def test_login_failure_without_grant_does_not_try_cookies(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path, [DownloadError(LOGIN_ERROR)], cookies_file=cookies
    )

    with pytest.raises(AuthNotGrantedError) as exc_info:
        downloader.download_for_user(URL, allow_auth=False)

    assert "TELEGRAM_AUTH_USER_IDS" in str(exc_info.value)
    assert len(factory.calls) == 1
    assert "cookiefile" not in factory.calls[0]["params"]
    assert_all_job_dirs_cleaned(factory.calls)


def test_login_failure_with_auth_retries_with_cookies_and_succeeds(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path,
        [DownloadError(LOGIN_ERROR), file_writer(caption="Private video caption")],
        cookies_file=cookies,
    )

    post = downloader.download_for_user(URL, allow_auth=True)
    try:
        assert post.caption == "Private video caption"
        assert len(factory.calls) == 2
        assert "cookiefile" not in factory.calls[0]["params"]
        copied_cookies = Path(factory.calls[1]["params"]["cookiefile"])
        assert copied_cookies != cookies
        assert copied_cookies.parent == job_dir_for_call(factory.calls[1])
        assert not copied_cookies.exists()
        assert cookies.read_text(encoding="utf-8") == COOKIE_FILE_TEXT
        first_dir = job_dir_for_call(factory.calls[0])
        assert not first_dir.exists()
        assert post.job_dir.exists()
    finally:
        post.cleanup()
    assert not post.job_dir.exists()


def test_login_failure_with_auth_but_missing_cookies_file_is_not_ready(tmp_path):
    downloader, factory = make_downloader(
        tmp_path,
        [DownloadError(LOGIN_ERROR)],
        cookies_file=tmp_path / "missing_cookies.txt",
    )

    with pytest.raises(AuthNotReadyError) as exc_info:
        downloader.download_for_user(URL, allow_auth=True)

    message = str(exc_info.value)
    assert "the cookies file is missing" in message
    assert "INSTAGRAM_COOKIES_FILE" in message
    assert len(factory.calls) == 1
    assert_all_job_dirs_cleaned(factory.calls)


def test_login_failure_with_auth_but_cookies_without_sessionid_is_not_ready(tmp_path):
    cookies = write_cookie_file(tmp_path, CSRF_ONLY_COOKIE_TEXT)
    downloader, factory = make_downloader(
        tmp_path, [DownloadError(LOGIN_ERROR)], cookies_file=cookies
    )

    with pytest.raises(AuthNotReadyError) as exc_info:
        downloader.download_for_user(URL, allow_auth=True)

    message = str(exc_info.value)
    assert "no Instagram sessionid" in message
    assert "secret-csrf" not in message
    assert len(factory.calls) == 1
    assert_all_job_dirs_cleaned(factory.calls)


def test_login_failure_with_auth_twice_reports_auth_failed(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path,
        [DownloadError(LOGIN_ERROR), DownloadError(LOGIN_ERROR)],
        cookies_file=cookies,
    )

    with pytest.raises(AuthFailedError) as exc_info:
        downloader.download_for_user(URL, allow_auth=True)

    message = str(exc_info.value)
    assert "expired" in message
    assert len(factory.calls) == 2
    copied_cookies = Path(factory.calls[1]["params"]["cookiefile"])
    assert copied_cookies != cookies
    assert copied_cookies.parent == job_dir_for_call(factory.calls[1])
    assert cookies.read_text(encoding="utf-8") == COOKIE_FILE_TEXT
    assert_all_job_dirs_cleaned(factory.calls)


@pytest.mark.parametrize(
    "error",
    [
        AUDIENCE_RESTRICTED_ERROR,
        AUDIENCE_RESTRICTED_ERROR.replace("'", "\u2019"),
    ],
    ids=["straight-apostrophe", "typographic-apostrophe"],
)
def test_audience_restricted_error_retries_with_cookies_and_succeeds(tmp_path, error):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path,
        [DownloadError(error), file_writer(caption="Restricted caption")],
        cookies_file=cookies,
    )

    post = downloader.download_for_user(URL, allow_auth=True)
    try:
        assert post.caption == "Restricted caption"
    finally:
        post.cleanup()
    assert len(factory.calls) == 2
    assert "cookiefile" not in factory.calls[0]["params"]
    assert "cookiefile" in factory.calls[1]["params"]
    assert downloader.cache_entry_count() == 0


def test_audience_restricted_error_without_grant_asks_for_auth(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path, [DownloadError(AUDIENCE_RESTRICTED_ERROR)], cookies_file=cookies
    )

    with pytest.raises(AuthNotGrantedError):
        downloader.download_for_user(URL, allow_auth=False)

    assert len(factory.calls) == 1
    assert "cookiefile" not in factory.calls[0]["params"]
    assert_all_job_dirs_cleaned(factory.calls)


def test_auth_cookies_are_not_used_for_other_download_errors(tmp_path):
    cookies = write_cookie_file(tmp_path)
    downloader, factory = make_downloader(
        tmp_path,
        [DownloadError("ERROR: [Instagram] Code1: This content is not available")],
        cookies_file=cookies,
    )

    with pytest.raises(DownloadFailedError) as exc_info:
        downloader.download_for_user(URL, allow_auth=True)

    assert "private, removed" in str(exc_info.value)
    assert exc_info.value.detail is not None
    assert "This content is not available" in exc_info.value.detail
    assert "This content is not available" not in str(exc_info.value)
    assert len(factory.calls) == 1
    assert "cookiefile" not in factory.calls[0]["params"]
    assert_all_job_dirs_cleaned(factory.calls)


def test_unexpected_exception_is_wrapped_and_cleaned(tmp_path):
    downloader, factory = make_downloader(tmp_path, [RuntimeError("simulated crash")])

    with pytest.raises(DownloadFailedError) as exc_info:
        downloader.download_for_user(URL, allow_auth=True)

    assert "simulated crash" not in str(exc_info.value)
    assert exc_info.value.detail is not None
    assert "RuntimeError: simulated crash" in exc_info.value.detail
    assert len(factory.calls) == 1
    assert_all_job_dirs_cleaned(factory.calls)


def test_ffmpeg_executable_falls_back_to_winget_package_folder(tmp_path, monkeypatch):
    import app.instagram as instagram_module

    monkeypatch.setattr(instagram_module.shutil, "which", lambda name: None)
    local = tmp_path / "LocalAppData"
    ffmpeg = local / "Microsoft" / "WinGet" / "Packages" / "Gyan.FFmpeg_x" / "ffmpeg-9.1-full_build" / "bin" / "ffmpeg.exe"
    ffmpeg.parent.mkdir(parents=True)
    ffmpeg.write_bytes(b"fake")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert instagram_module._ffmpeg_executable() == str(ffmpeg)

    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert instagram_module._ffmpeg_executable() is None


def test_stale_job_directories_are_removed_but_cache_is_kept(tmp_path):
    stale = tmp_path / f"{JOB_DIR_PREFIX}stale"
    stale.mkdir()
    (stale / "leftover.mp4").write_bytes(b"x")
    cache_dir = tmp_path / CACHE_DIR_NAME
    cache_dir.mkdir()
    (cache_dir / "keep.txt").write_text("cache", encoding="utf-8")

    make_downloader(tmp_path, [])

    assert not stale.exists()
    assert (cache_dir / "keep.txt").is_file()


def test_cache_entry_json_is_private_metadata_only(tmp_path):
    downloader, _ = make_downloader(tmp_path, [file_writer(caption="caption text")])
    post = downloader.download_for_user(URL, allow_auth=False)
    post.cleanup()

    entry_dir = next((tmp_path / CACHE_DIR_NAME).iterdir())
    meta = json.loads((entry_dir / "entry.json").read_text(encoding="utf-8"))
    assert meta["caption"] == "caption text"
    assert meta["handle"] == "creator_handle"
    assert meta["items"][0]["filename"].startswith("item-0")

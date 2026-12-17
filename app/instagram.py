"""Instagram link validation, cookie checks, and yt-dlp video downloads."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from .captions import clean_handle

logger = logging.getLogger(__name__)

_ACCEPTED_HOSTS = {"instagram.com", "www.instagram.com", "m.instagram.com"}
_POST_PATH_RE = re.compile(
    r"^/(?:(?!share/)[A-Za-z0-9._]+/)?(?P<kind>p|tv|reels?)/(?P<code>[A-Za-z0-9_-]+)/?$",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_TRAILING_PUNCTUATION = ".,;:!?)]}'\""

_VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
_MAX_COOKIE_FILE_BYTES = 5 * 1024 * 1024

MAX_LINKS_PER_MESSAGE = 5

JOB_DIR_PREFIX = "insta-telegram-"
CACHE_DIR_NAME = "insta-telegram-cache"
CACHE_TTL_SECONDS = 30 * 60
CACHE_MAX_BYTES = 200 * 1024 * 1024

_FFMPEG_AUDIO_BITRATE_KBPS = 64
_FFMPEG_TIMEOUT_SECONDS = 600
_FFMPEG_MIN_VIDEO_BITRATE_KBPS = 100

# Strings yt-dlp uses when Instagram wants a logged-in session, hits an anonymous rate limit,
# or presents a login/checkpoint page. These are matched against lower-cased error text.
_LOGIN_MARKERS = (
    "login required",
    "login_required",
    "use --cookies",
    "cookies-from-browser",
    "rate-limit reached",
    "rate limit reached",
    "too many requests",
    "redirected to the login page",
    "you need to log in",
    "registered users who follow",
    "only available for registered users",
    "checkpoint",
    "challenge_required",
    # Logged-out requests for audience-restricted posts; the logged-in session can still play them.
    "isn't available to everyone",
    "can't be seen by certain audiences",
)

_UNSUPPORTED_MARKERS = (
    "there is no video in this post",
    "no video in this post",
    "no video formats found",
    "requested format is not available",
)

_NO_LINK_MESSAGE = (
    "That doesn't look like an Instagram link. Send one Instagram post or Reel URL, "
    "for example https://www.instagram.com/reel/..."
)
def _too_many_links_message(max_links: int) -> str:
    return f"Send at most {max_links} link{'s' if max_links != 1 else ''} at a time."
_INSECURE_LINK_MESSAGE = "Use an https:// Instagram link."
_WRONG_HOST_MESSAGE = "Only instagram.com post and Reel links are supported."
_BAD_PATH_MESSAGE = (
    "That Instagram link isn't a post or Reel. Send a link like "
    "https://www.instagram.com/reel/... or https://www.instagram.com/p/...."
)
_DOWNLOAD_FAILED_MESSAGE = (
    "Instagram didn't return the video. The post may be private, removed, or temporarily blocked. "
    "Try again later."
)


class InstagramError(Exception):
    """Base class for errors whose message is safe to show to an allowed Telegram user."""

    # Raw underlying error text for local logs only; never shown in chat.
    detail: str | None = None


class InvalidInstagramLinkError(InstagramError):
    """The message did not contain supported Instagram post or Reel links."""


class LoginRequiredError(InstagramError):
    """Internal signal: Instagram refused the anonymous request and login may help."""


class AuthNotGrantedError(InstagramError):
    def __init__(self) -> None:
        super().__init__(
            "This post needs an Instagram login, and your Telegram account only has public-download access. "
            "Ask the bot owner to add your Telegram ID to TELEGRAM_AUTH_USER_IDS."
        )


class AuthNotReadyError(InstagramError):
    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Logged-in Instagram access isn't ready: {reason}. "
            "Ask the bot owner to update INSTAGRAM_COOKIES_FILE."
        )


class AuthFailedError(InstagramError):
    def __init__(self) -> None:
        super().__init__(
            "Instagram still requires a login after using the saved cookies. The cookies may have expired, "
            "or that Instagram account may not have access to this post. Refresh the cookies file and try again."
        )


class UnsupportedMediaError(InstagramError):
    """The post is not a downloadable video post."""


class FileTooLargeError(InstagramError):
    def __init__(self, size_bytes: int, limit_bytes: int, source_url: str) -> None:
        size_mb = f"{size_bytes / (1024 * 1024):.1f} MB"
        limit_mb = f"{limit_bytes / (1024 * 1024):g} MB"
        super().__init__(
            f"The video is {size_mb}, which is over the {limit_mb} upload limit for this setup, so it wasn't sent.\n"
            f"Source: {source_url}"
        )
        self.size_bytes = size_bytes
        self.limit_bytes = limit_bytes


class DownloadFailedError(InstagramError):
    """The download failed for a reason other than login being required."""


@dataclass(frozen=True)
class DownloadedItem:
    path: Path
    size_bytes: int


@dataclass
class DownloadedPost:
    items: tuple[DownloadedItem, ...]
    job_dir: Path
    caption: str
    handle: str | None
    source_url: str

    def cleanup(self) -> None:
        shutil.rmtree(self.job_dir, ignore_errors=True)


def validate_instagram_url(url: str) -> str:
    """Validate a post/Reel link and return its canonical form."""
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError:
        raise InvalidInstagramLinkError(_BAD_PATH_MESSAGE) from None

    if parsed.scheme.lower() != "https":
        raise InvalidInstagramLinkError(_INSECURE_LINK_MESSAGE)

    hostname = (parsed.hostname or "").lower()
    if hostname not in _ACCEPTED_HOSTS:
        raise InvalidInstagramLinkError(_WRONG_HOST_MESSAGE)

    if parsed.username is not None or parsed.password is not None or port is not None:
        raise InvalidInstagramLinkError(_WRONG_HOST_MESSAGE)

    match = _POST_PATH_RE.fullmatch(parsed.path)
    if match is None:
        raise InvalidInstagramLinkError(_BAD_PATH_MESSAGE)

    kind = match.group("kind").lower()
    if kind == "reels":
        kind = "reel"
    code = match.group("code")
    return f"https://www.instagram.com/{kind}/{code}/"


def extract_instagram_urls(text: str, *, max_links: int = MAX_LINKS_PER_MESSAGE) -> list[str]:
    """Find and validate one or more Instagram post/Reel links in a message."""
    tokens = [match.rstrip(_TRAILING_PUNCTUATION) for match in _URL_RE.findall(text)]
    tokens = [token for token in tokens if token]
    if not tokens:
        raise InvalidInstagramLinkError(_NO_LINK_MESSAGE)
    urls: list[str] = []
    for token in tokens:
        url = validate_instagram_url(token)
        if url not in urls:
            urls.append(url)
    if len(urls) > max_links:
        raise InvalidInstagramLinkError(_too_many_links_message(max_links))
    return urls


def extract_instagram_url(text: str) -> str:
    """Find exactly one URL in a message and validate it as an Instagram post/Reel link."""
    return extract_instagram_urls(text, max_links=1)[0]


def check_instagram_cookie_file(path: Path | None) -> str | None:
    """Return None if the file looks like an Instagram cookies export with a session, else a safe reason."""
    if path is None:
        return "no cookies file is configured"
    try:
        if not path.is_file():
            return "the cookies file is missing"
        if path.stat().st_size == 0:
            return "the cookies file is empty"
        if path.stat().st_size > _MAX_COOKIE_FILE_BYTES:
            return "the cookies file is too large to be a cookies.txt export"
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "the cookies file can't be read"

    saw_cookie_line = False
    has_instagram_session = False
    for raw_line in content.splitlines():
        line = raw_line.strip("\r\n")
        if not line.strip():
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue

        fields = line.split("\t")
        if len(fields) != 7:
            continue
        domain = fields[0].strip().lstrip(".").lower()
        name = fields[5].strip()
        value = fields[6].strip()
        if not domain or not name:
            continue
        saw_cookie_line = True
        if (
            name == "sessionid"
            and value
            and (domain == "instagram.com" or domain.endswith(".instagram.com"))
        ):
            has_instagram_session = True
            break

    if not has_instagram_session:
        if not saw_cookie_line:
            return "the cookies file isn't in Netscape cookies.txt format"
        return "the cookies file has no Instagram sessionid (export instagram.com cookies while logged in)"
    return None


class _YdlErrorCollector:
    """yt-dlp logger that remembers error messages so failed extractions can be classified."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        self.messages.append(str(message))


def _build_ydl_params(
    job_dir: Path,
    cookies_file: Path | None,
    *,
    progress_hook: Callable[[dict[str, Any]], None] | None = None,
    ydl_logger: Any = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "ignoreerrors": True,
        # Playlist entries (carousels) must get distinct filenames; single videos fall back to 0.
        "outtmpl": str(job_dir / "media-%(playlist_index|0)s.%(ext)s"),
        "format": "best[ext=mp4]/best",
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 1,
    }
    if cookies_file is not None:
        params["cookiefile"] = str(cookies_file)
    if progress_hook is not None:
        params["progress_hooks"] = [progress_hook]
    if ydl_logger is not None:
        params["logger"] = ydl_logger
    return params


def _ffmpeg_executable() -> str | None:
    """Find ffmpeg on PATH, or in the default Windows WinGet package folder."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        return None
    packages = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
    if not packages.is_dir():
        return None
    for candidate in sorted(packages.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")):
        if candidate.is_file():
            return str(candidate)
    return None


def _run_ffmpeg_subprocess(command: list[str]) -> int:
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return 1
    return result.returncode


class InstagramDownloader:
    """Download single-video, photo-free multi-video posts with optional logged-in fallback."""

    def __init__(
        self,
        *,
        cookies_file: Path | None,
        max_upload_bytes: int,
        temp_root: Path | None = None,
        ydl_factory: Callable[[dict[str, Any]], Any] = YoutubeDL,
        cache_ttl_seconds: int = CACHE_TTL_SECONDS,
        cache_max_bytes: int = CACHE_MAX_BYTES,
        ffmpeg_finder: Callable[[], str | None] = _ffmpeg_executable,
        ffmpeg_runner: Callable[[list[str]], int] = _run_ffmpeg_subprocess,
    ) -> None:
        self._cookies_file = cookies_file
        self._max_upload_bytes = max_upload_bytes
        self._temp_root = Path(temp_root) if temp_root is not None else Path(tempfile.gettempdir())
        if self._temp_root is not None and temp_root is not None:
            self._temp_root.mkdir(parents=True, exist_ok=True)
        self._cache_dir = self._temp_root / CACHE_DIR_NAME
        self._cache_ttl_seconds = cache_ttl_seconds
        self._cache_max_bytes = cache_max_bytes
        self._ffmpeg_finder = ffmpeg_finder
        self._ffmpeg_runner = ffmpeg_runner
        self._ydl_factory = ydl_factory
        self._cleanup_stale_job_dirs()

    # --- temporary job folders -------------------------------------------------------------

    def _cleanup_stale_job_dirs(self) -> None:
        """Remove job folders left behind by a previous crashed or killed run."""
        try:
            entries = list(self._temp_root.iterdir())
        except OSError:
            return
        for entry in entries:
            if not entry.name.startswith(JOB_DIR_PREFIX) or entry.name == CACHE_DIR_NAME:
                continue
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)

    # --- public API ------------------------------------------------------------------------

    def download_for_user(
        self,
        url: str,
        *,
        allow_auth: bool,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> DownloadedPost:
        """Try a public download first; retry with cookies only when allowed and login is required."""
        cached = self._cache_lookup(url)
        if cached is not None:
            return cached
        try:
            return self._download_once(url, cookies_file=None, progress=progress, use_cache=True)
        except LoginRequiredError:
            if not allow_auth:
                raise AuthNotGrantedError() from None

            reason = check_instagram_cookie_file(self._cookies_file)
            if reason is not None:
                raise AuthNotReadyError(reason) from None

            try:
                return self._download_once(url, cookies_file=self._cookies_file, progress=progress, use_cache=False)
            except LoginRequiredError:
                raise AuthFailedError() from None

    def cache_entry_count(self) -> int:
        try:
            return sum(1 for child in self._cache_dir.iterdir() if child.is_dir())
        except OSError:
            return 0

    # --- download --------------------------------------------------------------------------

    def _download_once(
        self,
        url: str,
        *,
        cookies_file: Path | None,
        progress: Callable[[dict[str, Any]], None] | None,
        use_cache: bool,
    ) -> DownloadedPost:
        job_dir = Path(tempfile.mkdtemp(prefix=JOB_DIR_PREFIX, dir=self._temp_root))
        try:
            info = self._extract_info(url, job_dir, cookies_file, progress)
            post = self._build_post(info, job_dir, url)
            if use_cache:
                self._cache_store(url, post)
            return post
        except InstagramError:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise
        except Exception as exc:
            shutil.rmtree(job_dir, ignore_errors=True)
            logger.exception("Unexpected failure while downloading an Instagram video")
            error = DownloadFailedError(_DOWNLOAD_FAILED_MESSAGE)
            error.detail = f"{type(exc).__name__}: {exc}"[:500]
            raise error from exc

    def _extract_info(
        self,
        url: str,
        job_dir: Path,
        cookies_file: Path | None,
        progress: Callable[[dict[str, Any]], None] | None,
    ) -> dict[str, Any]:
        temporary_cookies: Path | None = None
        if cookies_file is not None:
            # yt-dlp rewrites the cookiefile when it closes; work on a disposable copy so the
            # user's session export is never modified or left partly written.
            temporary_cookies = job_dir / "cookies.txt"
            try:
                shutil.copyfile(cookies_file, temporary_cookies)
            except OSError:
                raise AuthNotReadyError("the cookies file can't be read") from None

        logger_collector = _YdlErrorCollector()
        try:
            params = _build_ydl_params(
                job_dir,
                temporary_cookies,
                progress_hook=progress,
                ydl_logger=logger_collector,
            )
            try:
                with self._ydl_factory(params) as ydl:
                    info = ydl.extract_info(url, download=True)
            except DownloadError as exc:
                raise _translate_download_error(str(exc)) from exc
        finally:
            if temporary_cookies is not None:
                temporary_cookies.unlink(missing_ok=True)

        if info is None:
            errors = "\n".join(logger_collector.messages) or "ERROR: yt-dlp returned no information"
            raise _translate_download_error(errors)
        if not isinstance(info, dict):
            raise DownloadFailedError(_DOWNLOAD_FAILED_MESSAGE)
        return info

    def _build_post(self, info: dict[str, Any], job_dir: Path, url: str) -> DownloadedPost:
        entries = info.get("entries")
        if info.get("_type") != "playlist" and entries is None:
            source_entries = [info]
            meta = info
        else:
            raw_entries = list(entries or [])
            if not raw_entries:
                raise DownloadFailedError("Instagram returned an empty post. Try again later.")
            items = [entry for entry in raw_entries if isinstance(entry, dict)]
            if not items:
                raise UnsupportedMediaError("This post doesn't contain a downloadable video.")
            source_entries = items
            meta = info

        downloaded: list[DownloadedItem] = []
        duration = meta.get("duration")
        for entry in source_entries:
            video_path = self._locate_video(entry, job_dir)
            entry_duration = entry.get("duration") or duration
            video_path, size_bytes = self._fit_upload_limit(video_path, entry_duration, url)
            downloaded.append(DownloadedItem(path=video_path, size_bytes=size_bytes))
        if not downloaded:
            raise UnsupportedMediaError("This post doesn't contain a downloadable video.")

        handle = clean_handle(
            _string_or_none(meta.get("channel")),
            _string_or_none(meta.get("uploader")),
            _string_or_none(meta.get("uploader_id")),
        )
        if handle is None:
            handle = clean_handle(
                _string_or_none(source_entries[0].get("channel")),
                _string_or_none(source_entries[0].get("uploader")),
                _string_or_none(source_entries[0].get("uploader_id")),
            )
        caption = meta.get("description")
        if not isinstance(caption, str) or not caption:
            caption = source_entries[0].get("description")
        if not isinstance(caption, str):
            caption = ""

        return DownloadedPost(
            items=tuple(downloaded),
            job_dir=job_dir,
            caption=caption,
            handle=handle,
            source_url=url,
        )

    def _fit_upload_limit(
        self, video_path: Path, duration: Any, source_url: str
    ) -> tuple[Path, int]:
        size_bytes = video_path.stat().st_size
        if size_bytes <= 0:
            raise DownloadFailedError("The downloaded video was empty. Try again later.")
        if size_bytes <= self._max_upload_bytes:
            return video_path, size_bytes

        compressed = self._compress_to_fit(video_path, duration)
        if compressed is None:
            raise FileTooLargeError(size_bytes, self._max_upload_bytes, source_url)
        compressed_size = compressed.stat().st_size
        if compressed_size <= 0:
            compressed.unlink(missing_ok=True)
            raise FileTooLargeError(size_bytes, self._max_upload_bytes, source_url)
        return compressed, compressed_size

    def _compress_to_fit(self, video_path: Path, duration: Any) -> Path | None:
        if not isinstance(duration, (int, float)) or duration <= 0:
            return None
        ffmpeg = self._ffmpeg_finder()
        if not ffmpeg:
            return None
        budget_kbps = self._max_upload_bytes * 8 * 0.92 / duration / 1000
        video_kbps = int(budget_kbps - _FFMPEG_AUDIO_BITRATE_KBPS)
        if video_kbps < _FFMPEG_MIN_VIDEO_BITRATE_KBPS:
            return None
        output = video_path.with_name(video_path.stem + "-compressed.mp4")
        command = [
            ffmpeg,
            "-y",
            "-i",
            str(video_path),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-b:v",
            f"{video_kbps}k",
            "-maxrate",
            f"{video_kbps}k",
            "-bufsize",
            f"{video_kbps * 2}k",
            "-c:a",
            "aac",
            "-b:a",
            f"{_FFMPEG_AUDIO_BITRATE_KBPS}k",
            "-movflags",
            "+faststart",
            str(output),
        ]
        try:
            returncode = self._ffmpeg_runner(command)
        except Exception:
            logger.debug("Video compression failed", exc_info=True)
            output.unlink(missing_ok=True)
            return None
        if returncode != 0 or not output.is_file() or output.stat().st_size > self._max_upload_bytes:
            output.unlink(missing_ok=True)
            return None
        return output

    @staticmethod
    def _locate_video(info: dict[str, Any], job_dir: Path) -> Path:
        requested = info.get("requested_downloads") or []
        reported_path: str | None = None
        if requested and isinstance(requested[0], dict):
            reported_path = _string_or_none(requested[0].get("filepath"))
        if reported_path is None:
            reported_path = _string_or_none(info.get("filepath")) or _string_or_none(info.get("_filename"))

        job_root = job_dir.resolve()
        candidate: Path | None = None
        if reported_path:
            path = Path(reported_path)
            if not path.is_absolute():
                path = job_dir / path
            try:
                resolved = path.resolve()
                resolved.relative_to(job_root)
            except (OSError, ValueError):
                resolved = None
            if resolved is not None and resolved.is_file():
                candidate = resolved

        if candidate is None:
            files = [path for path in job_dir.iterdir() if path.is_file()]
            videos = [path for path in files if path.suffix.lower() in _VIDEO_EXTENSIONS]
            if len(videos) == 1:
                candidate = videos[0]
            elif len(files) > 0 and not videos:
                raise UnsupportedMediaError("This post doesn't contain a downloadable video.")
            elif len(videos) > 1:
                raise DownloadFailedError("The download produced more than one video file. Try again later.")
            else:
                raise DownloadFailedError("The download finished without a video file. Try again later.")

        if candidate.suffix.lower() not in _VIDEO_EXTENSIONS:
            raise UnsupportedMediaError("This post doesn't contain a downloadable video.")
        return candidate

    # --- cache -----------------------------------------------------------------------------

    def _cache_entry_dir(self, url: str) -> Path:
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
        return self._cache_dir / key

    def _cache_lookup(self, url: str) -> DownloadedPost | None:
        entry_dir = self._cache_entry_dir(url)
        meta_path = entry_dir / "entry.json"
        try:
            if not meta_path.is_file():
                return None
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            created_at = float(meta["created_at"])
            if time.time() - created_at > self._cache_ttl_seconds:
                shutil.rmtree(entry_dir, ignore_errors=True)
                return None
            entries = meta["items"]
            for entry in entries:
                cached_file = entry_dir / entry["filename"]
                if not cached_file.is_file() or cached_file.stat().st_size > self._max_upload_bytes:
                    shutil.rmtree(entry_dir, ignore_errors=True)
                    return None
        except (OSError, ValueError, KeyError, TypeError):
            shutil.rmtree(entry_dir, ignore_errors=True)
            return None

        job_dir = Path(tempfile.mkdtemp(prefix=JOB_DIR_PREFIX, dir=self._temp_root))
        try:
            items: list[DownloadedItem] = []
            for entry in entries:
                destination = job_dir / entry["filename"]
                shutil.copyfile(entry_dir / entry["filename"], destination)
                items.append(DownloadedItem(path=destination, size_bytes=int(entry["size_bytes"])))
            os.utime(entry_dir, None)
        except OSError:
            shutil.rmtree(job_dir, ignore_errors=True)
            return None
        return DownloadedPost(
            items=tuple(items),
            job_dir=job_dir,
            caption=str(meta.get("caption", "")),
            handle=meta.get("handle") or None,
            source_url=url,
        )

    def _cache_store(self, url: str, post: DownloadedPost) -> None:
        if not post.items:
            return
        total = sum(item.size_bytes for item in post.items)
        if total <= 0 or total > self._cache_max_bytes:
            return
        entry_dir = self._cache_entry_dir(url)
        staging = entry_dir.with_name(entry_dir.name + ".tmp")
        shutil.rmtree(staging, ignore_errors=True)
        try:
            staging.mkdir(parents=True, exist_ok=True)
            entries = []
            for index, item in enumerate(post.items):
                filename = f"item-{index}{item.path.suffix}"
                shutil.copyfile(item.path, staging / filename)
                entries.append({"filename": filename, "size_bytes": item.size_bytes})
            meta = {
                "created_at": time.time(),
                "caption": post.caption,
                "handle": post.handle,
                "items": entries,
            }
            (staging / "entry.json").write_text(json.dumps(meta), encoding="utf-8")
            shutil.rmtree(entry_dir, ignore_errors=True)
            os.replace(staging, entry_dir)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
            return
        self._evict_cache(keep=entry_dir)

    def _evict_cache(self, *, keep: Path) -> None:
        entries: list[tuple[float, Path, int]] = []
        try:
            children = list(self._cache_dir.iterdir())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.name.endswith(".tmp"):
                if child.name.endswith(".tmp"):
                    shutil.rmtree(child, ignore_errors=True)
                continue
            try:
                size = sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
                mtime = child.stat().st_mtime
            except OSError:
                continue
            entries.append((mtime, child, size))
        total = sum(size for _, _, size in entries)
        for mtime, child, size in sorted(entries):
            if total <= self._cache_max_bytes:
                break
            if child == keep:
                continue
            shutil.rmtree(child, ignore_errors=True)
            total -= size


def _string_or_none(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _translate_download_error(message: str) -> InstagramError:
    text = message.lower().replace("\u2019", "'")
    if any(marker in text for marker in _LOGIN_MARKERS):
        error: InstagramError = LoginRequiredError(message)
    elif any(marker in text for marker in _UNSUPPORTED_MARKERS):
        error = UnsupportedMediaError("This post doesn't contain a downloadable video.")
    else:
        error = DownloadFailedError(_DOWNLOAD_FAILED_MESSAGE)
    error.detail = message.strip()[:500] or None
    return error

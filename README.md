# Instagram to Telegram bot

Send an Instagram video link to your Telegram bot and get the video back with its original caption and a source credit.

- **Manual:** you paste one or more Instagram post or Reel links in a private chat or a group where the bot is a member.
- **Free and local:** runs on this PC using Telegram long polling. No public server, domain, or paid hosting is needed.
- **Access-controlled:** only Telegram user IDs you list can use the bot.
- **Two access levels:** public links only, or public links plus a logged-in Instagram fallback using your own cookie export.
- **Fast repeat sends:** downloads are cached for 30 minutes (bounded to 200 MB), and uploads run while the next link is already downloading.
- **Batch friendly:** send up to 5 links in one message, and multi-video carousels are delivered video by video.
- **Live status:** the status message shows queue position, download progress once bytes flow, and the upload stage; a Delete button ships with each delivered post.
- **One download at a time:** extra links wait in a queue (at most 5 links in progress per user) and show a "Queued" status.
- **Self-diagnosis:** `/status` reports uptime, queue depth, upload limit, yt-dlp version, cookie readiness and cache count. `/start` shows the full feature list; `/help` gives the short version.

## What it sends

The video is sent with its original caption and a credit block:

```text
<original Instagram caption>

Credit: @username
Source: https://www.instagram.com/reel/...
```

If the caption does not fit in a Telegram media caption, the media caption keeps a shortened preview plus the credit, and the full original caption is sent immediately afterward as plain-text message(s). The credit is never cut off. Captions are sent without Markdown/HTML parsing so characters like `*`, `_`, or `<` are reproduced as written. Telegram's length limits are checked in UTF-16 code units, so emoji-heavy captions (where most emoji count as two) are shortened and split in time.

For a multi-video carousel, the first video carries the original caption with the credit; each following video is sent separately as `Part 2/N`, `Part 3/N` with the credit. The last message of every delivery has an inline **Delete** button that removes all messages the bot sent for that post (in groups, only the user who sent the link can use it).

The status message moves through `Queued — N links ahead of this one…` → `Downloading the video…` (with `x / y MB (z%)` updates once bytes are flowing, refreshed at most every 3 seconds) → `Uploading to Telegram…`, then is deleted. A leading ~3 second wait before progress appears is yt-dlp extracting post metadata.

## Requirements

- Windows with Python 3.11 or newer (tested on Python 3.14.7)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- Your numeric Telegram user ID (for example from [@userinfobot](https://t.me/userinfobot))
- Optional: an Instagram-only `cookies.txt` export for logged-in content

Dependencies are pinned in `requirements.txt`: `python-telegram-bot`, `yt-dlp`, `curl-cffi` (browser impersonation for yt-dlp), and `python-dotenv`. `ffmpeg` is not required for typical single-file MP4 posts.

## Setup

Download or clone the project, open PowerShell in the project folder, then:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

On Linux or macOS, use `python3 -m venv .venv`, `.venv/bin/python -m pip install -r requirements.txt`, and `cp .env.example .env` instead; where the commands below use `.\.venv\Scripts\python.exe`, use `.venv/bin/python`.

The virtual environment, installed packages, and `.env` are not included in a clone or download (git ignores them), and no secrets are stored in this repository. Logged-in fallback also needs your own Instagram cookies file (see [Logged-in Instagram access (cookies)](#logged-in-instagram-access-cookies)), and compressing videos over the upload limit needs `ffmpeg` on `PATH`; both are optional.

Fill in `.env`:

| Variable | Required | Meaning |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Token from @BotFather. Keep it secret. |
| `TELEGRAM_ALLOWED_USER_IDS` | Yes | Comma-separated numeric Telegram user IDs allowed to use the bot in private chats and groups. |
| `TELEGRAM_AUTH_USER_IDS` | No | Subset of the allowed IDs that may use logged-in Instagram fallback. Leave empty to disable it. |
| `TELEGRAM_ALLOWED_GROUP_IDS` | No | Comma-separated negative group/supergroup chat IDs where **any member** may use the bot for public links. Leave empty to allow only the user IDs above in groups. |
| `INSTAGRAM_COOKIES_FILE` | No | Path to your Instagram-only `cookies.txt`. Required only for logged-in fallback. |
| `MAX_UPLOAD_MB` | No | Upload limit check in MB. Default `50`. See [Large files](#large-files). |
| `TELEGRAM_API_BASE_URL` | No | Only for a local Bot API server. Default `https://api.telegram.org/bot`. |
| `TELEGRAM_API_FILE_BASE_URL` | No | Only for a local Bot API server. Default `https://api.telegram.org/file/bot`. |

Start the bot from the project folder:

```powershell
.\.venv\Scripts\python.exe -m app
```

Keep that window open while you use the bot. Press `Ctrl+C` to stop it. Changing the user lists requires restarting the bot.

### Create the bot and find your IDs

1. In Telegram, message **@BotFather**, send `/newbot`, and follow the prompts. Copy the token into `TELEGRAM_BOT_TOKEN`.
2. Message **@userinfobot** to get your numeric Telegram user ID. Put it in both `TELEGRAM_ALLOWED_USER_IDS` and (if you want logged-in fallback) `TELEGRAM_AUTH_USER_IDS`.
3. To let other people use the bot, add their numeric IDs to `TELEGRAM_ALLOWED_USER_IDS`. Only add people you trust to `TELEGRAM_AUTH_USER_IDS`, since their downloads use the same Instagram session and count against its rate limits.
4. Start the bot, open a private chat with it, and send `/start`, `/help`, or an Instagram link. You can also add it to a group (see [Groups](#groups)).

Unauthorized users in private chats, group members outside enabled groups, and channel posts are ignored.

### Groups

- Only users in `TELEGRAM_ALLOWED_USER_IDS` can use the bot in private chats and in groups that are not listed in `TELEGRAM_ALLOWED_GROUP_IDS`.
- Add a group's numeric chat ID (a negative number such as `-1001234567890`) to `TELEGRAM_ALLOWED_GROUP_IDS` to let **every member of that group** use the bot there. Only open groups you trust: any member can then trigger public downloads, each capped at 5 links in progress per user. Members who are not in `TELEGRAM_AUTH_USER_IDS` never trigger the logged-in cookie fallback; they get public downloads only.
- To find a group's chat ID, add the bot to the group and send `/start@YourBot` (or an Instagram link). Until the group is enabled, the bot's reply in that group includes `Group chat ID: -100…` and the variable to set. Add the ID to `TELEGRAM_ALLOWED_GROUP_IDS` in `.env`, restart the bot, and every member of that group can use it.
- The bot only reacts in groups when a message contains an `instagram.com` link, mentions the bot (`@YourBot`), or replies to one of the bot's messages. Ordinary group chatter is ignored.
- Results (status, videos, credits, errors) are posted in the group. `/start`, `/help`, and `/status` work in groups too; if another bot uses the same command, address it as `/status@YourBot`.
- The **Delete** button in a group only works for the user who sent the link; other members clicking it changes nothing.
- Telegram only delivers ordinary group messages to a bot when its privacy mode is disabled, or when the bot is an administrator, or when the message is a command, mentions the bot, or replies to it. If links in the group are ignored, open **@BotFather** → `/setprivacy` → select the bot → **Disable** (or make the bot a group admin), or send the link with `@YourBot` in the same message.

## Usage

Send one link such as:

```text
https://www.instagram.com/reel/Code1/
https://www.instagram.com/p/Code1/?igsh=...
```

Share text containing Instagram links also works. You can send up to 5 links in one message; duplicates are collapsed and links are processed in order. Supported are single-video posts, Reels, and multi-video carousels on `instagram.com`, `www.instagram.com`, and `m.instagram.com` over `https://`.

Not supported: photo-only posts, photo entries inside a carousel (the video entries are still delivered), Stories, highlights, profile links, live content, and non-Instagram sites.

The bot first replies with a status message for each link, downloads the video(s) into a temporary folder, uploads them to your chat, then deletes the temporary folder whether the job succeeded or failed. A successful public download is cached for 30 minutes under `<temp>/insta-telegram-cache` (capped at 200 MB, oldest entries evicted first) so resending the same link is nearly instant; logged-in downloads are never cached. Leftover temporary folders from a crash are removed on the next start. At most 5 links per user can be in progress or queued at once; further links get a short "limit" reply until one finishes.

## Access levels

- **Allowed (`TELEGRAM_ALLOWED_USER_IDS`):** can use `/start`, `/help`, and public Instagram links.
- **Allowed + auth (`TELEGRAM_AUTH_USER_IDS`):** can additionally trigger the logged-in fallback when a public attempt says a login is required.

Every ID in `TELEGRAM_AUTH_USER_IDS` must also appear in `TELEGRAM_ALLOWED_USER_IDS`, otherwise the bot refuses to start and names the mismatched IDs.

## Logged-in Instagram access (cookies)

Some posts are only visible to logged-in accounts, and Instagram sometimes rate-limits anonymous requests. For those cases, the bot can retry with your own Instagram session cookies.

1. In a browser where you are logged in to Instagram, export cookies for **instagram.com only** in Netscape `cookies.txt` format. Only do this on your own computer.
2. Save the file outside the project, for example:
   ```text
   C:\Users\<you>\.insta-telegram-bot\instagram_cookies.txt
   ```
3. Set `INSTAGRAM_COOKIES_FILE` in `.env` to that path (forward slashes or a raw path both work; see `.env.example`).
4. Put your Telegram ID in `TELEGRAM_AUTH_USER_IDS` and restart the bot.

How it behaves:

- For every link, the bot tries a normal public download first. Public links never use your cookies.
- If the public attempt reports that login is required, the sender is in `TELEGRAM_AUTH_USER_IDS`, and the cookie file is usable, the bot retries with the cookies.
- The cookie file must contain a Netscape-format `sessionid` cookie for `instagram.com` (or a subdomain such as `www.instagram.com`). The bot checks this before retrying and gives a specific error otherwise. It never prints cookie values.
- `yt-dlp` rewrites its cookie file when it finishes, so the bot gives it a disposable copy inside the job folder and deletes that copy right after extraction. Your original export is not modified.
- Replace the cookie file with a fresh export when the session expires; no restart is needed to pick up the new file contents.
- The bot only accesses content that the logged-in Instagram account can already see. It does not log in with a username/password and does not bypass checkpoints, private-account restrictions, or access controls.

### Cookie safety

A `cookies.txt` file is a bearer credential for the Instagram account. Anyone with the file can act as that account.

- Prefer a dedicated Instagram account for this bot if practical, and grant it only the access you are comfortable exposing.
- Never send the cookie file through Telegram, paste it in chat, or put it in `.env`.
- Keep it outside this project; `.gitignore` also excludes `cookies*.txt` and `*_cookies.txt` as a safety net.
- If the file leaks, log out of that Instagram session or change the account password to invalidate it, then export new cookies.
- Automation through Instagram's web endpoints can trigger checkpoints, rate limits, or account restrictions. Use this only for content you own or have permission to save and share.

Login-required detection is based on `yt-dlp`/Instagram error messages, which can change. Update `yt-dlp` (`python -m pip install --upgrade yt-dlp`) if public downloads start failing for no clear reason.

## Large files

The official free Telegram Bot API accepts uploads up to **50 MB**. The bot checks the downloaded file size before uploading. If a video is larger than `MAX_UPLOAD_MB` and `ffmpeg` is available on `PATH` (and the video duration is known), the bot re-encodes it with H.264/AAC to fit under the limit and uploads the result. Without `ffmpeg`, or if compression fails or still lands over the limit, it does not trim or split the video; it replies with the actual size, the limit, and the source link.

A larger limit needs a self-hosted local Telegram Bot API server (free, but extra setup with Telegram API credentials and TDLib server binaries, which are not included here):

```dotenv
MAX_UPLOAD_MB=2000
TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
TELEGRAM_API_FILE_BASE_URL=http://127.0.0.1:8081/file/bot
```

Only raise `MAX_UPLOAD_MB` above 50 when those URLs point at a working local server; the official API will still reject larger uploads.

## Errors you may see

| Message | Meaning / fix |
| --- | --- |
| This post needs an Instagram login, and your Telegram account only has public-download access. | Add the sender's Telegram ID to `TELEGRAM_AUTH_USER_IDS` (and `TELEGRAM_ALLOWED_USER_IDS`) and restart. |
| Logged-in Instagram access isn't ready: the cookies file is missing / empty / not in Netscape format / has no Instagram sessionid. | Check `INSTAGRAM_COOKIES_FILE` points to a fresh Instagram-only `cookies.txt` export that includes `sessionid`. |
| Instagram still requires a login after using the saved cookies. | The cookies expired or that account cannot see the post. Export fresh cookies and retry. |
| This post doesn't contain a downloadable video. | Photo-only post, photo-only carousel, or no supported video format. |
| You already have N link(s) in progress, and the limit is 5... | Wait for a queued link to finish, then send the remaining links. |
| Send at most 5 links at a time. | Split the message into batches of up to 5 links. |
| The video is X MB, over the Y MB upload limit... | Raise the limit with a local Bot API server or send a smaller video. |
| Instagram didn't return the video... | The post may be private, removed, or temporarily rate-limited. Try again later or check with cookies access. |
| Bot ignores you | Confirm your numeric ID is in `TELEGRAM_ALLOWED_USER_IDS` and restart after editing `.env`. In a group, send an `instagram.com` link, mention the bot, or reply to one of its messages; if the group isn't enabled the bot replies with its chat ID to add to `TELEGRAM_ALLOWED_GROUP_IDS`. Also see [Groups](#groups) for Telegram's privacy setting. |

Logs go to the terminal. Each link prints timings: status reply sent, download finished, upload finished, and total handled time, so slow links can be profiled without debug logging. A startup warning is logged if `TELEGRAM_AUTH_USER_IDS` is non-empty but the cookies file is unusable. HTTP client logs are kept at warning level so Telegram request URLs containing the bot token are not written at info level. Do not share log output if you have added extra debug logging.

## Project layout

```text
app/
  __main__.py       entry point: python -m app
  config.py         .env loading and validation
  captions.py       credit formatting, caption limits, follow-up chunking
  instagram.py      link validation, cookie checks, yt-dlp download and auth policy
  bot.py            Telegram handlers, queueing, delivery, logging setup
tests/              unit and flow tests using fake downloaders and Telegram objects
.env.example        configuration template
requirements.txt    runtime dependencies (pinned)
requirements-dev.txt  runtime + test dependencies
pytest.ini          pytest configuration
```

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The suite uses no network or real Telegram/Instagram credentials. It covers configuration validation (including open group chat IDs), link allowlisting and lookalike domains, multi-link parsing, caption truncation and chunking, cookie-file validation, downloader auth retry/error mapping, carousels, cache hits/expiry/eviction, ffmpeg compression fallbacks, stale temp cleanup, Telegram handlers for private chats and groups, group addressing rules, group enabling and per-member public-only access, plain-text delivery, status stages and progress text, overlapping upload/download locking, per-user queue caps, the Delete button and requester checks, `/status`, error handling, and error fallbacks.

Before relying on the bot, run one live check yourself with a public test link and your own bot token: `/start`, a real Reel, confirm the video plays in Telegram with the caption and credit, and confirm the temporary folder is gone.

## Legal and platform notes

Only download content you own or have permission to save and share; attribution does not grant reuse rights. Instagram can change its pages or restrict access at any time, so public downloads may occasionally fail until `yt-dlp` is updated. Using cookies with automation may conflict with Instagram's terms and carries account risk; you are responsible for how you use the account and the downloaded content.

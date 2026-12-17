# Instagram to Telegram bot

Send an Instagram post or Reel link to a Telegram bot and get the video back with its original caption and a source credit. Runs locally on your own computer using Telegram long polling — no public server, domain, or paid hosting is needed.

Day-to-day changes (adding or removing users and groups, refreshing cookies, restarting, logs, backup) are in the [operator guide](GUIDE.md).

```text
You:    https://www.instagram.com/reel/Code1/
Bot:    [video] with the original caption
        Credit: @creator
        Source: https://www.instagram.com/reel/Code1/
```

## Contents

- [Operator guide (add, remove, change)](GUIDE.md) — day-to-day handbook for users, groups, cookies, logs, backup, and uninstalling
- [Features](#features)
- [What it sends](#what-it-sends)
- [Supported and unsupported links](#supported-and-unsupported-links)
- [Requirements](#requirements)
- [Setup (step by step)](#setup-step-by-step)
  - [1. Install Python (and Git)](#1-install-python-and-git)
  - [2. Download the project](#2-download-the-project)
  - [3. Create the virtual environment and install dependencies](#3-create-the-virtual-environment-and-install-dependencies)
  - [4. Create a Telegram bot](#4-create-a-telegram-bot)
  - [5. Find your Telegram user ID](#5-find-your-telegram-user-id)
  - [6. Configure `.env`](#6-configure-env)
  - [7. Start the bot](#7-start-the-bot)
  - [8. Test it in Telegram](#8-test-it-in-telegram)
  - [Linux and macOS commands](#linux-and-macos-commands)
- [Configuration reference](#configuration-reference)
- [Using the bot](#using-the-bot)
- [Groups](#groups)
- [Logged-in Instagram access (cookies)](#logged-in-instagram-access-cookies)
- [Large files and ffmpeg](#large-files-and-ffmpeg)
- [Keeping the bot running](#keeping-the-bot-running)
- [Troubleshooting](#troubleshooting)
- [Security and privacy](#security-and-privacy)
- [Development and tests](#development-and-tests)
- [Project layout](#project-layout)
- [Legal and platform notes](#legal-and-platform-notes)

## Features

- **Private chats and groups:** use it one-to-one or add it to a group where any member can send links (groups must be explicitly enabled).
- **Batch friendly:** send up to 5 links in one message. Duplicates are collapsed and links are processed in order.
- **Carousels:** multi-video posts are delivered video by video, labeled `Part 2/N`, `Part 3/N`, with the credit kept on every video.
- **Original caption and credit:** the caption is sent with the video when it fits. Long captions keep a short preview on the video and continue in full as plain-text messages right after it.
- **Live progress:** a status message shows queue position, download progress (MB and %), and the upload stage, then disappears when the upload finishes.
- **Queued downloads, overlapping uploads:** downloads run one at a time to go easy on Instagram, while the next link downloads during the previous upload.
- **Fast repeat sends:** successful public downloads are cached for 30 minutes (up to 200 MB), so resending the same link is nearly instant.
- **Large videos:** videos over the upload limit are compressed with `ffmpeg` to fit when possible.
- **Delete button:** the last message of each delivery has an inline **Delete** button that removes every message the bot sent for that post.
- **Self-diagnosis:** `/status` reports uptime, active/queued jobs, upload limit, yt-dlp version, logged-in cookie readiness, open groups, and cached downloads. `/start` shows the full feature list; `/help` gives the short version.
- **Optional logged-in fallback:** for posts that require an Instagram login, the bot can retry with your exported Instagram session cookies.

## What it sends

The video is sent with its original caption and a credit block:

```text
<original Instagram caption>

Credit: @username
Source: https://www.instagram.com/reel/...
```

- If the caption does not fit in Telegram's 1,024-unit media-caption limit, the video gets a shortened preview plus the credit, and the full caption follows immediately as plain-text message(s) starting with `Full caption:`.
- Captions are sent without Markdown or HTML parsing, so characters like `*`, `_`, or `<` appear exactly as written.
- Length limits are checked in UTF-16 code units (the way Telegram counts), so emoji-heavy captions are truncated and split safely.
- For a multi-video carousel, the first video carries the original caption with the credit; each following video is sent separately as `Part 2/N`, `Part 3/N`, and so on, with the credit.
- The last message of every delivery has an inline **Delete** button. In groups, only the user who sent the link can use it.

The status message moves through:

```text
Queued - N links ahead of this one.
Downloading the video.
Downloading the video. 1.4 / 4.2 MB (33%)
Uploading to Telegram.
```

It is deleted once the post is delivered. The first few seconds after sending a link are usually yt-dlp extracting post metadata, before progress numbers appear.

## Supported and unsupported links

Supported:

- Single-video posts and Reels from `instagram.com`, `www.instagram.com`, and `m.instagram.com` over `https://` (links like `/p/…`, `/reel/…`, `/reels/…`, or `/tv/…`).
- Multi-video carousels (every video in the carousel is sent).
- Up to 5 links per message, with or without surrounding text.

Not supported:

- Photo-only posts and photo entries inside a carousel (the video entries in the same carousel are still delivered).
- Stories, highlights, live content, and profile links.
- `http://` links, short share links, or non-Instagram sites.

## Requirements

- Windows, Linux, or macOS with **Python 3.11 or newer** (tested on Windows with Python 3.14.7)
- A Telegram bot token from [@BotFather](https://t.me/BotFather)
- Your numeric Telegram user ID (for example from [@userinfobot](https://t.me/userinfobot))
- Optional: an Instagram-only `cookies.txt` export for login-required posts
- Optional: `ffmpeg` for compressing videos over the upload limit

Dependencies are pinned in `requirements.txt`: `python-telegram-bot`, `yt-dlp`, `curl-cffi`, and `python-dotenv`.

## Setup (step by step)

The steps below use Windows PowerShell. Linux and macOS equivalents are in [Linux and macOS commands](#linux-and-macos-commands).

### 1. Install Python (and Git)

Check whether Python is installed:

```powershell
py --version
```

If that fails, install Python 3.11 or newer from [python.org/downloads](https://www.python.org/downloads/) (tick **Add python.exe to PATH**) or with:

```powershell
winget install Python.Python.3.14
```

Git is optional: you can clone with it or download the ZIP from GitHub instead.

```powershell
winget install Git.Git
```

Close and reopen PowerShell after installing so the new commands are on `PATH`.

### 2. Download the project

With Git:

```powershell
git clone https://github.com/adnanqamardev-source/insta-to-telegram-bot.git
cd insta-to-telegram-bot
```

Without Git: open `https://github.com/adnanqamardev-source/insta-to-telegram-bot`, click **Code → Download ZIP**, extract it anywhere, then open PowerShell in that folder.

### 3. Create the virtual environment and install dependencies

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The commands below call `.\.venv\Scripts\python.exe` directly, so you do not need to activate the virtual environment in each new terminal.

### 4. Create a Telegram bot

1. Open Telegram and message [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the prompts (display name and a username ending in `bot`).
3. Copy the token BotFather gives you (it looks like `123456789:ABCdef...`). Treat it like a password.
4. Optional: in BotFather, use `/setdescription` and `/setuserpic` to make the bot easier to recognize.

### 5. Find your Telegram user ID

Message [@userinfobot](https://t.me/userinfobot) on Telegram. It replies with your numeric user ID (for example `123456789`). Use that number in the next step. This is a Telegram user ID, not your username.

### 6. Configure `.env`

Copy the example file and open it in Notepad:

```powershell
Copy-Item .env.example .env
notepad .env
```

Set at least these lines (keep the others as `50` or leave them empty):

```dotenv
TELEGRAM_BOT_TOKEN=123456789:replace-with-your-bot-token
TELEGRAM_ALLOWED_USER_IDS=123456789
TELEGRAM_AUTH_USER_IDS=
TELEGRAM_ALLOWED_GROUP_IDS=
```

Save and close Notepad. Notes:

- `TELEGRAM_ALLOWED_USER_IDS` is comma-separated, e.g. `123456789,987654321`.
- Put your own ID in `TELEGRAM_AUTH_USER_IDS` only if you plan to set up cookies (see [Logged-in Instagram access](#logged-in-instagram-access-cookies)).
- `.env` is listed in `.gitignore` and is never committed or uploaded.
- Run the bot from the project folder; that is where `.env` is read from. Existing environment variables override values from `.env`.

### 7. Start the bot

```powershell
.\.venv\Scripts\python.exe -m app
```

You should see log lines like:

```text
Bot starting: 1 allowed user(s), 0 with logged-in Instagram access, 0 open group chat(s) (all members use logged-in fallback), cookies not configured, upload limit 50 MB
Press Ctrl+C to stop the bot.
Application started
```

Leave this window open while you use the bot. Press `Ctrl+C` to stop it. After editing `.env`, stop and start the bot again.

If anything in `.env` is wrong, the bot prints a specific `Configuration error: ...` or `Startup error: ...` instead of starting.

### 8. Test it in Telegram

1. Open a private chat with your bot (search for its username) and send `/start`. You should get the feature tour.
2. Send a public Instagram Reel link, e.g. `https://www.instagram.com/reel/Code1/` (use any public Reel).
3. You should see the status message change from downloading to uploading, disappear, and then receive the video with its caption and credit.
4. Send `/status` to check the bot's state.

If nothing happens in a private chat, confirm your numeric ID is in `TELEGRAM_ALLOWED_USER_IDS` and restart the bot.

### Linux and macOS commands

The same steps work with these substitutions:

```bash
git clone https://github.com/adnanqamardev-source/insta-to-telegram-bot.git
cd insta-to-telegram-bot

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt

cp .env.example .env
nano .env            # or any editor

.venv/bin/python -m app
```

Use `.venv/bin/python` wherever the Windows steps show `.\.venv\Scripts\python.exe`. If `python3` is missing, install Python 3.11+ from your package manager or [python.org](https://www.python.org/downloads/).

## Configuration reference

All settings live in `.env` (see `.env.example`). Existing environment variables override values from `.env`.

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | — | Token from @BotFather. Keep it secret. |
| `TELEGRAM_ALLOWED_USER_IDS` | Yes | — | Comma-separated positive numeric Telegram user IDs allowed to use the bot in private chats and groups. |
| `TELEGRAM_AUTH_USER_IDS` | No | empty | Subset of `TELEGRAM_ALLOWED_USER_IDS` that may use the logged-in Instagram fallback. Every member of a group in `TELEGRAM_ALLOWED_GROUP_IDS` also gets the fallback while `TELEGRAM_AUTH_USER_IDS` is non-empty. Empty disables the fallback everywhere. |
| `TELEGRAM_ALLOWED_GROUP_IDS` | No | empty | Comma-separated negative group/supergroup chat IDs where **any member** may use the bot, including the logged-in fallback. Empty means only the user IDs above may use the bot in groups. |
| `INSTAGRAM_COOKIES_FILE` | No | empty | Path to an Instagram-only Netscape `cookies.txt` export. Needed only for logged-in fallback. |
| `MAX_UPLOAD_MB` | No | `50` | Upload size limit in MB, an integer from 1 to 2000. Above 50 requires a local Bot API server. |
| `TELEGRAM_API_BASE_URL` | No | `https://api.telegram.org/bot` | Only change for a self-hosted local Telegram Bot API server. |
| `TELEGRAM_API_FILE_BASE_URL` | No | `https://api.telegram.org/file/bot` | Only change for a self-hosted local Telegram Bot API server. |

Validation rules enforced at startup:

- Every ID in `TELEGRAM_AUTH_USER_IDS` must also be in `TELEGRAM_ALLOWED_USER_IDS`.
- User IDs must be positive integers; group chat IDs must be negative integers; entries are comma-separated.
- `MAX_UPLOAD_MB` must be a whole number between 1 and 2000.
- `TELEGRAM_API_BASE_URL` and `TELEGRAM_API_FILE_BASE_URL` must start with `http://` or `https://`.
- Errors name the variable and the bad value, and the bot exits with code 1 instead of starting half-configured.

## Using the bot

| Command | What it does |
| --- | --- |
| `/start` | Shows the full feature list, your access level, and the limits for the bot. |
| `/help` | Short summary with your access level and upload limit. |
| `/status` | Uptime, jobs in progress or queued, upload limit, yt-dlp version, logged-in fallback status and cookie readiness, open group chats, and cached download count. |

Sending links:

- Send one or more Instagram post or Reel links. Up to 5 links per message; duplicates are collapsed and links are processed in order. Share text around the links is fine.
- Each user can have at most 5 links in progress or queued. Additional links get a short "limit" reply until one finishes.
- Each link gets its own status message. Jobs are queued and downloads never overlap; when one upload starts, the next download can begin.
- Successful public downloads are cached for 30 minutes under `<temp>/insta-telegram-cache` (capped at 200 MB, oldest entries evicted first). Logged-in downloads are never cached.
- Temporary job folders are removed after delivery or failure; leftovers from a crash are cleaned up on the next start.
- Only one running copy of the bot per token works. A second copy causes Telegram `Conflict` errors.

## Groups

You can add the bot to a group and choose whether only your allowlisted users or every group member may use it.

### Let only allowlisted users use the bot in a group

Leave `TELEGRAM_ALLOWED_GROUP_IDS` empty. Users in `TELEGRAM_ALLOWED_USER_IDS` can send links and commands in any group; everyone else is ignored. The bot still only reacts to Instagram links, mentions of the bot, or replies to the bot's own messages.

### Let every member of a group use the bot

1. Add the bot to the group.
2. Make sure Telegram delivers group messages to the bot. Either:
   - In [@BotFather](https://t.me/BotFather), send `/setprivacy`, select your bot, and choose **Disable**; or
   - Make the bot a group administrator; or
   - Always mention the bot (`@YourBot`) in the same message as the link.
3. In the group, send `/start@YourBot` (replace `YourBot` with your bot's username) or an Instagram link.
4. Before the group is enabled, the bot replies in the group with its chat ID and how to enable it, for example:
   ```text
   This group isn't enabled for the bot yet. Ask the bot owner to add this chat ID to TELEGRAM_ALLOWED_GROUP_IDS in .env and restart the bot:
   -1001234567890
   ```
   The chat ID is also written to the bot log.
5. Add that negative number to `TELEGRAM_ALLOWED_GROUP_IDS` in `.env` (comma-separate multiple groups), stop the bot, and start it again.
6. Confirm the startup log shows the open group (`... 1 open group chat(s) ...`) and `/status` includes `and all members of 1 open group chat(s)`. The `Group chat ID` footer disappears from `/start` and `/help` in that group.

What changes in an enabled group:

- Every member of the group can send Instagram links and use `/start`, `/help`, and `/status` there.
- The bot still only reacts to messages containing an `instagram.com` link, mentioning the bot, or replying to one of the bot's messages. Ordinary group chatter is ignored.
- Each member has their own 5-link queue limit.
- The **Delete** button only works for the member who sent that link.
- **Logged-in fallback is shared:** while `TELEGRAM_AUTH_USER_IDS` is non-empty, every member of an enabled group can trigger the logged-in cookie fallback with the bot owner's saved Instagram cookies. Only enable groups whose members you trust with that session — their downloads use the same Instagram session, count against its rate limits, and can contribute to Instagram checkpoints or restrictions. To keep cookies limited to specific people, leave `TELEGRAM_ALLOWED_GROUP_IDS` empty or remove the group from it.
- Members of enabled groups are still ignored in private chats.

## Logged-in Instagram access (cookies)

Some posts require an Instagram login to view, and Instagram sometimes rate-limits anonymous requests. For those cases the bot can retry with your own Instagram session cookies.

### Set it up

1. In a browser where you are logged in to Instagram, export cookies for **instagram.com only** in Netscape `cookies.txt` format using a cookie-export browser extension. Do this only on your own computer.
2. Save the file outside the project folder, for example:
   ```text
   C:\Users\<you>\.insta-telegram-bot\instagram_cookies.txt
   ```
3. Set the path in `.env` (forward slashes or escaped backslashes both work):
   ```dotenv
   INSTAGRAM_COOKIES_FILE=C:/Users/YourName/.insta-telegram-bot/instagram_cookies.txt
   ```
4. Put at least one allowed user ID in `TELEGRAM_AUTH_USER_IDS`, for example your own ID, and restart the bot.
5. If you want every member of an enabled group to get the fallback too, add the group to `TELEGRAM_ALLOWED_GROUP_IDS` (see [Groups](#groups)).

### How the fallback behaves

- For every link, the bot tries a public download first. Public downloads never use your cookies.
- If the public attempt reports that a login is required (or that the content is restricted to certain audiences), and the sender is in `TELEGRAM_AUTH_USER_IDS` (or in an enabled group while `TELEGRAM_AUTH_USER_IDS` is non-empty), and the cookie file is usable, the bot retries with the cookies.
- The cookie file must be under 5 MB and contain a Netscape-format `sessionid` cookie for `instagram.com` (or a subdomain such as `www.instagram.com`). The bot checks this before retrying and gives a specific error otherwise. Cookie values are never printed.
- `yt-dlp` rewrites its cookie file when it finishes, so the bot passes a disposable copy inside the job folder and deletes it right after extraction. Your original export is not modified.
- Replace the cookie file with a fresh export when the session expires; no restart is needed to pick up new file contents.
- The bot only accesses content the logged-in account can already see. It does not log in with a username and password and does not bypass checkpoints, private-account restrictions, or access controls.

### Cookie safety

A `cookies.txt` file is a bearer credential for the Instagram account: anyone who has the file can act as that account.

- Prefer a dedicated Instagram account for the bot if practical, and grant it only the access you are comfortable exposing.
- Never send the cookie file through Telegram, paste it in chat, or put it in `.env`.
- Keep it outside this project. `.gitignore` excludes `cookies*.txt` and `*_cookies.txt` as an extra safety net.
- Never enable a group whose members you would not trust with your Instagram session (see [Groups](#groups)).
- If the file leaks, log out of that Instagram session or change the account password to invalidate it, then export new cookies.
- Automation through Instagram's web endpoints can trigger checkpoints, rate limits, or account restrictions. Use it only for content you own or have permission to save and share.

Login-required detection is based on `yt-dlp`/Instagram error messages, which can change over time. If public downloads start failing for no clear reason, update `yt-dlp` first:

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade yt-dlp
```

## Large files and ffmpeg

The official free Telegram Bot API accepts uploads up to **50 MB**. The bot checks the downloaded size before uploading.

If a video is larger than `MAX_UPLOAD_MB` and `ffmpeg` is available, the bot re-encodes it with H.264/AAC to fit under the limit and uploads the result. Without `ffmpeg`, or if compression fails or still lands over the limit, the bot does not trim or split the video; it replies with the actual size, the limit, and the source link.

Install `ffmpeg` (optional):

```powershell
# Windows (WinGet). The bot also finds ffmpeg in the default WinGet Gyan.FFmpeg package folder.
winget install Gyan.FFmpeg
```

```bash
# macOS
brew install ffmpeg

# Debian/Ubuntu
sudo apt install ffmpeg
```

To allow uploads above 50 MB you need a self-hosted local Telegram Bot API server in `--local` mode (not included here; it requires Telegram API credentials and the Telegram Bot API server binary):

```dotenv
MAX_UPLOAD_MB=2000
TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
TELEGRAM_API_FILE_BASE_URL=http://127.0.0.1:8081/file/bot
```

Only raise `MAX_UPLOAD_MB` above 50 when those URLs point at a working local server; the official Telegram API will still reject larger uploads.

## Keeping the bot running

Running `python -m app` in a terminal stops when the window closes, the PC restarts, or the process crashes. The `scripts` folder contains a supervisor that keeps it up on Windows:

| File | Purpose |
| --- | --- |
| `scripts\install-autostart.ps1` | Registers the scheduled task, stops the PC from sleeping while plugged in, and starts the bot now. |
| `scripts\run-bot.ps1` | Starts the bot and restarts it after a crash (10 s, backing off to 5 minutes). Refuses to start a second copy. |
| `scripts\launch-bot.cmd` | Sends bot output to the log file. |
| `scripts\uninstall-autostart.ps1` | Stops the bot and removes the scheduled task. |

Install it once from a normal PowerShell window (no administrator rights needed):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1
```

This registers the scheduled task `InstaToTelegramBot`, which starts at sign-in and is re-checked every five minutes, so the bot comes back after a crash, a closed window, or a reboot. Confirm it is alive with `/status` in Telegram.

Logs are kept for 14 days:

```text
logs\bot-YYYYMMDD.log       bot output: links, timings, errors
logs\wrapper-YYYYMMDD.log   starts, exit codes, restart delays
```

Follow them live with:

```powershell
Get-Content .\logs\bot-*.log -Tail 50 -Wait
```

Things to know:

- The task runs in your user session, so the bot is online while you are signed in. After a reboot it starts at sign-in; enable automatic sign-in (`netplwiz`) if you want it up without anyone logging in.
- `install-autostart.ps1` sets standby and hibernation to never while plugged in. Pass `-SkipPowerSettings` to leave the power plan alone. A laptop on battery can still sleep.
- Only one copy may poll Telegram. Stop a manual `python -m app` before starting the task; the supervisor exits instead of starting a duplicate.
- After changing `.env`, restart the bot: `Stop-ScheduledTask -TaskName InstaToTelegramBot; Start-ScheduledTask -TaskName InstaToTelegramBot`.
- To stop the bot and remove the task: `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\uninstall-autostart.ps1`.
- On Linux, use the same `python -m app` command under a `systemd` service with `Restart=always` instead of these scripts.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Configuration error: TELEGRAM_BOT_TOKEN is required...` | Copy `.env.example` to `.env`, fill in the token, and run the bot from the project folder. |
| `Configuration error: ...` naming another variable | Fix the named value in `.env`. User IDs must be positive, group IDs negative, auth IDs must be a subset of allowed IDs, and `MAX_UPLOAD_MB` must be 1–2000. |
| `Startup error: InvalidToken...` or Telegram rejected `TELEGRAM_BOT_TOKEN` | Copy the full token from @BotFather again; make sure there are no quotes or extra spaces around it. |
| Bot ignores you in private chat | Confirm your numeric ID is in `TELEGRAM_ALLOWED_USER_IDS` and restart the bot. |
| Bot ignores links in a group | Send an `instagram.com` link, mention the bot, or reply to one of its messages. If the group is not enabled yet, the bot replies with its chat ID to add to `TELEGRAM_ALLOWED_GROUP_IDS`. If nothing at all arrives, disable privacy mode in @BotFather (`/setprivacy`) or make the bot a group admin. |
| `This post needs an Instagram login, and your Telegram account only has public-download access...` | Add the sender's Telegram ID to `TELEGRAM_AUTH_USER_IDS` (and `TELEGRAM_ALLOWED_USER_IDS`) and restart, or add the sender's group chat ID to `TELEGRAM_ALLOWED_GROUP_IDS`. |
| `Logged-in Instagram access isn't ready: ...` | Point `INSTAGRAM_COOKIES_FILE` at a fresh Instagram-only `cookies.txt` export that includes `sessionid`. |
| `Instagram still requires a login after using the saved cookies...` | The cookies expired, or that Instagram account cannot see the post. Export fresh cookies and retry. |
| `This post doesn't contain a downloadable video.` | Photo-only post, photo-only carousel, or no supported video format. |
| `Send at most 5 links at a time.` | Split the message into batches of up to 5 links. |
| `You already have N link(s) in progress, and the limit is 5...` | Wait for a queued link to finish, then send the remaining links. |
| `The video is X MB, which is over the Y MB upload limit...` | Install `ffmpeg`, lower `MAX_UPLOAD_MB`, or use a local Bot API server. |
| `Instagram didn't return the video...` | The post may be private, removed, or temporarily blocked. Try again later, check the link in a browser, or set up cookies. |
| `Conflict` errors in the log or the bot randomly stops | Another copy of the bot is running with the same token. Stop the extra copy. |
| Telegram rejects a large upload | The official Bot API limit is 50 MB; install `ffmpeg` for automatic compression or use a local Bot API server. |

Logs go to the terminal, and to `logs\bot-YYYYMMDD.log` when the bot is started by the supervisor. Each link logs timings (status reply sent, download finished, upload finished, total handled time), so slow links can be profiled without debug logging. Failed links log the URL, user ID, chat ID, error type, and the underlying yt-dlp error for local diagnosis; the chat reply stays short and does not show that raw detail. A startup warning is logged if `TELEGRAM_AUTH_USER_IDS` is non-empty but the cookies file is unusable. HTTP client logs are kept at warning level so Telegram request URLs containing the bot token are not written at info level. Do not share log output if you add extra debug logging.

Before relying on the bot, run one live check yourself with your own bot token and a public test Reel: `/start`, send the link, confirm the video plays in Telegram with the caption and credit, and confirm `/status` no longer lists queued work.

## Security and privacy

- **Secrets are never committed.** `.env`, `.venv/`, and cookie files (`cookies*.txt`, `*_cookies.txt`) are ignored by Git. Never remove those rules or force-add those files.
- **Bot token:** anyone with `TELEGRAM_BOT_TOKEN` controls the bot. If it leaks, revoke it in @BotFather with `/revoke` and update `.env`.
- **Cookies:** a `cookies.txt` is a bearer credential for the Instagram account. Keep it outside the repository and revoke it by logging out of that session or changing the password if it leaks. See [Cookie safety](#cookie-safety).
- **Access control:** unauthorized users in private chats, members of groups not listed in `TELEGRAM_ALLOWED_GROUP_IDS`, and channel posts are ignored. If a user messages a group that is not enabled, the bot replies with that group's chat ID so the owner can decide whether to enable it.
- **Open groups share cookies:** every member of an enabled group can trigger the logged-in fallback with the owner's cookies while `TELEGRAM_AUTH_USER_IDS` is non-empty. Only enable trusted groups; remove a group ID from `TELEGRAM_ALLOWED_GROUP_IDS` and restart to revoke access.
- **Group visibility:** `/status` works for any member of an enabled group and shows uptime, queue depth, upload limit, yt-dlp version, cookie readiness (not the cookies), group count, and cache count. It never shows tokens or cookie values.
- **Cache:** public downloads are cached in your system temp folder for 30 minutes; logged-in downloads are never cached.

## Development and tests

Install the development dependencies and run the test suite:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

The suite uses no network and no real Telegram or Instagram credentials (163 tests pass). It uses fake downloaders and Telegram objects and covers configuration validation (including open group chat IDs), link allowlisting and lookalike domains, multi-link parsing, caption truncation and chunking, cookie-file validation, auth retry and error mapping, carousels, cache hits/expiry/eviction, ffmpeg compression fallbacks, stale temp cleanup, Telegram handlers for private chats and groups, group addressing rules, group enabling with logged-in fallback for every member, audience-restricted cookie retries, plain-text delivery, status stages and progress text, overlapping upload/download locking, per-user queue caps, the Delete button and requester checks, `/status`, error handling, and error fallbacks.

## Project layout

```text
app/
  __main__.py       entry point: python -m app
  config.py         .env loading and validation
  captions.py       credit formatting, caption limits, follow-up chunking
  instagram.py      link validation, cookie checks, yt-dlp download, ffmpeg compression, cache
  bot.py            Telegram handlers, queueing, delivery, logging setup
tests/              unit and flow tests using fake downloaders and Telegram objects
scripts/            Windows autostart, restart supervisor, and launcher
GUIDE.md            operator handbook: add/remove users and groups, cookies, logs, backup
.env.example        configuration template
requirements.txt    runtime dependencies (pinned)
requirements-dev.txt  runtime + test dependencies
pytest.ini          pytest configuration
```

## Legal and platform notes

Only download content you own or have permission to save and share; attribution does not grant reuse rights. Instagram can change its pages or restrict access at any time, so public downloads may occasionally fail until `yt-dlp` is updated. Using cookies with automation may conflict with Instagram's terms and carries account risk; you are responsible for how you use the account and the downloaded content.

# Operator guide: add, remove, and change things

This is the day-to-day handbook for running your own copy of the bot: who can use it, which groups are open, Instagram cookies, upload limits, logs, restarts, backup, and uninstalling. For first-time installation, see [README.md](README.md#setup-step-by-step).

Every command below is Windows PowerShell and assumes you are in the project folder:

```powershell
cd C:\path\to\insta-to-telegram-bot
```

Placeholders like `123456789` and `-1001234567890` stand for your own Telegram IDs. The real values live in your `.env` (never commit or paste `.env` or the cookies file into chat).

## Contents

- [The three files that matter](#the-three-files-that-matter)
- [Start, stop, restart, and check](#start-stop-restart-and-check)
- [Who can use the bot: the model](#who-can-use-the-bot-the-model)
- [Add or remove a private-chat user](#add-or-remove-a-private-chat-user)
- [Add or remove logged-in (cookie) access for a user](#add-or-remove-logged-in-cookie-access-for-a-user)
- [Add or remove a group](#add-or-remove-a-group)
- [Turn the cookie fallback on, off, or refresh it](#turn-the-cookie-fallback-on-off-or-refresh-it)
- [Revoke or replace the bot token](#revoke-or-replace-the-bot-token)
- [Upload limit and ffmpeg](#upload-limit-and-ffmpeg)
- [Logs: where they are and how to read them](#logs-where-they-are-and-how-to-read-them)
- [Update the bot or yt-dlp](#update-the-bot-or-yt-dlp)
- [Backup, restore, and move to another PC](#backup-restore-and-move-to-another-pc)
- [Uninstall completely](#uninstall-completely)
- [Common mistakes that stop the bot from starting](#common-mistakes-that-stop-the-bot-from-starting)
- [Safety rules](#safety-rules)

## The three files that matter

| File | What it holds | How to edit |
| --- | --- | --- |
| `.env` (in the project) | Bot token, allowed user IDs, auth user IDs, open group IDs, cookie file path, upload limit | `notepad .env` — restart after editing |
| Cookies file (outside the project, e.g. `C:\Users\<you>\.insta-telegram-bot\instagram_cookies.txt`) | Your logged-in Instagram session | Replace the file to refresh; no restart needed |
| `scripts\` + scheduled task `InstaToTelegramBot` | Autostart and crash-restart on this PC | `scripts\install-autostart.ps1` / `scripts\uninstall-autostart.ps1` |

`.gitignore` already excludes `.env`, the virtual environment, cookie files, and `logs\`. Keep it that way.

---

## Start, stop, restart, and check

The bot normally runs as the Windows scheduled task `InstaToTelegramBot`. The task starts it at sign-in and re-checks it every 5 minutes; the supervisor (`scripts\run-bot.ps1`) restarts it if it crashes.

| I want to... | Command |
| --- | --- |
| See if the task and bot are running | `Get-ScheduledTask -TaskName InstaToTelegramBot` and `Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" \| Where-Object { $_.CommandLine -like '*-m app*' } \| Select-Object ProcessId` |
| Check from Telegram | `/status` — uptime, jobs in progress or queued, upload limit, yt-dlp version, fallback status, cookie readiness, open groups, cache count |
| Restart the bot (after editing `.env` or updating code) | `Stop-ScheduledTask -TaskName InstaToTelegramBot; Start-ScheduledTask -TaskName InstaToTelegramBot` |
| Stop the bot until next sign-in or reboot | `Stop-ScheduledTask -TaskName InstaToTelegramBot` |
| Start it again | `Start-ScheduledTask -TaskName InstaToTelegramBot` |
| Run once in the foreground (debugging) | First `Stop-ScheduledTask -TaskName InstaToTelegramBot`, then `.\.venv\Scripts\python.exe -m app`, then `Ctrl+C` and `Start-ScheduledTask -TaskName InstaToTelegramBot` |
| Follow logs live | `Get-Content .\logs\bot-*.log -Tail 50 -Wait` |
| Install autostart on a new PC | `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1` |
| Remove autostart and stop the bot | `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\uninstall-autostart.ps1` |
| Check power settings (never sleep on AC) | `powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE` — `Current AC Power Setting Index: 0x00000000` means never |

Rules:

- Run only **one** copy per bot token. A manual `python -m app` plus the task causes Telegram `Conflict` errors; `scripts\run-bot.ps1` refuses to start a second wrapper.
- The task runs in your signed-in Windows session: the bot is online while you are signed in. Enable automatic sign-in (`netplwiz`) if you want it up after a reboot without typing a password.
- On a laptop on battery, Windows can still sleep. The never-sleep settings apply on AC power.

After every restart, confirm the startup line in the log:

```text
Bot starting: 2 allowed user(s), 1 with logged-in Instagram access, 1 open group chat(s) (all members use logged-in fallback), cookies configured, upload limit 50 MB
```

How to read that line:

- **allowed user(s)** — number of IDs in `TELEGRAM_ALLOWED_USER_IDS`.
- **with logged-in Instagram access** — number of IDs in `TELEGRAM_AUTH_USER_IDS` (group members are not counted here; they are covered by the `open group chat(s)` part).
- **open group chat(s)** — number of IDs in `TELEGRAM_ALLOWED_GROUP_IDS`; the `(all members use logged-in fallback)` note only appears while `TELEGRAM_AUTH_USER_IDS` is non-empty.
- **cookies configured / not configured** — whether `INSTAGRAM_COOKIES_FILE` is set and the file validates.

---

## Who can use the bot: the model

Two separate questions:

1. **May this person use the bot at all?** (public links and commands)
   - Their numeric user ID is in `TELEGRAM_ALLOWED_USER_IDS` → yes, in private chat and groups.
   - Or they are a member of a group whose chat ID is in `TELEGRAM_ALLOWED_GROUP_IDS` → yes, in that group only.
   - Otherwise → ignored in private chat; in a group the bot replies with that group's chat ID if it receives the message.

2. **May they use your Instagram cookies for login-required or restricted posts?** (the logged-in fallback)
   - It is **off everywhere** if `TELEGRAM_AUTH_USER_IDS` is empty, even inside enabled groups.
   - If it is non-empty: their user ID is in `TELEGRAM_AUTH_USER_IDS`, **or** the message comes from an enabled group (`TELEGRAM_ALLOWED_GROUP_IDS`) — every member of that group gets the fallback.
   - Being in an enabled group never grants private-chat access: group members are still ignored in private chats unless their own ID is in `TELEGRAM_ALLOWED_USER_IDS`.

| Setting | Private chat | Group where bot is NOT enabled | Group in `TELEGRAM_ALLOWED_GROUP_IDS` |
| --- | --- | --- | --- |
| In `TELEGRAM_ALLOWED_USER_IDS`, not in `AUTH` | Public links | Public links | Public links |
| In `TELEGRAM_ALLOWED_USER_IDS` + `AUTH` | Public + logged-in | Public + logged-in | Public + logged-in |
| Not in `ALLOWED`, not in `AUTH` | Ignored | Bot replies with group chat ID | Public + logged-in (if `AUTH` is non-empty) |

The same two lists live in `.env`:

```dotenv
TELEGRAM_ALLOWED_USER_IDS=111111111,222222222
TELEGRAM_AUTH_USER_IDS=111111111
TELEGRAM_ALLOWED_GROUP_IDS=-1001234567890
```

Finding a user's numeric ID: ask them to message [@userinfobot](https://t.me/userinfobot) or any similar Telegram ID bot, or read it from the bot log line `Ignored ... from Telegram user <ID>` after they message the bot.

---

## Add or remove a private-chat user

**Add a user who should get public links only:**

1. Add their numeric ID to `TELEGRAM_ALLOWED_USER_IDS` in `.env` (comma-separated, no spaces needed). Leave `TELEGRAM_AUTH_USER_IDS` unchanged.
2. Restart: `Stop-ScheduledTask -TaskName InstaToTelegramBot; Start-ScheduledTask -TaskName InstaToTelegramBot`.
3. Check the startup line's `allowed user(s)` count, then have them send `/start`.

**Add a user who should also get the logged-in cookie fallback in private chat:**

1. Add their ID to `TELEGRAM_ALLOWED_USER_IDS` first.
2. Add the same ID to `TELEGRAM_AUTH_USER_IDS`.
3. Restart and check the `with logged-in Instagram access` count. `/start` in their chat should say `Your access: public links and logged-in Instagram links`.

**Remove a user completely:**

1. Delete their ID from **both** `TELEGRAM_AUTH_USER_IDS` (if present) and `TELEGRAM_ALLOWED_USER_IDS`. Leaving an ID in `TELEGRAM_AUTH_USER_IDS` after removing it from `TELEGRAM_ALLOWED_USER_IDS` makes the bot fail to start with `TELEGRAM_AUTH_USER_IDS contains IDs that are missing from TELEGRAM_ALLOWED_USER_IDS`.
2. Restart. From then on their private messages are ignored.

**Downgrade a user to public links only:** remove their ID from `TELEGRAM_AUTH_USER_IDS` only, then restart.

Note: a user must be in `TELEGRAM_AUTH_USER_IDS` for private-chat fallback even if they are in an enabled group — group membership never grants private-chat access.

---

## Add or remove logged-in (cookie) access for a user

- **Grant:** add the ID to `TELEGRAM_ALLOWED_USER_IDS` and `TELEGRAM_AUTH_USER_IDS`, restart. The cookies must also be set up (see [Turn the cookie fallback on, off, or refresh it](#turn-the-cookie-fallback-on-off-or-refresh-it)).
- **Revoke:** remove the ID from `TELEGRAM_AUTH_USER_IDS`, restart.
- **Grant to everyone in a group instead of one person:** add the group chat ID to `TELEGRAM_ALLOWED_GROUP_IDS` (see the next section). This requires at least one ID in `TELEGRAM_AUTH_USER_IDS`; it does not require adding each member anywhere. Only do this for groups whose members you trust with your Instagram session.
- **Grant to only specific members of a group (not everyone):** do **not** add the group to `TELEGRAM_ALLOWED_GROUP_IDS`. Leave it out and add the trusted members' IDs to `TELEGRAM_ALLOWED_USER_IDS` and `TELEGRAM_AUTH_USER_IDS` instead; they can use the fallback in any chat the bot sees them in.

---

## Add or remove a group

**Enable a group so every member can use the bot (including the cookie fallback):**

1. Add the bot to the group.
2. Make sure the bot receives group messages: in [@BotFather](https://t.me/BotFather) send `/setprivacy`, pick the bot, choose **Disable**; or make the bot a group admin; or mention the bot (`@YourBot`) in each message with a link.
3. Find the group chat ID: send `/start@YourBot` (or any link) in the group. If the group is not enabled yet, the bot replies with the chat ID, e.g. `-1001234567890`, and the log also records it. The ID is a negative number.
4. Add the ID to `TELEGRAM_ALLOWED_GROUP_IDS` in `.env` (comma-separate multiple groups):
   ```dotenv
   TELEGRAM_ALLOWED_GROUP_IDS=-1001234567890
   ```
5. Restart. The startup line should show `1 open group chat(s)`, and `/status` in the group should mention `and all members of 1 open group chat(s)`.

While `TELEGRAM_AUTH_USER_IDS` is non-empty, that gives **every member** of the group:

- permission to send links and use `/start`, `/help`, `/status` in the group;
- access to your Instagram cookies for login-required/restricted posts;
- each member has their own 5-link limit (up to 5 links in progress or queued per member);
- the **Delete** button is still restricted to the member who sent the link.

Members of the group are still ignored in private chats.

**Remove (close) a group:**

1. Delete its ID from `TELEGRAM_ALLOWED_GROUP_IDS` in `.env`.
2. Restart. From then on, non-allowlisted members are ignored again (the bot may reply with the group chat ID if they address it), and no group member gets the fallback. Allowlisted users in `TELEGRAM_ALLOWED_USER_IDS` can still use the bot in that group for public links.
3. Optionally remove the bot from the group in Telegram.

**Groups-only-on-allowlist (no group IDs):** leave `TELEGRAM_ALLOWED_GROUP_IDS` empty. Allowlisted users can still use the bot in any group (privacy mode permitting), and nobody else can.

**Grant only one group's members but not another's:** list only the trusted group's ID. Other groups stay closed.

---

## Turn the cookie fallback on, off, or refresh it

The fallback lets allowed users (and enabled-group members) retry login-required or audience-restricted posts with an Instagram session you exported. Public links are still tried first and never use the cookies.

### Check the current state

- `/status` shows `Logged-in fallback: enabled for N user(s)...` and `cookies: ready` or `cookies: not usable (reason)`; if the auth list is empty it shows `Logged-in fallback: disabled (TELEGRAM_AUTH_USER_IDS is empty)`.
- Startup line shows `with logged-in Instagram access`, `open group chat(s)`, and `cookies configured` / `not configured`.

### Turn it on

1. In a browser logged in to Instagram, export cookies for **instagram.com only** as a Netscape `cookies.txt` (a cookie-export extension). Do this only on your own computer.
2. Save it outside the project, for example `C:\Users\<you>\.insta-telegram-bot\instagram_cookies.txt`. Forward slashes in `.env` are easiest on Windows.
3. In `.env` set:
   ```dotenv
   INSTAGRAM_COOKIES_FILE=C:/Users/<you>/.insta-telegram-bot/instagram_cookies.txt
   ```
4. Make sure at least one allowed ID is in `TELEGRAM_AUTH_USER_IDS` — for group-only use, any one allowed ID is enough; an empty list disables the fallback everywhere.
5. Restart and confirm `/status`.

The file must be under 5 MB and contain a Netscape-format `sessionid` cookie for `instagram.com` (or a subdomain such as `www.instagram.com`).

### Refresh expired cookies

Replace the file contents with a fresh export at the same path. **No restart needed** — the bot reads the file per link and validates it each time. The original export is never modified (the bot gives yt-dlp a disposable copy). Run `/status` to confirm `cookies: ready`.

### Change the cookie file path

Edit `INSTAGRAM_COOKIES_FILE` in `.env`, then restart.

### Turn it off everywhere

- **Quick way:** empty `TELEGRAM_AUTH_USER_IDS=` and restart. Fallback is off for private users and for every group. Cookies can stay configured.
- **Full removal:** also clear `INSTAGRAM_COOKIES_FILE=` (or remove the line), optionally delete the cookies file from disk, then restart. Delete any OTHER copies yourself (browser downloads folder, backups).

### Revoke a leaked session

A `cookies.txt` is a bearer credential: anyone holding it can act as that Instagram account. If it leaks (or an exported machine is lost):

1. Log out that session from Instagram (Settings → Security/Login activity, or change the password) so the old cookies stop working.
2. Export fresh cookies, replace the file, and check `/status`.
3. If the bot token may also have leaked, see the next section.

### First aid when cookie downloads fail

- Replace the cookies with a fresh export (session may have expired).
- Make sure the account can actually see the post in a browser.
- Update yt-dlp (`.\.venv\Scripts\python.exe -m pip install --upgrade yt-dlp`) and restart the bot; Instagram changes often need a newer yt-dlp.
- If the post is from a private account the logged-in account does not follow, or the account is checkpointed, cookies cannot help.

---

## Revoke or replace the bot token

1. In [@BotFather](https://t.me/BotFather): `/revoke` → choose your bot → get the new token (this immediately invalidates the old token).
2. Put the new token in `.env` as `TELEGRAM_BOT_TOKEN=...`.
3. Restart the bot. Any other copy still running with the old token starts failing with Telegram errors — stop it. Only the restarted bot polls successfully.

Never paste the token in chat, issues, or logs. Logging redacts it, but avoid sharing logs anyway.

---

## Upload limit and ffmpeg

- `MAX_UPLOAD_MB` (1–2000, default 50) caps each video. The official Telegram Bot API accepts about 50 MB; the bot compresses videos with `ffmpeg` to fit. Larger limits only work with a self-hosted local Bot API server (`TELEGRAM_API_BASE_URL`, `TELEGRAM_API_FILE_BASE_URL`).
- To change the limit: edit `MAX_UPLOAD_MB` in `.env`, restart, check the startup line's `upload limit`.
- To check ffmpeg:
  ```powershell
  ffmpeg -version
  ```
  If missing: `winget install --id Gyan.FFmpeg --exact` (the bot also searches the default WinGet package folder). After installing, restart the bot so it finds it.
- Public downloads are cached for 30 minutes under `<temp>\insta-telegram-cache` (capped at 200 MB; oldest evicted first). Logged-in downloads are never cached. To clear the cache, stop the bot and delete `%TEMP%\insta-telegram-cache` (or just restart: stale temp folders from a crash are cleaned up on start).

---

## Logs: where they are and how to read them

| File | Contents |
| --- | --- |
| `logs\bot-YYYYMMDD.log` | Bot output: startup line, links and timings, failures, errors from handlers |
| `logs\wrapper-YYYYMMDD.log` | Supervisor events: start, exit code, restart delay, duplicate-instance refusal |

- Files are kept for 14 days and are created per day. Logs are in the project folder, ignored by Git.
- Follow live: `Get-Content .\logs\bot-*.log -Tail 50 -Wait`.
- Look at the day's file directly: `Get-Content ("logs\bot-" + (Get-Date -Format yyyyMMdd) + ".log") -Tail 100`.
- Useful lines to search for: `Bot starting:`, `Application started`, `Link handled in`, `Link failed for user`.
- Failed links log the URL, user ID, chat ID, error type, and the raw yt-dlp detail locally; the Telegram reply stays short. Check that raw detail before assuming a permissions problem.
- Network blips (`getaddrinfo failed`, `ReadError`) while the internet drops are logged and harmless; the bot keeps running and retries polling itself.
- Never paste logs containing anything you consider private; the bot token and cookie values are redacted, but user IDs, chat IDs, and links are not.

---

## Update the bot or yt-dlp

**Update yt-dlp** (most common fix when Instagram starts rejecting downloads):

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade yt-dlp
```

Then restart the bot and confirm the new version in the startup line or `/status`. The bot loads yt-dlp at start, so a restart is required after upgrading.

**Update the bot code** (from the project folder with your `.env` untouched):

```powershell
git pull
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest
Stop-ScheduledTask -TaskName InstaToTelegramBot; Start-ScheduledTask -TaskName InstaToTelegramBot
```

If you pulled changes that added `.env` variables, compare with `.env.example` and add them to `.env`. Tests use no network and no real credentials and should pass before you restart.

**Update Python packages in general:** re-run `pip install -r requirements.txt`. Dependencies are pinned; do not upgrade haphazardly.

---

## Backup, restore, and move to another PC

**What to back up** (keep it private, never in Git or chat):

1. `.env` — bot config (contains the bot token).
2. The cookies file named in `INSTAGRAM_COOKIES_FILE`.

Nothing else is essential: the code comes from Git, and `.venv`, `logs`, and the cache can be recreated.

**Restore on the same PC:**

1. Put `.env` back in the project folder.
2. Put the cookies file back at the same path (or update `INSTAGRAM_COOKIES_FILE`).
3. Reinstall dependencies if needed, restart the bot, check the startup line and `/status`.

**Move to another Windows PC:**

1. Install Python 3.11+ and Git.
2. Clone the repo:
   ```powershell
   git clone https://github.com/adnanqamardev-source/insta-to-telegram-bot.git
   cd insta-to-telegram-bot
   ```
3. Create the virtual environment and install:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
4. Copy `.env` and the cookies file from the backup.
5. Install ffmpeg if the bot needs compression: `winget install --id Gyan.FFmpeg --exact`.
6. On the **old** PC, stop its bot first (`Stop-ScheduledTask -TaskName InstaToTelegramBot`, then `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\uninstall-autostart.ps1`) so two copies never poll the same token.
7. On the new PC, install autostart:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1
   ```
8. Check the startup line and `/status`, then send a test link.

If the cookie file cannot be copied safely, export fresh cookies on the new PC instead.

---

## Uninstall completely

1. Stop the bot and remove autostart:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\uninstall-autostart.ps1
   ```
2. Optional cleanup:
   - Revoke the token in @BotFather (`/revoke`), or delete the bot entirely (`/deletebot`).
   - Log out the Instagram session used for the cookies, then delete the cookies file.
   - Delete the project folder and `%TEMP%\insta-telegram-cache`.
3. If you enabled a group, no further action is needed; the group simply stops getting replies.

---

## Common mistakes that stop the bot from starting

The bot exits with a specific `Configuration error: ...` or `Startup error: ...` in `logs\bot-YYYYMMDD.log` and exits with code 1; the supervisor retries every few minutes, so fix `.env` and restart (or wait for the retry).

| Mistake | Fix |
| --- | --- |
| ID removed from `TELEGRAM_ALLOWED_USER_IDS` but left in `TELEGRAM_AUTH_USER_IDS` | Remove it from `TELEGRAM_AUTH_USER_IDS` too. Auth IDs must be a subset of allowed IDs. |
| User ID has a `+`, `@`, spaces, or letters | Use only digits, comma-separated, e.g. `111111111,222222222`. |
| Group ID without the minus sign or as a positive number | Group IDs are negative, e.g. `-1001234567890`. |
| Group ID put in `TELEGRAM_ALLOWED_USER_IDS` | Group IDs go in `TELEGRAM_ALLOWED_GROUP_IDS` only. |
| `MAX_UPLOAD_MB` not a whole number, or outside 1–2000 | Use an integer in range. |
| `INSTAGRAM_COOKIES_FILE` points at a missing file, or the wrong path | Fix the path (forward slashes are safest); check with `/status` after restart. |
| `TELEGRAM_ALLOWED_USER_IDS` is empty | It is required; add at least your own ID. |
| Bot token missing or has quotes/spaces | Copy the full token from @BotFather into `.env` with no quotes. |
| Edited `.env` but did not restart | Restart the task; existing environment variables are read at start. |
| Second copy running (`Conflict` errors, random stops) | Stop the manual copy (`Ctrl+C` in its terminal, or stop its process) and keep only one. |
| Bot silent in a group | Disable privacy mode in @BotFather (`/setprivacy` → Disable) or make the bot a group admin, or mention/reply to the bot in the message. |
| Bot replies with a group chat ID instead of the video | Add that group ID to `TELEGRAM_ALLOWED_GROUP_IDS` and restart. |
| `This post needs an Instagram login, and your Telegram account only has public-download access...` | The sender needs `TELEGRAM_AUTH_USER_IDS` (and cookies configured), or enable the group so its members share the fallback. |
| Bot replies `Logged-in Instagram access isn't ready: ...` | Check the cookie file path and that it is a fresh Instagram-only `cookies.txt` with `sessionid`. |
| `Instagram still requires a login after using the saved cookies...` | Cookies expired or that account cannot see the post. Export fresh cookies; check the post in a browser. |
| `Send at most 5 links at a time.` | Split into batches of up to 5 links per message. |
| `You already have N link(s) in progress, and the limit is 5` | Wait for one to finish, then resend. |
| Connection errors in the log | Internet/DNS blip; the bot keeps running and polling resumes. If it never recovers, restart the task. |

---

## Safety rules

- **One copy per token.** Never run a manual `python -m app` while the task is running.
- **Cookies are a password.** Keep the file outside the project, never paste it in chat, never enable a group with people you do not trust with that Instagram session. To revoke, log out the session / change the password, then export fresh cookies.
- **Token is a password.** If it leaks, `/revoke` in @BotFather and update `.env`.
- **Secrets stay out of Git.** `.env`, `.venv\`, `logs\`, and cookie files are ignored; do not remove those rules or force-add them.
- **Only download what you may save and share.** Automation can trigger Instagram checkpoints; use your own account at your own risk.
- **Changes need a restart except cookie refresh.** After editing `.env`, `Stop-ScheduledTask` then `Start-ScheduledTask` and check the startup line + `/status`.

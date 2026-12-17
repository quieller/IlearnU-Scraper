# iLearnU Task Bot

A Windows-first Python bot that signs in to iLearnU, scans subjects for new tasks and announcements, and posts notifications to a Discord channel.

> Use this project only with an iLearnU account you are authorized to access. Respect iLearnU and Discord terms of service.

## Features

- Automated iLearnU task and announcement checks
- Discord notifications with subject, professor, deadline, and links
- Discord slash commands: `/check`, `/tasks`, `/status`, and `/ilearnu`
- Configurable polling interval
- Cached task state and optional Windows login auto-start
- Browser login setup through Playwright

## Prerequisites

- Windows 10 or 11
- Python 3.11 or newer
- A Discord application and bot
- An iLearnU account

## Quick Start

1. Clone or download this repository.
2. Copy `.env.example` to `.env`.
3. Fill in `.env`:
   - `DISCORD_BOT_TOKEN`: Discord bot token
   - `TARGET_CHANNEL_ID`: numeric Discord channel ID
   - `ILEARNU_ID`: iLearnU student ID
   - `ILEARNU_PASS`: iLearnU password
   - `CHECK_INTERVAL_MINUTES`: check frequency in minutes
4. Install dependencies:

   ```powershell
   py -3 -m pip install -r requirements.txt
   py -3 -m playwright install chromium
   ```

5. Start the bot:

   ```powershell
   py -3 bot.py
   ```

On Windows, `start.bat` also performs setup and dependency installation.

## Discord Setup

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications).
2. Add a bot and copy its token.
3. Enable the required bot permissions and invite it to your server.
4. Recommended permissions:
   - View Channels
   - Send Messages
   - Embed Links
   - Mention Everyone (only if `@everyone` notifications are desired)
5. Turn on the **Server Members Intent** only if the bot requires it.
6. Enable Discord Developer Mode, right-click the destination channel, and copy its ID.

Slash commands are synchronized when the bot starts.

## Configuration

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DISCORD_BOT_TOKEN` | Yes | None | Discord bot token |
| `TARGET_CHANNEL_ID` | Yes | None | Channel receiving notifications |
| `ILEARNU_ID` | Yes | None | iLearnU student ID |
| `ILEARNU_PASS` | Yes | None | iLearnU password |
| `ILEARNU_BASE_URL` | No | `https://www.ilearnu.lu.edu.ph` | iLearnU website base URL |
| `CHECK_INTERVAL_MINUTES` | No | `15` | Minimum polling interval |
| `HEADLESS` | No | `true` | Run Chromium without a visible window |

Keep `.env` private. Never commit tokens, passwords, browser data, or generated task caches.

## Windows Auto-Start

```powershell
py -3 startup.py install
py -3 startup.py restart
py -3 startup.py stop
py -3 startup.py remove
```

The legacy `.bat` helpers are also available:

- `enable_autostart.bat`
- `disable_autostart.bat`

Auto-start is registered for the current Windows user only.

## Generated Files

The bot may create these local files. They are excluded by `.gitignore` and should not be published:

- `.env`
- `seen_tasks.json`
- `latest_tasks.json`
- `professors.json`
- `schedule.json`
- `login_debug.png`
- `login_debug.html`
- `bot.log`

## Security and Privacy

- Credentials are read only from `.env` and are not written to source files.
- The `@everyone` mention can be removed if the Discord server does not allow broad mentions.
- A public release should not include account IDs, personal schedules, professor information, task data, screenshots, HTML snapshots, or logs.
- Rotate a Discord bot token immediately if it has been exposed.

## Troubleshooting

- **Missing credentials:** verify `.env` exists and all required values are filled.
- **Discord command not visible:** wait for command synchronization, then re-invite or restart Discord.
- **Browser login fails:** set `HEADLESS=false` to inspect the login page and confirm credentials.
- **Target channel missing:** copy the channel ID and set `TARGET_CHANNEL_ID` in `.env`.
- **Chromium missing:** run `py -3 -m playwright install chromium`.

## Project Files

- `bot.py` — Discord bot and scheduled checks
- `scraper.py` — Playwright iLearnU scraper
- `startup.py` — Windows auto-start management
- `ilearnu_task_bot_config_generator.html` — browser-based `.env` configuration helper

import asyncio
from datetime import datetime
import os
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

from scraper import (
    FriendlyError,
    load_cached_tasks,
    load_seen_ids,
    save_seen_ids,
    scrape_tasks,
)

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

DISCORD_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
TARGET_CHANNEL_ID = int(os.getenv("TARGET_CHANNEL_ID") or "0")
CHECK_INTERVAL_MINUTES = max(1, int(os.getenv("CHECK_INTERVAL_MINUTES") or "15"))

if not DISCORD_TOKEN or "your_" in DISCORD_TOKEN:
    raise SystemExit(
        "Missing Discord Bot Token! Open .env and set DISCORD_BOT_TOKEN to your bot token."
    )

scrape_lock = asyncio.Lock()
last_check_status = "Waiting for first check..."


def truncate(text: str, limit: int) -> str:
    text = text.strip()
    return text[: limit - 3].rstrip() + "..." if len(text) > limit else text


def _format_description_with_links(task: dict) -> str:
    desc = (task.get("description") or "None").strip()
    links = task.get("links") or []
    if links and "Links:" not in desc:
        extra_links = [u for u in links[:10] if u not in desc]
        if extra_links:
            desc = f"{desc}\n\nLinks:\n" + "\n".join(extra_links)
    return truncate(desc, 4096)


def build_task_embed(task: dict) -> discord.Embed:
    item_type = (task.get("type") or "task").lower()
    prefix = "[New Announcement]" if item_type == "announcement" else "[New Task]"
    title_raw = (task.get("task_name") or "Untitled").strip()
    if title_raw.lower().startswith(("[new task]", "[new announcement]")):
        embed_title = title_raw
    else:
        embed_title = f"{prefix} {title_raw}"

    embed = discord.Embed(
        title=truncate(embed_title, 256),
        description=_format_description_with_links(task),
        color=discord.Color.gold(),
    )
    if task.get("url"):
        embed.url = task["url"]

    subject_val = task.get("subject") or "N/A"
    prof_val = (task.get("professor") or "").strip()
    uploaded_val = task.get("date_uploaded") or "N/A"
    deadline_val = task.get("deadline") or "None"

    embed.add_field(name="Subject", value=truncate(subject_val, 1024), inline=True)
    if prof_val:
        embed.add_field(name="Professor", value=truncate(prof_val, 1024), inline=True)
    embed.add_field(name="Date Uploaded", value=truncate(uploaded_val, 1024), inline=True)
    embed.add_field(name="Deadline", value=truncate(deadline_val, 1024), inline=False)

    embed.set_footer(text="2B • iLearnU Subject Monitor")
    return embed


async def post_new_tasks(channel: discord.abc.Messageable, tasks_to_send: list[dict]) -> None:
    for t in tasks_to_send:
        await channel.send(
            content="@everyone",
            embed=build_task_embed(t),
            allowed_mentions=discord.AllowedMentions(everyone=True),
        )


async def run_check(channel: discord.abc.Messageable | None = None) -> tuple[int, int] | None:
    """Returns (new_count, total_count), or raises FriendlyError on setup/login issues."""
    global last_check_status

    if scrape_lock.locked():
        return None

    async with scrape_lock:
        seen_ids = load_seen_ids()
        try:
            current_tasks = await scrape_tasks(persist_cache=True)
        except FriendlyError as exc:
            last_check_status = f"Error: {exc}"
            raise
        except Exception as exc:
            last_check_status = f"Error checking iLearnU ({type(exc).__name__})"
            print(f"[scraper] {exc}")
            raise FriendlyError(
                "Could not finish checking iLearnU right now. It will try again automatically."
            )

        new_tasks = [t for t in current_tasks if t["id"] not in seen_ids]
        now_str = datetime.now().strftime("%I:%M %p")

        if not new_tasks:
            last_check_status = f"OK at {now_str} — No new tasks ({len(current_tasks)} total)"
            return 0, len(current_tasks)

        dest = channel
        if dest is None and TARGET_CHANNEL_ID:
            dest = bot.get_channel(TARGET_CHANNEL_ID) or await bot.fetch_channel(TARGET_CHANNEL_ID)

        if dest is not None:
            await post_new_tasks(dest, new_tasks)
            save_seen_ids(seen_ids | {t["id"] for t in current_tasks})
            last_check_status = f"OK at {now_str} — Sent {len(new_tasks)} new task(s)"
        else:
            last_check_status = f"Warning at {now_str} — Set TARGET_CHANNEL_ID in .env to post tasks"

        return len(new_tasks), len(current_tasks)


class ScraperBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self) -> None:
        await self.tree.sync()


bot = ScraperBot()


@bot.tree.command(name="check", description="Check iLearnU right now for new tasks")
async def check_slash(interaction: discord.Interaction) -> None:
    if scrape_lock.locked():
        await interaction.response.send_message(
            "I am already checking iLearnU right now. Give me a moment!",
            ephemeral=True,
        )
        return

    await interaction.response.defer(thinking=True)
    target = None
    if TARGET_CHANNEL_ID:
        target = bot.get_channel(TARGET_CHANNEL_ID) or await bot.fetch_channel(TARGET_CHANNEL_ID)

    try:
        result = await run_check(target or interaction.channel)
    except FriendlyError as exc:
        await interaction.followup.send(f"Could not check iLearnU: {exc}")
        return

    if result is None:
        await interaction.followup.send("A check is already in progress.")
        return

    new_count, total = result
    if new_count == 0:
        await interaction.followup.send(f"All caught up! No new tasks found ({total} task(s) on iLearnU).")
    else:
        await interaction.followup.send(f"Found and posted **{new_count}** new task(s)!")


@bot.tree.command(name="tasks", description="Show the latest tasks saved from iLearnU")
async def tasks_slash(interaction: discord.Interaction) -> None:
    cached = load_cached_tasks()
    if not cached:
        await interaction.response.send_message(
            "No tasks saved yet. Run `/check` first to scan iLearnU.",
            ephemeral=True,
        )
        return

    lines = []
    for t in cached[:10]:
        title = truncate(t.get("task_name", "Untitled"), 60)
        subj = truncate(t.get("subject", "N/A"), 30)
        due = truncate(t.get("deadline", "None"), 40)
        lines.append(f"• **{title}** — *{subj}* (Deadline: {due})")

    await interaction.response.send_message(
        "**Latest Saved Tasks:**\n" + "\n".join(lines),
        ephemeral=True,
    )


@bot.tree.command(name="status", description="Check if the bot is running properly")
async def status_slash(interaction: discord.Interaction) -> None:
    cached_count = len(load_cached_tasks())
    await interaction.response.send_message(
        f"**Bot Status:** Online\n"
        f"**Auto-check interval:** Every {CHECK_INTERVAL_MINUTES} minute(s)\n"
        f"**Saved tasks:** {cached_count}\n"
        f"**Last check:** {last_check_status}",
        ephemeral=True,
    )


@bot.tree.command(name="ilearnu", description="Command the bot to check iLearnU or view saved tasks")
@app_commands.choices(
    action=[
        app_commands.Choice(name="Check iLearnU Now", value="check"),
        app_commands.Choice(name="View Saved Tasks", value="tasks"),
        app_commands.Choice(name="Check Bot Status", value="status"),
    ]
)
async def ilearnu_slash(interaction: discord.Interaction, action: app_commands.Choice[str]) -> None:
    if action.value == "check":
        await check_slash.callback(interaction)
    elif action.value == "tasks":
        await tasks_slash.callback(interaction)
    elif action.value == "status":
        await status_slash.callback(interaction)


@tasks.loop(minutes=CHECK_INTERVAL_MINUTES)
async def periodic_check() -> None:
    try:
        await run_check()
    except FriendlyError as exc:
        print(f"[bot] {exc}")


@periodic_check.before_loop
async def before_periodic_check() -> None:
    await bot.wait_until_ready()


@bot.event
async def on_ready() -> None:
    print(f"Bot is online as {bot.user}! Checking iLearnU every {CHECK_INTERVAL_MINUTES} minute(s).")
    if not periodic_check.is_running():
        periodic_check.start()


if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)

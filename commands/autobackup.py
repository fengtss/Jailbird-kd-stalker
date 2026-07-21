"""
Background tasks:

1. Database snapshots
2. Leaderboard webhook (edit in place)
3. Status panel heartbeat (every 1 minute)
4. Health check every 10 minutes → backup + auto-restart if unhealthy
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
import discord
from discord.ext import commands, tasks

import config
from backup import create_backup, latest_backup_time
from utils import build_scheduled_leaderboard_embed, update_status, mark_started
from utils.status import get_mode

log = logging.getLogger(__name__)

_MSG_STATE_FILE = config.DATABASE_PATH.parent / "leaderboard_msg.json"

# Event-loop lag above this (seconds) counts as "slow"
_LAG_THRESHOLD = 2.5
# How many consecutive failed health checks before restart
_FAIL_LIMIT = 2


def _load_msg_id() -> int | None:
    try:
        data = json.loads(_MSG_STATE_FILE.read_text(encoding="utf-8"))
        return int(data["message_id"])
    except Exception:
        return None


def _save_msg_id(message_id: int) -> None:
    try:
        _MSG_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _MSG_STATE_FILE.write_text(
            json.dumps({"message_id": message_id}, indent=2),
            encoding="utf-8",
        )
    except Exception:
        log.exception("Could not save leaderboard message ID")


class AutoBackupCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._last_full_refresh: datetime | None = None
        self._health_fails = 0

    async def cog_load(self) -> None:
        if config.BACKUP_INTERVAL_HOURS <= 0:
            log.info("Automatic backups disabled.")
        else:
            self._backup_loop.change_interval(hours=config.BACKUP_INTERVAL_HOURS)
            self._backup_loop.start()

        if not config.LEADERBOARD_WEBHOOK_URL:
            log.info("Leaderboard webhook not set — skipping.")
        else:
            hours = max(1 / 60, config.LEADERBOARD_INTERVAL_HOURS)
            self._leaderboard_loop.change_interval(hours=hours)
            self._leaderboard_loop.start()
            self._watchdog_loop.start()
            log.info(
                "Leaderboard enabled (stats every %.0f min, delete-check every 30s).",
                hours * 60,
            )

        # Always start status + health loops (status no-ops if webhook unset)
        self._status_loop.start()
        self._health_loop.start()
        log.info("Status heartbeat every 1 min · health check every 10 min.")

    async def cog_unload(self) -> None:
        self._backup_loop.cancel()
        self._leaderboard_loop.cancel()
        self._watchdog_loop.cancel()
        self._status_loop.cancel()
        self._health_loop.cancel()

    # ------------------------------------------------------------------
    # Database backup
    # ------------------------------------------------------------------

    @tasks.loop(hours=24)
    async def _backup_loop(self) -> None:
        if self._backup_loop.current_loop == 0 and self._recently_backed_up():
            return
        await self._run_backup()

    def _recently_backed_up(self) -> bool:
        latest = latest_backup_time(config.BACKUP_DIR, config.DATABASE_PATH.stem)
        if latest is None:
            return False
        age = datetime.now(timezone.utc) - latest
        if age >= timedelta(hours=config.BACKUP_INTERVAL_HOURS):
            return False
        log.info(
            "Skipping startup backup — last one is %.1fh old.",
            age.total_seconds() / 3600,
        )
        return True

    async def _run_backup(self) -> bool:
        """Take a snapshot. Returns True on success."""
        try:
            dest, pruned = await asyncio.to_thread(
                create_backup,
                config.DATABASE_PATH,
                config.BACKUP_DIR,
                config.BACKUP_KEEP,
            )
        except FileNotFoundError:
            log.info("No database yet — skipping backup.")
            return False
        except Exception:
            log.exception("Backup failed")
            return False
        else:
            log.info(
                "Backed up to %s (%.0f KB)%s",
                dest,
                dest.stat().st_size / 1024,
                f", pruned {len(pruned)} old" if pruned else "",
            )
            return True

    @_backup_loop.before_loop
    async def _before_backup(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------
    # Leaderboard
    # ------------------------------------------------------------------

    @tasks.loop(hours=0.5)
    async def _leaderboard_loop(self) -> None:
        await self._update_leaderboard(force_new_stats=True)

    @_leaderboard_loop.before_loop
    async def _before_leaderboard(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(4)

    @tasks.loop(seconds=30)
    async def _watchdog_loop(self) -> None:
        await self._update_leaderboard(force_new_stats=False)

    @_watchdog_loop.before_loop
    async def _before_watchdog(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(10)

    async def _update_leaderboard(self, *, force_new_stats: bool) -> None:
        if not config.LEADERBOARD_WEBHOOK_URL:
            return

        msg_id = _load_msg_id()

        if msg_id is not None and not force_new_stats:
            try:
                async with aiohttp.ClientSession() as session:
                    webhook = discord.Webhook.from_url(
                        config.LEADERBOARD_WEBHOOK_URL, session=session
                    )
                    await webhook.fetch_message(msg_id)
                return
            except discord.NotFound:
                log.info("Leaderboard message deleted — reposting.")
            except Exception:
                return

        try:
            page = await self.bot.db.grouped_leaderboard(limit=10, min_matches=1)
            embed = build_scheduled_leaderboard_embed(page)

            async with aiohttp.ClientSession() as session:
                webhook = discord.Webhook.from_url(
                    config.LEADERBOARD_WEBHOOK_URL, session=session
                )

                if msg_id is not None:
                    try:
                        await webhook.edit_message(msg_id, embed=embed)
                        self._last_full_refresh = datetime.now(timezone.utc)
                        log.info("Leaderboard updated (%d entries).", len(page.entries))
                        return
                    except discord.NotFound:
                        pass
                    except Exception:
                        log.exception("Edit failed — posting new message.")

                msg = await webhook.send(
                    embed=embed,
                    username="Jailbird KD Leaderboard",
                    avatar_url=self.bot.user.display_avatar.url if self.bot.user else None,
                    wait=True,
                )
                _save_msg_id(msg.id)
                self._last_full_refresh = datetime.now(timezone.utc)
                log.info(
                    "Posted new leaderboard (id=%s, %d entries).",
                    msg.id,
                    len(page.entries),
                )
        except Exception:
            log.exception("Leaderboard update failed")

    # ------------------------------------------------------------------
    # Status heartbeat — every 1 minute
    # ------------------------------------------------------------------

    @tasks.loop(minutes=1)
    async def _status_loop(self) -> None:
        mode = get_mode()
        if mode == "offline":
            mode = "online"
        await update_status(mode=mode, bot=self.bot)

    @_status_loop.before_loop
    async def _before_status(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(3)
        mark_started()
        mode = get_mode()
        if mode == "offline":
            mode = "online"
        await update_status(mode=mode, bot=self.bot)
        log.info("Status panel heartbeat started (every 1 min).")

    # ------------------------------------------------------------------
    # Health check — every 10 minutes
    # ------------------------------------------------------------------

    @tasks.loop(minutes=10)
    async def _health_loop(self) -> None:
        # Skip the very first tick right after startup
        if self._health_loop.current_loop == 0:
            return

        healthy = await self._check_health()
        if healthy:
            if self._health_fails:
                log.info("Health check recovered after %d failure(s).", self._health_fails)
            self._health_fails = 0
            return

        self._health_fails += 1
        log.warning(
            "Health check FAILED (%d/%d).",
            self._health_fails,
            _FAIL_LIMIT,
        )

        if self._health_fails < _FAIL_LIMIT:
            return  # give it one more chance

        log.error("Bot unhealthy — taking backup then auto-restarting.")
        # Always try a backup first (retry once if it fails)
        ok = await self._run_backup()
        if not ok:
            log.warning("First backup attempt failed — retrying once…")
            await asyncio.sleep(2)
            ok = await self._run_backup()
            if not ok:
                log.error("Backup failed twice — restarting anyway.")

        # Clean exit so run-bot.bat brings us back
        await asyncio.sleep(1)
        os._exit(0)

    async def _check_health(self) -> bool:
        """Return True if the bot looks healthy."""
        try:
            # 1) Discord connection
            if not self.bot.is_ready() or self.bot.is_closed():
                log.warning("Health: Discord not ready / closed.")
                return False

            # 2) Event-loop lag
            t0 = time.perf_counter()
            await asyncio.sleep(0)
            lag = time.perf_counter() - t0
            # Also measure a short callback delay
            t1 = time.perf_counter()
            fut: asyncio.Future[None] = self.bot.loop.create_future()

            def _done() -> None:
                if not fut.done():
                    fut.set_result(None)

            self.bot.loop.call_soon(_done)
            await asyncio.wait_for(fut, timeout=5)
            lag2 = time.perf_counter() - t1
            if lag2 > _LAG_THRESHOLD:
                log.warning("Health: event-loop lag %.2fs (threshold %.1fs).", lag2, _LAG_THRESHOLD)
                return False

            # 3) Database ping
            try:
                await asyncio.wait_for(self.bot.db.all_players(), timeout=8)
            except Exception:
                log.warning("Health: database query failed or timed out.")
                return False

            return True
        except Exception:
            log.exception("Health check raised")
            return False

    @_health_loop.before_loop
    async def _before_health(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(60)  # warm up before first real check


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AutoBackupCog(bot))

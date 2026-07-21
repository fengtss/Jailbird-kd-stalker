"""
/host — owner-only control of the bot process + status + safe git update.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import config
from utils import update_status, log_action
from utils.status import set_mode
from utils.updater import run_update

log = logging.getLogger(__name__)

_STATE_FILE = config.DATABASE_PATH.parent / "host_restart_msg.json"


def _is_owner(user: discord.abc.User) -> bool:
    allowed = getattr(config, "HOST_USER_IDS", set())
    return user.id in allowed


def _save_restart_msg(channel_id: int, message_id: int) -> None:
    try:
        _STATE_FILE.write_text(
            json.dumps({"channel_id": channel_id, "message_id": message_id}),
            encoding="utf-8",
        )
    except Exception:
        log.exception("Could not save restart message state")


def _load_and_clear_restart_msg() -> tuple[int, int] | None:
    try:
        data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
        _STATE_FILE.unlink(missing_ok=True)
        return int(data["channel_id"]), int(data["message_id"])
    except Exception:
        return None


class HostCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.bot.loop.create_task(self._update_restart_message())

    async def _update_restart_message(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(2)

        saved = _load_and_clear_restart_msg()
        if not saved:
            return

        channel_id, message_id = saved
        try:
            channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
            if not isinstance(channel, (discord.TextChannel, discord.Thread)):
                return
            msg = await channel.fetch_message(message_id)

            embed = discord.Embed(
                title="✅  Bot Restarted",
                description="The bot is back online and ready.",
                color=0x2ECC71,
            )
            embed.set_footer(text="Jailbird KD Stalker • Host Control")
            embed.timestamp = discord.utils.utcnow()
            await msg.edit(embed=embed)
            log.info("Updated restart message to 'Bot Restarted'")
        except Exception:
            log.exception("Could not update the restart message")

    async def _get_backup_fn(self):
        """Return the autobackup cog's _run_backup if available."""
        cog = self.bot.get_cog("AutoBackupCog")
        if cog is not None and hasattr(cog, "_run_backup"):
            return cog._run_backup

        async def _noop() -> bool:
            return False

        return _noop

    @app_commands.command(
        name="host",
        description="(Owner only) Restart, stop, maintenance, or update the bot.",
    )
    @app_commands.describe(action="What to do")
    @app_commands.choices(action=[
        app_commands.Choice(name="Restart the bot", value="restart"),
        app_commands.Choice(name="Stop the bot", value="stop"),
        app_commands.Choice(name="Set Maintenance mode", value="maintenance"),
        app_commands.Choice(name="Clear Maintenance (back Online)", value="online"),
        app_commands.Choice(name="Update from Git + restart", value="update"),
    ])
    async def host(
        self,
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
    ) -> None:
        try:
            await interaction.response.defer(ephemeral=False)
        except Exception:
            return

        if not _is_owner(interaction.user):
            await interaction.followup.send(
                "🔒 Only the bot host can use this command.",
                ephemeral=True,
            )
            return

        if action.value == "restart":
            embed = discord.Embed(
                title="♻️  Bot Restarting",
                description=(
                    f"**Requested by** {interaction.user.mention}\n\n"
                    "The bot is shutting down cleanly and will come back online "
                    "in a few seconds."
                ),
                color=0xF1C40F,
            )
            embed.set_footer(text="Jailbird KD Stalker • Host Control")
            embed.timestamp = discord.utils.utcnow()

            msg = await interaction.followup.send(embed=embed, wait=True)
            _save_restart_msg(msg.channel.id, msg.id)
            set_mode("online")
            log.warning("Host %s requested RESTART", interaction.user)
            await log_action(
                action="host_restart",
                moderator=interaction.user,
                target="Bot process",
                details="♻️ Host requested a **restart**",
            )

            async def _exit():
                await asyncio.sleep(1.5)
                os._exit(0)
            asyncio.create_task(_exit())
            return

        if action.value == "stop":
            embed = discord.Embed(
                title="🛑  Bot Stopping",
                description=(
                    f"**Requested by** {interaction.user.mention}\n\n"
                    "The bot is shutting down. It will stay offline until "
                    "started manually again."
                ),
                color=0xE74C3C,
            )
            embed.set_footer(text="Jailbird KD Stalker • Host Control")
            embed.timestamp = discord.utils.utcnow()

            await interaction.followup.send(embed=embed)
            log.warning("Host %s requested STOP", interaction.user)
            await log_action(
                action="host_stop",
                moderator=interaction.user,
                target="Bot process",
                details="🛑 Host requested a **stop**",
            )

            async def _exit():
                await update_status(mode="offline", bot=self.bot)
                await asyncio.sleep(1.0)
                os._exit(1)
            asyncio.create_task(_exit())
            return

        if action.value == "maintenance":
            await update_status(mode="maintenance", bot=self.bot)
            embed = discord.Embed(
                title="🟡  Maintenance Mode",
                description=(
                    f"**Set by** {interaction.user.mention}\n\n"
                    "Status panel is now **Under Maintenance**.\n"
                    "Commands and OCR are disabled until you clear it."
                ),
                color=0xFEE75C,
            )
            embed.set_footer(text="Jailbird KD Stalker • Host Control")
            embed.timestamp = discord.utils.utcnow()
            await interaction.followup.send(embed=embed)
            log.warning("Host %s set MAINTENANCE", interaction.user)
            await log_action(
                action="host_maintenance",
                moderator=interaction.user,
                target="Bot process",
                details="🟡 Host set **maintenance mode**",
            )
            return

        if action.value == "online":
            await update_status(mode="online", bot=self.bot)
            embed = discord.Embed(
                title="🟢  Back Online",
                description=(
                    f"**Cleared by** {interaction.user.mention}\n\n"
                    "Maintenance mode cleared. Status panel is **Online** again."
                ),
                color=0x57F287,
            )
            embed.set_footer(text="Jailbird KD Stalker • Host Control")
            embed.timestamp = discord.utils.utcnow()
            await interaction.followup.send(embed=embed)
            log.warning("Host %s cleared MAINTENANCE", interaction.user)
            await log_action(
                action="host_online",
                moderator=interaction.user,
                target="Bot process",
                details="🟢 Host cleared maintenance — bot **back online**",
            )
            return

        if action.value == "update":
            # Public progress embed
            progress = discord.Embed(
                title="📥  Updating…",
                description=(
                    f"**Requested by** {interaction.user.mention}\n\n"
                    "1. Setting maintenance mode\n"
                    "2. Backing up database\n"
                    "3. Pulling latest code\n"
                    "4. Restarting"
                ),
                color=0x5865F2,
            )
            progress.set_footer(text="Jailbird KD Stalker • Host Control")
            progress.timestamp = discord.utils.utcnow()
            msg = await interaction.followup.send(embed=progress, wait=True)

            await update_status(mode="maintenance", bot=self.bot)
            await log_action(
                action="host_maintenance",
                moderator=interaction.user,
                target="Bot process",
                details="📥 Host started **git update**",
            )

            backup_fn = await self._get_backup_fn()
            result = await run_update(do_backup=backup_fn)

            if not result.ok:
                # Stay in maintenance so they can fix, or they can clear it
                fail = discord.Embed(
                    title="❌  Update Failed",
                    description=(
                        f"**Requested by** {interaction.user.mention}\n\n"
                        f"{result.message}\n\n"
                        f"Backup: {'✅' if result.backup_ok else '❌'}\n"
                        "Maintenance mode is still **on**. "
                        "Clear it with `/host` when ready."
                    ),
                    color=0xE74C3C,
                )
                fail.set_footer(text="Jailbird KD Stalker • Host Control")
                fail.timestamp = discord.utils.utcnow()
                await msg.edit(embed=fail)
                await log_action(
                    action="host_stop",
                    moderator=interaction.user,
                    target="Bot process",
                    details=f"❌ Git update failed\n{result.message[:500]}",
                )
                return

            if not result.changed:
                set_mode("online")
                await update_status(mode="online", bot=self.bot)
                done = discord.Embed(
                    title="✅  Already Up to Date",
                    description=(
                        f"**Requested by** {interaction.user.mention}\n\n"
                        f"{result.message}\n\n"
                        f"Backup: {'✅' if result.backup_ok else '⚠️ skipped/failed'}\n"
                        "No restart needed."
                    ),
                    color=0x57F287,
                )
                done.set_footer(text="Jailbird KD Stalker • Host Control")
                done.timestamp = discord.utils.utcnow()
                await msg.edit(embed=done)
                return

            # Success — restart to load new code
            set_mode("online")
            ok = discord.Embed(
                title="♻️  Update Applied — Restarting",
                description=(
                    f"**Requested by** {interaction.user.mention}\n\n"
                    f"{result.message}\n\n"
                    f"Backup: {'✅' if result.backup_ok else '⚠️ skipped/failed'}\n"
                    "Restarting to load the new code…"
                ),
                color=0xF1C40F,
            )
            ok.set_footer(text="Jailbird KD Stalker • Host Control")
            ok.timestamp = discord.utils.utcnow()
            await msg.edit(embed=ok)
            _save_restart_msg(msg.channel.id, msg.id)
            await log_action(
                action="host_restart",
                moderator=interaction.user,
                target="Bot process",
                details="♻️ Git update applied — restarting",
            )

            async def _exit():
                await asyncio.sleep(2)
                os._exit(0)
            asyncio.create_task(_exit())
            return

        await interaction.followup.send("Unknown action.", ephemeral=True)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(HostCog(bot))

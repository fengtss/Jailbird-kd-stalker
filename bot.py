"""
Jailbird scrim bot — entry point.

Wires together configuration, the SQLite database, and the slash-command
extensions, then connects to Discord.

Run with:  python bot.py
"""

from __future__ import annotations

import logging
import sys
import warnings

# Quiet noisy PyTorch/EasyOCR deprecation spam in the console
warnings.filterwarnings("ignore", message=".*torch.quantize_per_tensor.*")
warnings.filterwarnings("ignore", category=UserWarning, module="torch")

import discord
from discord.ext import commands

import config
from commands import ALL_EXTENSIONS
from database import Database

# Python 3.10+ required; 3.12–3.14 recommended (fully tested on 3.14.x).
if sys.version_info < (3, 10):
    raise SystemExit(
        f"Python 3.10 or newer is required (you have {sys.version.split()[0]}). "
        "Python 3.14 is recommended."
    )

# --- Logging ----------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("jailbird")


class JailbirdBot(commands.Bot):
    """The scrim bot. Owns the shared Database instance."""

    def __init__(self) -> None:
        # Message Content is a PRIVILEGED intent, and it gates message
        # `attachments` (as well as content/embeds/components) for normal
        # channel messages. Since the bot reads screenshot attachments posted in
        # the scrim channel, this intent is REQUIRED — and must also be enabled
        # in the Discord Developer Portal (Bot -> Privileged Gateway Intents ->
        # Message Content Intent).
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        self.db: Database = Database(config.DATABASE_PATH)
        self._synced = False  # guard so we only sync once per process
        self.tree.interaction_check = self._maintenance_gate

    async def _maintenance_gate(self, interaction: discord.Interaction) -> bool:
        """Block all slash commands (except /host) while in maintenance mode."""
        try:
            from utils.status import get_mode
            mode = get_mode()
        except Exception:
            return True

        if mode != "maintenance":
            return True

        # Always allow /host so owners can clear maintenance
        cmd = interaction.command
        name = getattr(cmd, "qualified_name", None) or getattr(cmd, "name", None)
        if name == "host":
            return True

        embed = discord.Embed(
            title="🟡  Under Maintenance",
            description=(
                f"{interaction.user.mention} tried to use a command, but the bot "
                "is currently being updated.\n\n"
                "Please try again once maintenance is over."
            ),
            color=0xFEE75C,
        )
        embed.set_footer(text="Jailbird KD Stalker • Maintenance")
        embed.timestamp = discord.utils.utcnow()

        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(embed=embed)
            else:
                await interaction.followup.send(embed=embed)
        except Exception:
            pass
        return False

    async def setup_hook(self) -> None:
        """Called once before connecting: load extensions (+ sync if GUILD_ID)."""
        for extension in ALL_EXTENSIONS:
            try:
                await self.load_extension(extension)
                log.info("Loaded extension: %s", extension)
            except Exception:
                log.exception("Failed to load extension: %s", extension)

        # Warm OCR in the background so the first scoreboard is fast
        import asyncio
        async def _warmup_ocr():
            try:
                from ocr import engine
                await asyncio.to_thread(engine.warmup)
            except Exception:
                log.exception("OCR warmup failed (will load on first image)")
        asyncio.create_task(_warmup_ocr())

        # If a guild is explicitly configured, sync now for instant commands.
        # Otherwise we defer to on_ready, where we can auto-detect the guild
        # from the scrim channel (still instant, no config needed).
        if config.GUILD_ID is not None:
            guild = discord.Object(id=config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            self._synced = True
            log.info("Synced %d commands to guild %s", len(synced), config.GUILD_ID)
            await self._clear_stale_globals()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (id: %s)", self.user, self.user.id)  # type: ignore[union-attr]
        log.info("In %d server(s): %s", len(self.guilds),
                 ", ".join(g.name for g in self.guilds) or "(none)")

        # Friendly presence — include live match count when available
        try:
            stats = await self.db.count_stats()
            name = f"{stats['matches']} matches · scrim boards"
        except Exception:
            name = "scrim scoreboards"
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name=name,
            )
        )

        channel = self._check_scrim_channel()
        await self._sync_commands(channel)

    def _check_scrim_channel(self) -> discord.abc.GuildChannel | None:
        """Resolve the scrim channel and report visibility + permissions."""
        if config.SCRIM_CHANNEL_ID is None:
            log.warning("SCRIM_CHANNEL_ID is not set — the bot will NOT process "
                        "any screenshots. Set it in your .env file.")
            return None

        channel = self.get_channel(config.SCRIM_CHANNEL_ID)
        if channel is None:
            log.warning(
                "Cannot see channel id %s. Check that (1) the bot is invited to "
                "that server, and (2) it has the 'View Channel' permission there.",
                config.SCRIM_CHANNEL_ID,
            )
            return None

        log.info("Watching #%s in '%s'", getattr(channel, "name", "?"),
                 getattr(channel.guild, "name", "?"))

        # Verify the permissions the bot needs to actually do its job here.
        me = channel.guild.me
        perms = channel.permissions_for(me)
        needed = {
            "view_channel": perms.view_channel,
            "read_message_history": perms.read_message_history,
            "send_messages": perms.send_messages,
            "embed_links": perms.embed_links,
            "add_reactions": perms.add_reactions,
            "attach_files": perms.attach_files,
        }
        missing = [name for name, ok in needed.items() if not ok]
        if missing:
            log.warning("Missing permissions in that channel: %s. The bot may "
                        "fail to reply or react.", ", ".join(missing))
        return channel

    async def _sync_commands(
        self, channel: discord.abc.GuildChannel | None
    ) -> None:
        """Publish slash commands. Prefer a guild (instant) over global (slow)."""
        if self._synced:
            return

        # Target the guild that owns the scrim channel; fall back to the only
        # guild we're in; last resort is a global sync (can take up to an hour).
        target = None
        if channel is not None:
            target = channel.guild
        elif len(self.guilds) == 1:
            target = self.guilds[0]

        if target is not None:
            self.tree.copy_global_to(guild=target)
            synced = await self.tree.sync(guild=target)
            log.info("Synced %d slash commands to '%s' (available now)",
                     len(synced), target.name)
            await self._clear_stale_globals()
        else:
            # Last resort. Note this is how duplicates start: these global
            # registrations outlive the run, so if a guild sync happens later
            # (once SCRIM_CHANNEL_ID is set) every command would show twice
            # until _clear_stale_globals cleans up.
            synced = await self.tree.sync()
            log.warning("Couldn't identify a target guild, so synced %d "
                        "commands GLOBALLY (can take up to 1 hour to appear). "
                        "Set SCRIM_CHANNEL_ID or GUILD_ID in .env for an "
                        "instant, guild-scoped sync instead.", len(synced))
        self._synced = True

    async def _clear_stale_globals(self) -> None:
        """Delete global registrations left over from an earlier global sync.

        Global and guild commands are separate registrations and Discord shows
        BOTH, so a command registered in each appears twice in the picker. Once
        the commands are synced to a guild, the global copies are pure
        duplicates — drop them.
        """
        stale = await self.tree.fetch_commands()
        if not stale:
            return
        # copy_global_to has already run, so the guild keeps its own copies.
        self.tree.clear_commands(guild=None)
        await self.tree.sync()
        log.info("Removed %d duplicate global command(s): %s. Discord may take "
                 "up to an hour to stop showing them.",
                 len(stale), ", ".join(f"/{c.name}" for c in stale))

    async def close(self) -> None:
        """Ensure the database connection is closed on shutdown."""
        self.db.close()
        await super().close()

    async def on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: discord.app_commands.AppCommandError,
    ) -> None:
        """Friendly errors instead of silent failures."""
        from discord import app_commands as ac

        # Unwrap
        if isinstance(error, ac.CommandInvokeError) and error.__cause__:
            err = error.__cause__
        else:
            err = error

        if isinstance(error, ac.CommandOnCooldown):
            msg = f"⏳ Slow down — try again in **{error.retry_after:.0f}s**."
        elif isinstance(error, ac.MissingPermissions):
            msg = "🔒 You don't have permission to use that command."
        elif isinstance(error, ac.CheckFailure):
            # Maintenance gate already replied
            return
        elif isinstance(err, discord.NotFound) and getattr(err, "code", None) == 10062:
            # Unknown interaction — too late to reply
            log.warning("Interaction expired before reply")
            return
        else:
            log.exception("App command error in %s", getattr(interaction.command, "name", "?"))
            msg = "❌ Something went wrong running that command. Try again."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except Exception:
            pass


def main() -> None:
    config.validate()
    bot = JailbirdBot()
    try:
        bot.run(config.DISCORD_TOKEN, log_handler=None)  # logging configured above
    except discord.PrivilegedIntentsRequired:
        # Discord closes the gateway with code 4014 rather than downgrading the
        # connection, so this is fatal at startup — not a silent degradation.
        raise SystemExit(
            "\nDiscord rejected the connection: the Message Content intent is "
            "not enabled for this bot.\n\n"
            "This bot reads screenshot attachments, which Discord gates behind "
            "that privileged intent.\n"
            "Enable it here, then restart:\n"
            "  Developer Portal -> your app -> Bot -> Privileged Gateway "
            "Intents -> MESSAGE CONTENT INTENT\n"
            "  https://discord.com/developers/applications\n"
        ) from None
    except discord.LoginFailure:
        raise SystemExit(
            "\nDiscord rejected the token in .env (DISCORD_TOKEN).\n"
            "If it was recently reset, copy the new one from:\n"
            "  Developer Portal -> your app -> Bot -> Reset Token\n"
        ) from None


if __name__ == "__main__":
    main()

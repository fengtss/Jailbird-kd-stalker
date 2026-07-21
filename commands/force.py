"""
/force — record a scoreboard even though the bot called it a duplicate.

The moderator override for when duplicate detection is wrong. Two different
matches whose OCR happened to yield identical rows produce the same data hash —
likelier than it sounds when rows get dropped and only a few players are read —
and the bot would reject the second as already counted.

Everything else is identical to posting the screenshot in the scrim channel:
same OCR, same stat updates, same incomplete-row reporting. Only the duplicate
check is skipped.

Requires *Manage Server*. Use `/undo` if you force something by mistake.
"""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

import config
from submission_service import (
    SubmitStatus, is_image_attachment, process_image_submission,
)
from utils import build_match_embed, log_action

log = logging.getLogger(__name__)

_ERROR_MESSAGES = {
    SubmitStatus.NO_PLAYERS: (
        "I couldn't read any player rows from that image. Make sure the full "
        "scoreboard is visible, in focus, and not cropped."
    ),
    SubmitStatus.DECODE_ERROR: "That file couldn't be read as an image.",
    SubmitStatus.OCR_ERROR: (
        "Something went wrong while reading that screenshot. Try a "
        "higher-resolution image."
    ),
    SubmitStatus.DB_ERROR: "I read the scoreboard but couldn't save it.",
}


class ForceCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="force",
        description="(Mod) Record a scoreboard even if it looks like a duplicate.",
    )
    @app_commands.describe(
        image="The scoreboard screenshot to record.",
    )
    @app_commands.checks.has_permissions(manage_guild=True)
    async def force(
        self, interaction: discord.Interaction, image: discord.Attachment
    ) -> None:
        if not is_image_attachment(image):
            await interaction.response.send_message(
                f"❌ **{image.filename}** doesn't look like an image. "
                f"PNG, JPG, or WebP please.",
                ephemeral=True,
            )
            return
        if image.size > config.MAX_IMAGE_BYTES:
            await interaction.response.send_message(
                f"❌ That image is too large ({image.size / 1_048_576:.1f} MB). "
                f"Max is {config.MAX_IMAGE_BYTES // 1_048_576} MB.",
                ephemeral=True,
            )
            return

        # OCR is slow (seconds), and bursts queue behind a semaphore.
        await interaction.response.defer(thinking=True)

        try:
            image_bytes = await image.read()
        except discord.HTTPException:
            await interaction.followup.send(
                "❌ I couldn't download that attachment.", ephemeral=True
            )
            return

        result = await process_image_submission(
            self.bot.db, image_bytes, str(interaction.user.id), force=True
        )

        if result.status is not SubmitStatus.OK:
            await interaction.followup.send(
                f"❌ {_ERROR_MESSAGES.get(result.status, 'Failed to process that image.')}",
                ephemeral=True,
            )
            return

        embed = build_match_embed(
            result.entries, result.totals, interaction.user,
            submission_id=result.record.id, dropped=result.dropped,
        )

        if result.forced_over is not None:
            note = (f"⚠️ Forced through — this matched submission "
                    f"**#{result.forced_over}**, and was recorded anyway. If "
                    f"that was a mistake, `/undo` reverses it.")
        else:
            # Nothing to override: it wasn't a duplicate after all.
            note = ("ℹ️ This wasn't a duplicate, so no override was needed — "
                    "recorded normally.")
        await interaction.followup.send(content=note, embed=embed)

        await log_action(
            action="force",
            moderator=interaction.user,
            target=f"Submission #{result.record.id}",
            details=note,
            changes={"players": len(result.entries)},
        )

    @force.error
    async def force_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            msg = ("🔒 You need the **Manage Server** permission to force a "
                   "scoreboard through.")
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ForceCog(bot))

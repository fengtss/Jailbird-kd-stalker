"""
Scrim-channel listener — the primary way matches are recorded.

The bot watches ONLY the channel whose id is ``config.SCRIM_CHANNEL_ID``. For
every message posted there that contains an image attachment, it downloads the
image, runs OCR, updates the database, and replies with an embed showing each
player's kills/deaths *this match*, their updated cumulative kills/deaths, and
their new KDR.

Feedback:
    ✅  match recorded (with the results embed)
    ⚠️  match recorded, but some player rows couldn't be read — the embed
        names what was missed, and the recorded stats are incomplete
    ♻️  duplicate screenshot — stats left unchanged
    ❌  parsing/processing failed (with an error message)

Messages without an image, or in any other channel, are ignored.

IMPORTANT: message `attachments` are gated behind the privileged Message
Content intent. It must be enabled both in code (bot.py sets
``intents.message_content = True``) and in the Discord Developer Portal
(Bot -> Privileged Gateway Intents -> Message Content Intent). Without it,
``message.attachments`` arrives empty and nothing happens.
"""

from __future__ import annotations

import logging

import discord
from discord.ext import commands

import config
from submission_service import (
    SubmitStatus, is_image_attachment, process_image_submission,
)
from utils import build_match_embed

log = logging.getLogger(__name__)

# Human-readable error text per failure status.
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
    SubmitStatus.DB_ERROR: (
        "I read the scoreboard but couldn't save it to the database."
    ),
}


class EventsCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        # Only the configured scrim channel; ignore bots (incl. ourselves).
        if config.SCRIM_CHANNEL_ID is None or message.author.bot:
            return
        if message.channel.id != config.SCRIM_CHANNEL_ID:
            return

        # Pause OCR while maintenance mode is on
        try:
            from utils.status import get_mode
            if get_mode() == "maintenance":
                return
        except Exception:
            pass

        images = [a for a in message.attachments if is_image_attachment(a)]
        if not images:
            return  # ignore non-image messages

        for attachment in images:
            await self._handle_attachment(message, attachment)

    async def _handle_attachment(
        self, message: discord.Message, attachment: discord.Attachment
    ) -> None:
        # Reject oversized files with a clear error.
        if attachment.size > config.MAX_IMAGE_BYTES:
            await self._fail(
                message,
                f"That image is too large "
                f"({attachment.size / 1_048_576:.1f} MB). Max is "
                f"{config.MAX_IMAGE_BYTES // 1_048_576} MB.",
            )
            return

        try:
            image_bytes = await attachment.read()
        except discord.HTTPException:
            await self._fail(message, "I couldn't download that attachment.")
            return

        result = await process_image_submission(
            self.bot.db, image_bytes, str(message.author.id)
        )

        if result.status is SubmitStatus.OK:
            embed = build_match_embed(
                result.entries, result.totals, message.author,
                submission_id=result.record.id,
                dropped=result.dropped,
            )
            await message.reply(embed=embed, mention_author=False)
            # ⚠️ rather than ✅ when rows were lost, so an incomplete match is
            # obvious at a glance in the channel.
            await self._react(message, "⚠️" if result.dropped else "✅")
        elif result.status is SubmitStatus.DUPLICATE:
            await self._react(message, "♻️")
            await message.reply(
                f"♻️ This scoreboard was already recorded "
                f"(submission #{result.duplicate_id}). Stats weren't changed.\n"
                f"-# If this really is a new match, a moderator can override "
                f"with `/force`.",
                mention_author=False,
            )
        else:
            await self._fail(
                message,
                _ERROR_MESSAGES.get(result.status, "Failed to process that image."),
            )

    async def _react(self, message: discord.Message, emoji: str) -> None:
        try:
            await message.add_reaction(emoji)
        except discord.HTTPException:
            pass

    async def _fail(self, message: discord.Message, reason: str) -> None:
        """React ❌ and reply with the reason."""
        await self._react(message, "❌")
        try:
            await message.reply(f"❌ {reason}", mention_author=False)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EventsCog(bot))

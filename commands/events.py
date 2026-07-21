"""
Scrim-channel listener — the primary way matches are recorded.

The bot watches ONLY the channel whose id is ``config.SCRIM_CHANNEL_ID``. For
every message posted there that contains an image attachment, it downloads the
image, runs OCR, updates the database, and replies with an embed showing each
player's kills/deaths *this match*, their updated cumulative kills/deaths, and
their new KDR.

Feedback:
    ⏳  processing (replaced when done)
    ✅  match recorded (with the results embed)
    ⚠️  match recorded, but some player rows couldn't be read
    ♻️  duplicate screenshot — stats left unchanged
    ❌  parsing/processing failed (with an error message)

Messages without an image, or in any other channel, are ignored.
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
from utils.ratelimit import submission_limiter
from utils.suggest import maybe_post_split_suggestions

log = logging.getLogger(__name__)

_ERROR_MESSAGES = {
    SubmitStatus.NO_PLAYERS: (
        "I couldn't read any player rows from that image. Make sure the full "
        "scoreboard is visible, in focus, and not cropped."
    ),
    SubmitStatus.DECODE_ERROR: "That file couldn't be read as an image.",
    SubmitStatus.INVALID_IMAGE: (
        "That file doesn't look like a real image (PNG/JPEG/WebP)."
    ),
    SubmitStatus.RATE_LIMITED: (
        "You're submitting scoreboards too quickly. "
        "Please wait a minute and try again."
    ),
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
            return

        for attachment in images:
            await self._handle_attachment(message, attachment)

    async def _handle_attachment(
        self, message: discord.Message, attachment: discord.Attachment
    ) -> None:
        if attachment.size > config.MAX_IMAGE_BYTES:
            await self._fail(
                message,
                f"That image is too large "
                f"({attachment.size / 1_048_576:.1f} MB). Max is "
                f"{config.MAX_IMAGE_BYTES // 1_048_576} MB.",
            )
            return

        # Early rate-limit check (before download) for a fast reject
        uid = str(message.author.id)
        if not submission_limiter.allow(uid):
            wait = int(submission_limiter.retry_after(uid)) + 1
            await self._fail(
                message,
                f"You're submitting scoreboards too quickly. "
                f"Try again in ~{wait}s.",
            )
            return

        # Show we're working — replaced later with ✅ / ⚠️ / ♻️ / ❌
        await self._react(message, "⏳")

        try:
            image_bytes = await attachment.read()
        except discord.HTTPException:
            await self._clear_and_react(message, "⏳", "❌")
            await self._reply(message, "❌ I couldn't download that attachment.")
            return

        result = await process_image_submission(
            self.bot.db, image_bytes, uid
        )

        if result.status is SubmitStatus.OK:
            embed = build_match_embed(
                result.entries, result.totals, message.author,
                submission_id=result.record.id,
                dropped=result.dropped,
            )
            final = "⚠️" if result.dropped else "✅"
            await self._clear_and_react(message, "⏳", final)
            await self._reply(message, embed=embed)
            # Highlight standout performances
            try:
                await self._maybe_highlight(message.channel, result.entries or [])
            except Exception:
                log.exception("Highlight failed")
            # Suggest OCR splits for names on this board (staff can act)
            try:
                names = [e["username"] for e in (result.entries or [])]
                await maybe_post_split_suggestions(
                    channel=message.channel,
                    db=self.bot.db,
                    match_usernames=names,
                    submission_id=result.record.id if result.record else None,
                )
            except Exception:
                log.exception("Split suggestion failed")
        elif result.status is SubmitStatus.DUPLICATE:
            await self._clear_and_react(message, "⏳", "♻️")
            await self._reply(
                message,
                f"♻️ This scoreboard was already recorded "
                f"(submission #{result.duplicate_id}). Stats weren't changed.\n"
                f"-# If this really is a new match, a moderator can override "
                f"with `/force`.",
            )
        elif result.status is SubmitStatus.RATE_LIMITED:
            # Double-check path (service-level); already reacted ⏳
            wait = int(submission_limiter.retry_after(uid)) + 1
            await self._clear_and_react(message, "⏳", "❌")
            await self._reply(
                message,
                f"❌ You're submitting scoreboards too quickly. "
                f"Try again in ~{wait}s.",
            )
        else:
            await self._clear_and_react(message, "⏳", "❌")
            reason = _ERROR_MESSAGES.get(
                result.status, "Failed to process that image."
            )
            await self._reply(message, f"❌ {reason}")

    async def _react(self, message: discord.Message, emoji: str) -> None:
        try:
            await message.add_reaction(emoji)
        except discord.HTTPException:
            pass

    async def _clear_and_react(
        self, message: discord.Message, old: str, new: str
    ) -> None:
        try:
            await message.remove_reaction(old, self.bot.user)
        except (discord.HTTPException, AttributeError):
            pass
        await self._react(message, new)

    async def _reply(
        self,
        message: discord.Message,
        content: str | None = None,
        *,
        embed: discord.Embed | None = None,
    ) -> None:
        try:
            await message.reply(
                content=content, embed=embed, mention_author=False
            )
        except discord.HTTPException:
            pass

    async def _fail(self, message: discord.Message, reason: str) -> None:
        await self._react(message, "❌")
        await self._reply(message, f"❌ {reason}")


    async def _maybe_highlight(
        self, channel: discord.abc.Messageable, entries: list[dict]
    ) -> None:
        """Post a short highlight if someone had a standout match."""
        from database import compute_kdr
        from utils import theme

        if not entries:
            return

        best = max(
            entries,
            key=lambda e: (int(e.get("kills", 0)), -int(e.get("deaths", 0))),
        )
        k, d = int(best["kills"]), int(best["deaths"])
        kdr = compute_kdr(k, d)

        # Thresholds: high kill game or absurd KDR with enough kills
        if k < 15 and not (k >= 10 and kdr >= 5.0):
            return

        name = best["username"]
        embed = discord.Embed(
            title="🔥  Top Play",
            description=(
                f"**{name}** just dropped a heat check\n"
                f"`{k}` kills  ·  `{d}` deaths  ·  **{kdr:.2f}** KDR"
            ),
            color=theme.GOLD,
        )
        theme.stamp(embed, text="This match")
        await channel.send(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(EventsCog(bot))

"""
/match <id> — look up a past scoreboard submission.
"""

from __future__ import annotations

from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from database import compute_kdr


class MatchCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="match",
        description="Look up a recorded scoreboard by submission ID.",
    )
    @app_commands.describe(submission_id="The submission number (e.g. from a match embed)")
    async def match(
        self,
        interaction: discord.Interaction,
        submission_id: app_commands.Range[int, 1, 2_000_000_000],
    ) -> None:
        await interaction.response.defer(ephemeral=False)
        record = await self.bot.db.get_submission(int(submission_id))

        if record is None:
            await interaction.followup.send(
                f"❌ No submission **#{submission_id}** found.",
                ephemeral=True,
            )
            return

        # Sort by kills for a readable board
        entries = sorted(
            record.entries,
            key=lambda e: (-int(e.get("kills", 0)), int(e.get("deaths", 0))),
        )

        lines: list[str] = []
        total_k = total_d = 0
        for e in entries:
            k, d = int(e["kills"]), int(e["deaths"])
            total_k += k
            total_d += d
            lines.append(
                f"**{e['username']}** — `{k}`K / `{d}`D · `{compute_kdr(k, d):.2f}`"
            )

        body = "\n".join(lines)
        if len(body) > 3800:
            body = "\n".join(lines[:40]) + f"\n…and {len(lines) - 40} more"

        # Timestamp
        try:
            dt = datetime.fromisoformat(record.created_at.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            when = f"<t:{int(dt.timestamp())}:F> (<t:{int(dt.timestamp())}:R>)"
        except Exception:
            when = record.created_at

        who = (
            f"<@{record.submitter_id}>"
            if record.submitter_id.isdigit()
            else record.submitter_id
        )

        embed = discord.Embed(
            title=f"📋 Submission #{record.id}",
            description=body or "*No player rows stored.*",
            color=0x5865F2,
        )
        embed.add_field(name="Players", value=str(len(entries)), inline=True)
        embed.add_field(
            name="Board totals",
            value=f"{total_k}K / {total_d}D",
            inline=True,
        )
        embed.add_field(name="Submitted by", value=who, inline=True)
        embed.add_field(name="When", value=when, inline=False)
        embed.set_footer(text="Use /undo to reverse the latest submission")
        embed.timestamp = discord.utils.utcnow()

        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(MatchCog(bot))

"""
/recent — show the latest recorded scoreboards.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands


class RecentCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="recent",
        description="Show the most recently recorded scoreboards.",
    )
    @app_commands.describe(limit="How many to show (1–15, default 5)")
    async def recent(
        self,
        interaction: discord.Interaction,
        limit: app_commands.Range[int, 1, 15] = 5,
    ) -> None:
        await interaction.response.defer(ephemeral=False)
        records = await self.bot.db.recent_submissions(limit)

        embed = discord.Embed(
            title="📜 Recent Matches",
            color=0x5865F2,
        )

        if not records:
            embed.description = "No matches recorded yet."
            await interaction.followup.send(embed=embed)
            return

        lines: list[str] = []
        for r in records:
            n = len(r.entries)
            top = sorted(
                r.entries,
                key=lambda e: (-int(e.get("kills", 0)), int(e.get("deaths", 0))),
            )[:3]
            preview = ", ".join(
                f"**{e['username']}** {e['kills']}/{e['deaths']}" for e in top
            )
            if n > 3:
                preview += f" +{n - 3} more"
            who = f"<@{r.submitter_id}>" if r.submitter_id.isdigit() else r.submitter_id
            # created_at is ISO UTC
            ts = r.created_at
            try:
                # Discord relative timestamp if we can parse
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                when = f"<t:{int(dt.timestamp())}:R>"
            except Exception:
                when = ts
            lines.append(
                f"`#{r.id}` · {when} · by {who}\n"
                f"　　{n} players · {preview}"
            )

        embed.description = "\n\n".join(lines)
        embed.set_footer(text=f"Showing {len(records)} most recent")
        embed.timestamp = discord.utils.utcnow()
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RecentCog(bot))

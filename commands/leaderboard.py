"""
/leaderboard — top players by KDR, ranked by *person* rather than by account.

Every Roblox account linked to the same Discord user is summed into a single
row, so a player with alts — or whose name OCR reads two different ways —
appears once with their real totals instead of several split, misleading rows.

Only linked players are ranked. An account nobody has linked is as likely to be
an OCR misread stub ("gxvw", "ivzxl") as a person, so ranking it beside real
players would be noise. The footer says how many were held back.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import build_leaderboard_embed


class LeaderboardCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="leaderboard",
        description="Top linked players ranked by KDR.",
    )
    @app_commands.describe(
        limit="How many players to show (1-25, default 10).",
        min_matches="Only include players with at least this many matches.",
    )
    async def leaderboard(
        self,
        interaction: discord.Interaction,
        limit: app_commands.Range[int, 1, 25] = 10,
        min_matches: app_commands.Range[int, 1, 1000] = 1,
    ) -> None:
        await interaction.response.defer(thinking=True)

        page = await self.bot.db.grouped_leaderboard(
            limit=limit, min_matches=min_matches
        )
        title = f"Top {len(page.entries)} by KDR"
        if min_matches > 1:
            title += f" (≥{min_matches} matches)"
        embed = build_leaderboard_embed(page, title)
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LeaderboardCog(bot))

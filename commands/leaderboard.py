"""
/leaderboard — top players by KDR, ranked by person (linked accounts summed).
Supports Prev/Next pagination when the board is long.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from database import LeaderboardPage
from utils import build_leaderboard_embed
from utils.pagination import EmbedPaginator, chunk_list


class LeaderboardCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="leaderboard",
        description="Top linked players ranked by KDR.",
    )
    @app_commands.describe(
        limit="How many players to show (1-100, default 10).",
        min_matches="Only include players with at least this many matches.",
    )
    @app_commands.checks.cooldown(2, 10.0)
    async def leaderboard(
        self,
        interaction: discord.Interaction,
        limit: app_commands.Range[int, 1, 100] = 10,
        min_matches: app_commands.Range[int, 1, 1000] = 1,
    ) -> None:
        await interaction.response.defer(thinking=True)

        page = await self.bot.db.grouped_leaderboard(
            limit=limit, min_matches=min_matches
        )

        per_page = 10
        chunks = chunk_list(page.entries, per_page)
        embeds: list[discord.Embed] = []

        for i, chunk in enumerate(chunks):
            sub = LeaderboardPage(
                entries=chunk,
                unlinked_held_back=page.unlinked_held_back if i == 0 else 0,
            )
            start = i * per_page + 1
            end = i * per_page + len(chunk)
            title = f"Top {start}–{end} by KDR"
            if min_matches > 1:
                title += f" (≥{min_matches} matches)"
            embed = build_leaderboard_embed(sub, title)
            # Fix ranks on pages after the first
            if i > 0 and embed.description:
                lines = embed.description.split("\n")
                fixed: list[str] = []
                local = 0
                for line in lines:
                    if (
                        line.startswith("🥇")
                        or line.startswith("🥈")
                        or line.startswith("🥉")
                        or line.startswith("`#")
                    ):
                        rank = i * per_page + local + 1
                        rest = line.split(" ", 1)[1] if " " in line else line
                        fixed.append(f"`#{rank}` {rest}")
                        local += 1
                    else:
                        fixed.append(line)
                embed.description = "\n".join(fixed)
            if len(chunks) > 1:
                embed.set_footer(
                    text=f"Page {i + 1}/{len(chunks)} · Linked accounts combined"
                )
            embeds.append(embed)

        if not embeds:
            embeds = [build_leaderboard_embed(page, "Top by KDR")]

        if len(embeds) == 1:
            await interaction.followup.send(embed=embeds[0])
        else:
            view = EmbedPaginator(embeds, author_id=interaction.user.id)
            await interaction.followup.send(embed=view.current(), view=view)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(LeaderboardCog(bot))

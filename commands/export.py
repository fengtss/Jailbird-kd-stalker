"""
/export — dump every player's cumulative stats as a CSV attachment.
"""

from __future__ import annotations

import csv
import io

import discord
from discord import app_commands
from discord.ext import commands


class ExportCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="export",
        description="Export all player stats as a CSV file.",
    )
    @app_commands.checks.cooldown(1, 30.0)
    async def export(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True)

        players = await self.bot.db.all_players()
        if not players:
            await interaction.followup.send(
                "There's nothing to export yet — no matches recorded.",
                ephemeral=True,
            )
            return

        # Build the CSV in memory, then wrap it as a Discord file attachment.
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            ["roblox_username", "discord_id", "kills", "deaths", "matches", "kdr"]
        )
        for p in players:
            writer.writerow(
                [p.display_name, p.discord_id or "", p.kills, p.deaths,
                 p.matches, f"{p.kdr:.2f}"]
            )

        data = io.BytesIO(buffer.getvalue().encode("utf-8"))
        file = discord.File(data, filename="jailbird_stats.csv")
        await interaction.followup.send(
            content=f"📊 Exported **{len(players)}** player(s).",
            file=file,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ExportCog(bot))

"""
/server — quick overview of bot + roster stats.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils.status import get_mode


class ServerCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="server",
        description="Overview of recorded stats and bot status.",
    )
    async def server(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=False)
        stats = await self.bot.db.count_stats()
        mode = get_mode()

        mode_label = {
            "online": "🟢 Online",
            "maintenance": "🟡 Maintenance",
            "offline": "🔴 Offline",
        }.get(mode, mode)

        embed = discord.Embed(
            title="📊 Jailbird Scrim Overview",
            color=0x57F287 if mode == "online" else 0xFEE75C,
        )
        embed.add_field(name="Status", value=mode_label, inline=True)
        embed.add_field(
            name="Matches recorded",
            value=f"**{stats['matches']:,}**",
            inline=True,
        )
        embed.add_field(
            name="Total kills tracked",
            value=f"**{stats['kills']:,}**",
            inline=True,
        )
        embed.add_field(
            name="Players",
            value=f"**{stats['players']:,}**",
            inline=True,
        )
        embed.add_field(
            name="Linked to Discord",
            value=f"**{stats['linked']:,}**",
            inline=True,
        )
        unlinked = max(0, stats["players"] - stats["linked"])
        embed.add_field(
            name="Unlinked",
            value=f"**{unlinked:,}**",
            inline=True,
        )
        embed.set_footer(text="Use /leaderboard · /player · /link · /recent")
        embed.timestamp = discord.utils.utcnow()
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ServerCog(bot))

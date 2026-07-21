"""
/help — clean command directory for players and mods.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import theme


class HelpCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="help",
        description="See what this bot can do.",
    )
    @app_commands.describe(section="Optional: focus on one category")
    @app_commands.choices(section=[
        app_commands.Choice(name="Players & stats", value="players"),
        app_commands.Choice(name="Mods", value="mods"),
        app_commands.Choice(name="Host / admin", value="host"),
    ])
    async def help(
        self,
        interaction: discord.Interaction,
        section: app_commands.Choice[str] | None = None,
    ) -> None:
        key = section.value if section else "all"

        embed = discord.Embed(
            title="📖 Jailbird Scrim Bot",
            description=(
                "Post a **scoreboard screenshot** in the scrim channel — "
                "the bot reads it automatically.\n"
                "No command needed for normal match logging."
            ),
            color=theme.BLURPLE,
        )

        if key in ("all", "players"):
            embed.add_field(
                name="👥 Players",
                value=(
                    "`/player` — your stats (or someone else's)\n"
                    "`/leaderboard` — top KDR (linked players)\n"
                    "`/players` — A–Z roster of every username\n"
                    "`/recent` — latest recorded matches\n"
                    "`/match` — look up a submission by ID\n"
                    "`/compare` — side-by-side two players\n"
                    "`/server` — server overview\n"
                    "`/link who` · `/link list` — who is linked"
                ),
                inline=False,
            )

        if key in ("all", "mods"):
            embed.add_field(
                name="🛡️ Moderators *(Manage Server)*",
                value=(
                    "`/link add` · `/link remove` — pair Roblox ↔ Discord\n"
                    "`/add` · `/remove` · `/adjust` — fix kills/deaths\n"
                    "`/rename` — merge OCR misreads / name changes\n"
                    "`/duplicates` — find split accounts\n"
                    "`/force` — record a false-duplicate scoreboard\n"
                    "`/undo` — reverse the last submission\n"
                    "`/export` — download CSV of all stats"
                ),
                inline=False,
            )

        if key in ("all", "host"):
            embed.add_field(
                name="⚙️ Host only",
                value=(
                    "`/host` — restart · stop · maintenance · git update\n"
                    "Status panel + leaderboard webhooks (see `.env`)"
                ),
                inline=False,
            )

        if key == "all":
            embed.add_field(
                name="💡 Tips",
                value=(
                    "• Link accounts with `/link add` so the leaderboard is accurate\n"
                    "• Incomplete OCR shows ⚠️ — re-upload a clearer screenshot\n"
                    "• Submission IDs are in match footers → use `/match`"
                ),
                inline=False,
            )

        theme.stamp(embed)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(HelpCog(bot))

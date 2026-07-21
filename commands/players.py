"""
/players — A–Z roster of every recorded username, with pagination.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import theme
from utils.pagination import EmbedPaginator, chunk_list


class PlayersCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="players",
        description="List every Roblox username the bot has stats for.",
    )
    @app_commands.describe(
        search="Only show usernames containing this text.",
        linked="Show only players linked to a Discord account (or only unlinked).",
    )
    @app_commands.choices(linked=[
        app_commands.Choice(name="Linked only", value="yes"),
        app_commands.Choice(name="Not linked only", value="no"),
    ])
    async def players(
        self,
        interaction: discord.Interaction,
        search: str | None = None,
        linked: app_commands.Choice[str] | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)

        players = await self.bot.db.all_players()

        if search:
            needle = search.strip().lower()
            players = [p for p in players if needle in p.display_name.lower()]
        if linked is not None:
            want_linked = linked.value == "yes"
            players = [
                p for p in players
                if (p.discord_id is not None) == want_linked
            ]

        players.sort(key=lambda p: p.display_name.lower())

        if not players:
            embed = discord.Embed(
                title="📋 Registered players",
                description=(
                    f"No usernames match **{search}**."
                    if search else "No players recorded yet."
                ),
                color=theme.BLURPLE,
            )
            await interaction.followup.send(embed=embed, ephemeral=False)
            return

        per_page = 25
        chunks = chunk_list(players, per_page)
        embeds: list[discord.Embed] = []

        for i, chunk in enumerate(chunks):
            width = min(20, max(len(p.display_name) for p in chunk))
            lines = [
                f"{p.display_name[:20]:<{width}} {p.matches:>3}m"
                f"{' 🔗' if p.discord_id else ''}"
                for p in chunk
            ]
            title = f"📋 Registered players ({len(players)})"
            if search:
                title = f"📋 Players matching “{search}” ({len(players)})"

            embed = discord.Embed(
                title=title,
                description="```\n" + "\n".join(lines) + "\n```",
                color=theme.BLURPLE,
            )
            embed.set_footer(
                text=(
                    f"Page {i + 1}/{len(chunks)} · "
                    "🔗 = linked · Nm = matches"
                )
            )
            embeds.append(embed)

        if len(embeds) == 1:
            await interaction.followup.send(embed=embeds[0], ephemeral=False)
        else:
            view = EmbedPaginator(embeds, author_id=interaction.user.id)
            await interaction.followup.send(
                embed=view.current(), view=view, ephemeral=False
            )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PlayersCog(bot))

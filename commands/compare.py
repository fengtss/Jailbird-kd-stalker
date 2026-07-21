"""
/compare — side-by-side stats for two players.
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from database import AggregateStats
from utils import theme, username_autocomplete


class CompareCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="compare",
        description="Compare two players side by side.",
    )
    @app_commands.describe(
        user_a="First Discord member",
        user_b="Second Discord member",
        username_a="Or first Roblox username",
        username_b="Or second Roblox username",
    )
    @app_commands.autocomplete(
        username_a=username_autocomplete,
        username_b=username_autocomplete,
    )
    async def compare(
        self,
        interaction: discord.Interaction,
        user_a: discord.Member | None = None,
        user_b: discord.Member | None = None,
        username_a: str | None = None,
        username_b: str | None = None,
    ) -> None:
        await interaction.response.defer(thinking=True)

        left = await self._resolve(user_a, username_a, interaction.user)
        right = await self._resolve(user_b, username_b, None)

        if left is None:
            await interaction.followup.send(
                "Couldn't find the **first** player. Link them or use a known username.",
                ephemeral=True,
            )
            return
        if right is None:
            await interaction.followup.send(
                "Couldn't find the **second** player. Provide `user_b` or `username_b`.",
                ephemeral=True,
            )
            return

        roblox_a, mention_a, agg_a = left
        roblox_b, mention_b, agg_b = right

        def fmt(a, b, higher_better: bool = True) -> tuple[str, str]:
            """Format two values; bold+✅ the better one."""
            if a == b:
                return f"`{a}`", f"`{b}`"
            if (a > b) == higher_better:
                return f"**`{a}`** ✅", f"`{b}`"
            return f"`{a}`", f"**`{b}`** ✅"

        k_a, k_b = fmt(agg_a.kills, agg_b.kills)
        d_a, d_b = fmt(agg_a.deaths, agg_b.deaths, higher_better=False)
        r_a, r_b = fmt(f"{agg_a.kdr:.2f}", f"{agg_b.kdr:.2f}")
        # kdr is float-as-string for display; compare numerically
        if agg_a.kdr != agg_b.kdr:
            if agg_a.kdr > agg_b.kdr:
                r_a, r_b = f"**`{agg_a.kdr:.2f}`** ✅", f"`{agg_b.kdr:.2f}`"
            else:
                r_a, r_b = f"`{agg_a.kdr:.2f}`", f"**`{agg_b.kdr:.2f}`** ✅"
        else:
            r_a, r_b = f"`{agg_a.kdr:.2f}`", f"`{agg_b.kdr:.2f}`"
        m_a, m_b = fmt(agg_a.matches, agg_b.matches)

        embed = discord.Embed(
            title="⚔️  Player Compare",
            description=f"**{roblox_a}**  vs  **{roblox_b}**",
            color=theme.GOLD,
        )

        # Compact 2-column style via description block
        board = (
            f"```\n"
            f"{'':12} {roblox_a[:12]:>12}  {roblox_b[:12]:>12}\n"
            f"{'Kills':12} {agg_a.kills:>12,}  {agg_b.kills:>12,}\n"
            f"{'Deaths':12} {agg_a.deaths:>12,}  {agg_b.deaths:>12,}\n"
            f"{'KDR':12} {agg_a.kdr:>12.2f}  {agg_b.kdr:>12.2f}\n"
            f"{'Matches':12} {agg_a.matches:>12,}  {agg_b.matches:>12,}\n"
            f"```"
        )
        embed.description = (
            f"{mention_a}  vs  {mention_b}\n"
            f"**{roblox_a}**  vs  **{roblox_b}**\n"
            f"{board}"
        )

        # Winner summary
        wins_a = wins_b = 0
        if agg_a.kills != agg_b.kills:
            wins_a += agg_a.kills > agg_b.kills
            wins_b += agg_b.kills > agg_a.kills
        if agg_a.deaths != agg_b.deaths:
            wins_a += agg_a.deaths < agg_b.deaths
            wins_b += agg_b.deaths < agg_a.deaths
        if agg_a.kdr != agg_b.kdr:
            wins_a += agg_a.kdr > agg_b.kdr
            wins_b += agg_b.kdr > agg_a.kdr
        if agg_a.matches != agg_b.matches:
            wins_a += agg_a.matches > agg_b.matches
            wins_b += agg_b.matches > agg_a.matches

        if wins_a > wins_b:
            edge = f"**{roblox_a}** leads ({wins_a}–{wins_b})"
        elif wins_b > wins_a:
            edge = f"**{roblox_b}** leads ({wins_b}–{wins_a})"
        else:
            edge = "Tied across categories"

        embed.add_field(name="Edge", value=edge, inline=False)
        theme.stamp(embed, text="Higher K/KDR/matches & lower deaths = better")
        await interaction.followup.send(embed=embed)

    async def _resolve(
        self,
        member: discord.Member | None,
        username: str | None,
        default_user: discord.abc.User | None,
    ) -> tuple[str, str, AggregateStats] | None:
        """
        Returns (roblox_label, discord_mention_or_name, aggregate) or None.
        """
        if username:
            p = await self.bot.db.get_player(username)
            if p is None:
                return None
            if p.discord_id:
                players = await self.bot.db.players_for_discord(p.discord_id)
                agg = AggregateStats.from_players(players)
                roblox = agg.label  # main account name
                mention = f"<@{p.discord_id}>"
                return roblox, mention, agg
            return p.display_name, f"@{p.display_name}", AggregateStats.from_players([p])

        target = member or default_user
        if target is None:
            return None
        players = await self.bot.db.players_for_discord(str(target.id))
        if not players:
            return None
        agg = AggregateStats.from_players(players)
        return agg.label, target.mention, agg


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(CompareCog(bot))

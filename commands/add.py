"""
/add — moderator top-up of a player's cumulative stats.

The quality-of-life counterpart to /adjust. Where /adjust wants the new
*absolute* totals (so you have to look up the running numbers and re-type the
sum), /add takes the *deltas* — just the kills/deaths the bot missed — and adds
them onto what's already there. Ideal for patching a scoreboard row OCR dropped.

Two ways to aim it:

* ``user:`` — tops up that Discord member's **combined** totals. The delta lands
  on their main account (the one with the most matches); their other accounts
  are left alone. This is the number /player and /leaderboard show.
* ``username:`` — tops up one Roblox account, linked or not, creating it if it's
  new.

``matches`` defaults to **1** — a missed scoreboard row is a missed match, so
adding a line normally means the player played one more game. Pass ``matches:0``
to add only kills/deaths, or a larger number when patching several games at once.

Requires the *Manage Server* permission. Note /undo only reverses screenshot
submissions, not a manual /add — fix a mistaken top-up with `/remove` (subtract
the same amounts) or `/adjust` (set the exact totals).
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import build_aggregate_embed, build_player_embed, username_autocomplete, log_action


class AddCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="add",
        description="(Mod) Add kills/deaths onto a player's totals (e.g. rows OCR missed).",
    )
    @app_commands.describe(
        user="Discord member — tops up their combined totals across all "
             "linked accounts.",
        username="Or a single Roblox account to top up instead.",
        kills="Kills to add.",
        deaths="Deaths to add.",
        matches="Matches to add (default 1). Use 0 to add only kills/deaths.",
    )
    @app_commands.autocomplete(username=username_autocomplete)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add(
        self,
        interaction: discord.Interaction,
        kills: app_commands.Range[int, 0, 1_000_000],
        deaths: app_commands.Range[int, 0, 1_000_000],
        user: discord.Member | None = None,
        username: str | None = None,
        matches: app_commands.Range[int, 0, 1_000_000] = 1,
    ) -> None:
        if (user is None) == (username is None):
            await interaction.response.send_message(
                "Give me either a Discord `user` or a Roblox `username` — "
                "exactly one.",
                ephemeral=True,
            )
            return
        if kills == 0 and deaths == 0 and matches == 0:
            await interaction.response.send_message(
                "Nothing to add — set at least one of `kills`, `deaths`, or "
                "`matches` above 0.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        if user is not None:
            await self._add_user(interaction, user, kills, deaths, matches)
        else:
            await self._add_account(
                interaction, username, kills, deaths, matches  # type: ignore[arg-type]
            )

    async def _add_user(
        self,
        interaction: discord.Interaction,
        user: discord.Member,
        kills: int,
        deaths: int,
        matches: int,
    ) -> None:
        result = await self.bot.db.add_stats_for_discord(
            str(user.id), kills, deaths, matches
        )

        if result.status == "not_linked":
            await interaction.followup.send(
                f"⚠️ {user.mention} has no Roblox account linked, so there's "
                f"nothing to add to. Link one with `/link add` first, or top up "
                f"an account directly with `username:`.",
                ephemeral=True,
            )
            return

        agg, before = result.aggregate, result.before
        embed = build_aggregate_embed(user, agg)
        embed.title = f"➕ Added: {user.display_name}"

        note = (f"Added {_delta(kills, deaths, matches)} to {user.mention} — "
                f"combined totals now **{agg.kills}K / {agg.deaths}D** "
                f"(KDR {agg.kdr:.2f}).")
        if len(agg.accounts) > 1:
            note += (f"\nApplied to **{before.display_name}** (their main "
                     f"account): {before.kills}K/{before.deaths}D → "
                     f"{_after(agg, before)}. Their other account(s) are "
                     f"unchanged.")
        await interaction.followup.send(content=note, embed=embed)

        await log_action(
            action="add",
            moderator=interaction.user,
            target=f"{user.mention} (`{user}`)",
            changes={"kills": kills, "deaths": deaths, "matches": matches},
            before=f"{before.kills}K / {before.deaths}D · {before.matches}m",
            after=f"{agg.kills}K / {agg.deaths}D · {agg.matches}m",
        )

    async def _add_account(
        self,
        interaction: discord.Interaction,
        username: str,
        kills: int,
        deaths: int,
        matches: int,
    ) -> None:
        status = await self.bot.db.add_stats(username, kills, deaths, matches)
        player = await self.bot.db.get_player(username)

        verb = "Created" if status == "created" else "Updated"
        embed = build_player_embed(player)
        embed.title = f"➕ {verb}: {player.display_name}"

        content = f"Added {_delta(kills, deaths, matches)} to **{player.display_name}**."
        if status == "created":
            content = (f"**{player.display_name}** wasn't on record, so I "
                       f"created them with {_delta(kills, deaths, matches)}.")
        if player.discord_id:
            # Their combined total is what /player and /leaderboard show, so
            # say so rather than let the mod think this was the whole picture.
            accounts = await self.bot.db.players_for_discord(player.discord_id)
            if len(accounts) > 1:
                content += (f"\nℹ️ This is one of <@{player.discord_id}>'s "
                            f"{len(accounts)} linked accounts — their combined "
                            f"totals changed too. Use `user:` to top up the "
                            f"combined figure directly.")
        await interaction.followup.send(content=content, embed=embed)

        await log_action(
            action="add",
            moderator=interaction.user,
            target=f"**{player.display_name}**",
            changes={"kills": kills, "deaths": deaths, "matches": matches},
            after=f"{player.kills}K / {player.deaths}D · {player.matches}m",
            details="Created new player" if status == "created" else None,
        )

    @add.error
    async def add_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        # Friendly message when a non-moderator tries to use the command.
        if isinstance(error, app_commands.MissingPermissions):
            msg = "🔒 You need the **Manage Server** permission to add stats."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            raise error


def _delta(kills: int, deaths: int, matches: int) -> str:
    """Human summary of what's being added, skipping the zero parts."""
    parts = []
    if kills:
        parts.append(f"**+{kills}K**")
    if deaths:
        parts.append(f"**+{deaths}D**")
    if matches:
        parts.append(f"**+{matches} match{'es' if matches != 1 else ''}**")
    return " / ".join(parts)


def _after(agg, before) -> str:
    """How the topped-up account reads now."""
    now = next((a for a in agg.accounts if a.roblox_key == before.roblox_key),
               None)
    return f"{now.kills}K/{now.deaths}D" if now else "updated"


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(AddCog(bot))

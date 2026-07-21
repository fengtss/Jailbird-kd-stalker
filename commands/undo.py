"""
/undo — reverse a scoreboard submission and roll back its stat changes.

- Default: undo the most recent submission (mods: any; others: own only)
- Optional: undo a specific submission ID (mods: any; others: own only)
"""

from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from utils import format_submission_lines, log_action
from utils import theme


class UndoCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="undo",
        description="Undo a scoreboard submission (latest, or by ID).",
    )
    @app_commands.describe(
        submission_id="Optional: undo this specific submission number.",
        mine_only="Only undo your own latest submission (default: false).",
    )
    async def undo(
        self,
        interaction: discord.Interaction,
        submission_id: app_commands.Range[int, 1, 2_000_000_000] | None = None,
        mine_only: bool = False,
    ) -> None:
        await interaction.response.defer(thinking=True)

        perms = getattr(interaction.user, "guild_permissions", None)
        is_manager = bool(perms and perms.manage_guild)
        submitter_filter = None if (is_manager and not mine_only) else str(
            interaction.user.id
        )

        if submission_id is not None:
            record = await self.bot.db.undo_by_id(
                int(submission_id), submitter_id=submitter_filter
            )
            if record is None:
                # Distinguish missing vs not owned
                existing = await self.bot.db.get_submission(int(submission_id))
                if existing is None:
                    msg = f"❌ No submission **#{submission_id}** found."
                else:
                    msg = (
                        f"🔒 Submission **#{submission_id}** isn’t yours. "
                        "Only mods can undo other people’s submissions."
                    )
                await interaction.followup.send(msg, ephemeral=True)
                return
        else:
            record = await self.bot.db.undo_last(submitter_id=submitter_filter)
            if record is None:
                scope = "your" if submitter_filter else "any"
                await interaction.followup.send(
                    f"ℹ️ There are no {scope} submissions to undo.",
                    ephemeral=True,
                )
                return

        embed = discord.Embed(
            title="↩️  Submission Undone",
            description=(
                f"Rolled back submission **#{record.id}** "
                f"({len(record.entries)} player(s))."
            ),
            color=theme.ORANGE,
        )
        embed.add_field(
            name="Reverted",
            value=format_submission_lines(record.entries) or "*(none)*",
            inline=False,
        )
        theme.stamp(embed)
        await interaction.followup.send(embed=embed)

        await log_action(
            action="undo",
            moderator=interaction.user,
            target=f"Submission #{record.id}",
            details=f"Rolled back {len(record.entries)} player(s)",
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(UndoCog(bot))

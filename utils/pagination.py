"""
Reusable Prev / Next pagination for long embeds.
"""

from __future__ import annotations

from typing import Callable, Sequence

import discord


class EmbedPaginator(discord.ui.View):
    """Paginate a list of embed pages with Prev / Next buttons."""

    def __init__(
        self,
        pages: Sequence[discord.Embed],
        *,
        author_id: int | None = None,
        timeout: float = 180,
    ) -> None:
        super().__init__(timeout=timeout)
        self.pages = list(pages) or [discord.Embed(description="(empty)")]
        self.index = 0
        self.author_id = author_id
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        # Update labels and disabled state
        for child in self.children:
            if not isinstance(child, discord.ui.Button):
                continue
            if child.custom_id == "prev":
                child.disabled = self.index <= 0
            elif child.custom_id == "next":
                child.disabled = self.index >= len(self.pages) - 1
            elif child.custom_id == "page":
                child.label = f"{self.index + 1} / {len(self.pages)}"

    def current(self) -> discord.Embed:
        return self.pages[self.index]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.author_id is None or interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Only the person who ran the command can flip pages.",
            ephemeral=True,
        )
        return False

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary, custom_id="prev")
    async def prev_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        self.index = max(0, self.index - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.current(), view=self)

    @discord.ui.button(
        label="1 / 1", style=discord.ButtonStyle.primary, disabled=True, custom_id="page"
    )
    async def page_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary, custom_id="next")
    async def next_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.current(), view=self)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True


def chunk_list(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)] or [[]]

"""
Command extensions (Cogs) for the Jailbird scrim bot.

``ALL_EXTENSIONS`` is imported by ``bot.py`` and each entry is loaded via
``bot.load_extension``. Adding a new command module is a one-line change here.
"""

ALL_EXTENSIONS: list[str] = [
    "commands.events",       # auto-processes images posted in the scrim channel
    "commands.force",        # mod override for a wrongly-flagged duplicate
    "commands.help",        # command directory
    "commands.player",
    "commands.players",      # A-Z roster of every recorded username
    "commands.leaderboard",
    "commands.link",         # pair Roblox usernames <-> Discord accounts
    "commands.adjust",       # moderator manual KD correction (set exact totals)
    "commands.add",          # moderator KD top-up (add deltas, e.g. missed rows)
    "commands.remove",       # moderator KD subtract (undo a bad /add)
    "commands.rename",       # migrate stats when a Roblox username changes
    "commands.duplicates",   # find players split across two usernames by OCR
    "commands.undo",
    "commands.export",
    "commands.autobackup",   # background task: scheduled DB snapshots
    "commands.host",        # owner-only restart / stop
    "commands.recent",      # last N scoreboards
    "commands.match",       # look up submission by id
    "commands.compare",     # side-by-side two players
    "commands.server",      # overview stats
]

# Jailbird Scrim Bot

A Discord bot for Roblox **Jailbird** competitive scrims. Players upload
end-of-match scoreboard screenshots with `/submit`; the bot reads each row with
OCR, tracks cumulative kills / deaths / KDR in SQLite, and serves leaderboards.

## Features

- **Automatic scoreboard capture** — post a screenshot in the scrim channel
  (`SCRIM_CHANNEL_ID`) and the bot OCRs it, records the match, and replies with
  a results embed. No command needed. Duplicate screenshots are rejected by
  extracted match data *and* image hash. Feedback is a ✅ / ♻️ / ❌ reaction.
- **`/player [user] [username]`** — show a player's cumulative stats, summed
  across every Roblox account linked to them. Defaults to you if given nothing.
- **`/leaderboard [limit] [min_matches]`** — top players by KDR, ranked by
  *person*: every account linked to one Discord user counts as a single entry.
  **Only linked players are ranked** — an unlinked account is as likely to be an
  OCR misread stub as a real person, so it's held back (and counted in the
  footer) until someone links it.
- **`/players [search] [linked]`** — A–Z list of every recorded username, with
  match counts and link status. The quick "what names does the bot know?" check.
- **`/link`** — pair Roblox usernames with Discord accounts (see below).
- **`/force <image>`** *(mod)* — record a scoreboard the bot wrongly called a
  duplicate. Otherwise identical to posting it normally.
- **`/duplicates [sensitivity]`** *(mod)* — find players OCR has split across
  two usernames (see below).
- **`/adjust [user|username] <kills> <deaths> [matches]`** *(mod)* — correct
  cumulative totals, either for a Discord user (combined across their accounts)
  or for one Roblox account. Values are the new *absolute* totals.
- **`/add [user|username] <kills> <deaths> [matches]`** *(mod)* — *add* stats
  onto a player's running totals instead of overwriting them. The fast fix for
  kills/deaths a dropped scoreboard row missed — no need to look up and re-type
  the totals. `matches` defaults to `1` (a missed row is a missed game); pass
  `0` to add only kills/deaths.
- **`/remove [user|username] <kills> <deaths> [matches]`** *(mod)* — the opposite
  of `/add`. Subtracts the given amounts (floors at 0). Handy for undoing a
  mistaken `/add` without having to look up the new totals and use `/adjust`.
- **`/rename <old> <new>`** *(mod)* — move stats to a new Roblox username,
  merging if the target already exists.
- **`/undo [mine_only]`** — reverse the most recent submission and roll back its
  stat changes.
- **`/export`** — download all stats as a CSV file.

Each submission is echoed back in the requested format:

```
Player: Astro - @astro
KDC: 386 - 207
KDR: 1.86
```

## Linking Roblox usernames to Discord accounts

The scoreboard only knows Roblox usernames. Linking one to a Discord account
makes the bot render a real mention (`@astro`) everywhere it names that player —
in match embeds, `/player`, and `/link list` — instead of a plain `@name`.

More importantly, **a Discord account is the unit a person's stats add up on.**
One player often ends up with several rows in the database, for two reasons:

1. **Alts** — they genuinely play on more than one Roblox account.
2. **OCR misreads** — the same username read inconsistently across screenshots.
   Real examples from this bot: `Koghz`/`Koqhz`, `qXVW`/`gxvw`, `iv2xl`/`ivzxl`.

Link each of those rows to the same Discord user and `/player user:@them` sums
them into one set of numbers, without altering the per-account rows:

```
/player user:@koghz
  → 26 K / 33 D · KDR 0.79 · 5 matches   (combined across 2 accounts)
      Koghz  —  5K /  6D (KDR 0.83, 1 match)
      Koqhz  — 21K / 27D (KDR 0.78, 4 matches)
```

The combined KDR is computed from the summed totals, not averaged across
accounts — so a 1-match alt can't swing it the way a mean would.

> For a pure OCR misread — one person, one real account, two rows — `/rename`
> is the better tool: it *merges* the rows permanently. Linking is right when
> the accounts are genuinely separate but the person isn't.

| Command | Who can use it | What it does |
| --- | --- | --- |
| `/link add <username> <member>` | Mods | Link a Roblox username to a Discord member |
| `/link remove <username>` | Mods | Drop the link (stats are untouched) |
| `/link who [member]` | Anyone | Which Roblox name(s) a Discord user plays as, plus combined stats |
| `/link list` | Anyone | Every link on the server |

Creating and removing links requires **Manage Server**, so a player can't claim
someone else's stats. Lookups are open to everyone.

Notes:

- **Username matching ignores capitalisation and surrounding whitespace** —
  `Asto`, `asto`, and ` ASTO ` all find the same player. It does *not* correct
  spelling, so an OCR misread is a genuinely different player until you link or
  rename it.

- **You can pre-register a roster.** `/link add` works on a username that has
  never appeared on a scoreboard — it creates the player at 0 matches, which
  keeps them off the leaderboard until they actually play.
- **Alts are supported.** One Discord user can hold several Roblox usernames;
  `/link who` lists them all. Stats stay separate per username.
- **Links survive `/undo` and `/rename`.** Undoing a linked player's only match
  keeps their row (back at 0 matches) rather than deleting it.
- Linking never changes `display_name` — that reflects what OCR read from the
  scoreboard. Use `/rename` to fix capitalization.

## Backups

All stats live in a single SQLite file (`scrims.db` by default), and everything
is committed to disk the moment it happens — restarts, crashes, and power cuts
are safe. Backups guard against the other risks: a deleted file, a bad disk, or
a mistaken `/adjust`.

The bot snapshots itself **every 24 hours, keeping the newest 14** (about 350 KB
total). This runs inside the bot rather than via host `cron`, so it works
identically on a laptop, under systemd, and inside Docker. Snapshots go to a
`backups/` folder next to the database — which means the volume already mounted
for the database in `docker-compose.yml` carries them too.

Tune it in `.env` (`BACKUP_INTERVAL_HOURS=0` disables it):

```ini
BACKUP_INTERVAL_HOURS=24
BACKUP_KEEP=14
BACKUP_DIR=            # blank = a "backups" folder beside the database
```

Take one by hand at any time — safe while the bot is running:

```bash
python backup.py            # snapshot now, prune old ones
python backup.py --list     # show existing snapshots
```

To **restore**, stop the bot, then copy a snapshot over the database:

```bash
cp backups/scrims-20260714-120000.db scrims.db
rm -f scrims.db-wal scrims.db-shm     # discard any leftover sidecars
```

> ⚠️ **Don't back up by copying `scrims.db` yourself.** The bot runs SQLite in
> WAL mode, so recent commits often live in the `scrims.db-wal` sidecar and not
> in the `.db` file at all — a plain `cp` of a *live* database can silently
> produce a stale or completely empty backup. `backup.py` uses SQLite's online
> backup API, which captures a consistent snapshot (WAL included) as a single
> self-contained file.

## Project layout

```
jailbird-scrim-bot/
├── bot.py                 # Entry point: wires config + DB + commands, connects
├── config.py              # Environment-driven configuration
├── database.py            # Async SQLite layer (players + submissions)
├── ocr.py                 # OpenCV preprocessing + EasyOCR + scoreboard parsing
├── submission_service.py  # Shared OCR -> dedup -> persist pipeline
├── backup.py              # Online DB snapshots (also a standalone CLI)
├── duplicates.py          # Suspect OCR-split name detection
├── commands/              # One slash command per module (Cogs)
│   ├── events.py          # Scrim-channel listener (records matches)
│   ├── force.py           # Mod override for false duplicate
│   ├── player.py
│   ├── players.py         # A–Z roster of every recorded username
│   ├── leaderboard.py
│   ├── link.py            # /link add | remove | who | list
│   ├── adjust.py          # Mod set exact totals
│   ├── add.py             # Mod add deltas (missed rows)
│   ├── remove.py          # Mod subtract deltas (undo a bad /add)
│   ├── rename.py
│   ├── duplicates.py
│   ├── undo.py
│   ├── export.py
│   └── autobackup.py      # Background task: scheduled snapshots
├── utils/                 # Hashing (dedup) + formatting + autocomplete
│   ├── hashing.py
│   ├── formatting.py
│   └── autocomplete.py
├── tests/                 # Pure-logic unit tests (no Discord/OCR deps needed)
│   └── test_core.py
├── requirements.txt
├── Dockerfile / docker-compose.yml
├── run-bot.bat            # One-click Windows launcher
└── .env.example
```

## Setup

1. **Create a bot** in the [Discord Developer Portal](https://discord.com/developers/applications),
   add a Bot user, and copy its token. Invite it to your server with the
   `applications.commands` and `bot` scopes.

2. **Install dependencies** (Python **3.10–3.14** supported; **3.14 recommended**):

   ```bash
   python -m venv .venv
   # Windows:  .venv\Scripts\activate
   # macOS/Linux:  source .venv/bin/activate
   pip install -r requirements.txt
   ```

   > On a brand-new Python 3.14 install you may want to install PyTorch first:
   > `pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu`
   > (or the CUDA index if you have a GPU). Then run the requirements install.
   >
   > The first scoreboard the bot processes downloads EasyOCR's model weights
   > (~100 MB) and may take a minute. Set `OCR_USE_GPU=1` if you have a
   > CUDA-capable GPU and the GPU build of PyTorch installed.

3. **Configure** — copy `.env.example` to `.env` and fill in `DISCORD_TOKEN` and
   `SCRIM_CHANNEL_ID` (the channel to watch — without it, no screenshots are
   processed at all). Optionally set `GUILD_ID` to your server's id during
   development so slash-command changes appear instantly (global sync can take
   up to an hour).

4. **Run:**

   ```bash
   python bot.py
   ```

## How duplicate detection works

Two independent signals block a re-submission:

1. **Data hash** — a SHA-256 over the sorted `username:kills:deaths` triples.
   Two different screenshots of the *same match* produce the same hash, even at
   a different crop or compression.
2. **Image hash** — a SHA-256 of the raw file, catching a byte-identical
   re-upload.

If either matches a prior submission, stats are left unchanged — and a
moderator can override with **`/force <image>`** when the bot is wrong. Signal 1
can misfire: two different matches whose OCR yielded identical rows produce the
same data hash, which is likelier than it sounds when rows get dropped and only
a few players are read. `/force` skips the duplicate check and is otherwise
identical to posting the screenshot normally; `/undo` reverses a mistake.

> **Why the image hash isn't perceptual.** It used to be an 8×8 average hash,
> which was actively harmful here: every Jailbird screenshot shares the same
> dark UI, and at 8×8 the text averages away entirely, so the hash describes the
> panel rather than the players. Two boards with completely different players
> hashed *identically* — so as the archive grew, genuinely new scoreboards were
> rejected as duplicates of unrelated old ones. An exact byte hash can't
> false-positive, and signal 1 already covers a re-encoded copy of the same
> match.

## Finding split players

`/duplicates` hunts for one player recorded under two usernames. It reads every
scoreboard the bot has stored and reports pairs that are **similarly spelled**
*and* have **never appeared on the same scoreboard** — two real rivals turn up
in a match together eventually, but a name and its own misread never can.

```
🔍 Suspected split players (5)
  Koghz → Koqhz     1 character apart
                    Koghz  5K/6D · 1m
                    Koqhz  21K/27D · 4m
                    /link add Koghz → @someone
```

Pairs that *have* shared a scoreboard are ruled out and counted in the footer,
so the filtering is visible rather than silent. It only proposes — nothing is
merged automatically, because two near-identical names really can be different
players (`Sverrieberry` and `sverrieberry3` are two people, and this check
proves it).

`sensitivity` controls how different two names may be: 1 is strict, 3 is loose
(more suggestions, more false alarms). Default 2.

## Gang tags

The scoreboard renders a gang tag before the username (`MRCRY juq`). OCR
normally returns those as two separate tokens and the parser keeps the
rightmost one, so the tag disappears on its own.

Sometimes, though, OCR merges them into a single `MRCRYjuq` token. With no
whitespace left to split on, the tag gets welded to the name and a bogus second
player appears alongside the real one. List your server's tags in `.env` to have
them peeled off:

```ini
GANG_TAGS=MRCRY,SEER,puppyboy
```

Case-insensitive. A tag is only stripped when what remains is still a valid
Roblox username, and a bare tag with no name attached is never recorded as a
player. Leave blank to disable.

> A player whose real username genuinely starts with a tag's letters (gang
> `SEER`, player `SEERgio`) would be stripped too. `/rename` fixes any such
> case, and `/link` can pair both spellings to one Discord account.

To clean up rows already recorded with a tag welded on, merge them:

```
/rename old_username:MRCRYjuq new_username:juq
```

## Notes on OCR accuracy

Scoreboard OCR is inherently imperfect. The parser:

- upscales, denoises, and contrast-enhances the image before recognition;
- clusters detected text into rows by vertical position;
- treats the first alphanumeric token as the username and the first two numbers
  in the row as kills and deaths.

For best results, submit sharp, uncropped, full-resolution screenshots. Use
`/undo` to reverse a bad read, and `/player ... link:` to fix username↔Discord
mappings.

## Running the unit tests

A small suite covers the pure helpers (hashing, name normalisation, gang-tag
stripping, Levenshtein, username regex) without needing Discord, OpenCV or
EasyOCR installed:

```bash
python -m unittest tests.test_core -v
```

These run in < 1 s and are safe to keep in CI.

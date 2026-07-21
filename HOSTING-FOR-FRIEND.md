# Hosting the Jailbird scrim bot (for the person running it)

You've agreed to run the scrim bot on your PC so it stays online. This is the
whole setup — it's short. You do **not** need to know any coding.

**What "hosting" means:** your PC runs a small program that logs the bot into
Discord. Everyone still uses the bot normally in Discord; your PC is just the
machine keeping it awake. That means your PC has to be **on and not asleep** for
the bot to work.

---

## What you'll be given

Three things from the person who set up the bot:

1. **The bot folder** (a zip, or a link to download it). Unzip it somewhere
   permanent — e.g. `C:\jailbird-scrim-bot`. Don't leave it in Downloads.
2. **A `.env` file** — this holds the secret login token. Put it **inside** the
   bot folder, next to `run-bot.bat`. (It's sent separately because it's secret
   and never goes in the code.)
3. **A `scrims.db` file** *(maybe)* — the existing stats history. If you get one,
   put it in the bot folder too. If you don't get one, the bot just starts with
   a fresh, empty stat history — that's fine.

> Make sure the `.env` file is really named `.env` and not `.env.txt`. Windows
> sometimes hides file extensions. If you see `.env.txt`, rename it to `.env`.

---

## One-time setup

### 1. Install Python

Download **Python 3.14** (or any 3.12–3.14) from
<https://www.python.org/downloads/> and run the installer.

⚠️ On the very first screen, **tick the box that says "Add python.exe to PATH"**
before clicking Install. This one checkbox is the only thing people get wrong.

> Python 3.14.6 (and newer 3.14.x) is fully supported. Older 3.10/3.11 also
> work, but 3.12+ is recommended for the best experience.

### 2. Start the bot

Open the bot folder and **double-click `run-bot.bat`**.

- The **first** time, it spends a few minutes setting itself up and downloading
  the text-reading (OCR) models. This needs internet. Let it finish.
- When you see it log in (a line like `Logged in as ...`), it's working. Go post
  a scoreboard screenshot in the scrim channel to test it.

A black window stays open while the bot runs. **Leave it open** — closing it
stops the bot. If the bot ever crashes, the launcher automatically restarts it
after 5 seconds.

That's it. Every time after this, you just double-click `run-bot.bat` again and
it starts right away.

---

## Keeping it running 24/7

**Stop your PC from sleeping** (the screen turning off is fine, the PC sleeping
is not):

Settings → System → Power → *Screen and sleep* → set **"When plugged in, put my
device to sleep after"** to **Never**.

**Optional — start the bot automatically when the PC boots**, so you don't have
to remember after a restart:

1. Right-click `run-bot.bat` → **Show more options** → **Create shortcut**.
2. Press `Win + R`, type `shell:startup`, press Enter. A folder opens.
3. Drag the shortcut into that folder.

Now the bot launches on its own every time Windows starts.

---

## Common questions

**Do I need to keep Discord open?** No. The bot connects on its own. You don't
even need to be at your PC.

**Will this slow down my games?** Only for a few seconds when someone posts a
scoreboard — reading the image briefly uses the CPU. Normal gaming is unaffected
the rest of the time.

**How do I stop the bot?** Close the black window. To start it again later,
double-click `run-bot.bat`.

**It says Python isn't installed / requirements failed.** Re-read step 1 — the
"Add python.exe to PATH" checkbox is almost always the cause. Uninstall Python,
reinstall it with that box ticked, and run the launcher again.

**Something else is wrong.** Send a photo of the black window (it shows the
error) to the person who set up the bot.

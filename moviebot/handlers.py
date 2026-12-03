from pyrogram import filters

import config
import db
import publisher
import tmdb
from pipeline import Job

HELP = (
    "🤖 Commands\n\n"
    "/auto on|off – Auto Picker (posts trending by itself)\n"
    "/autonow – run Auto Picker right now\n"
    "/skip Title – never auto-pick this title\n"
    "/post Title | Year – post a movie\n"
    "/series Title | Year | Season – post a series season\n"
    "/setupindex – create the pinned index (run once)\n"
    "/status – queue and post count\n"
    "/session – send a new userbot session"
)


def _args(text: str):
    parts = text.split(None, 1)
    if len(parts) < 2:
        return []
    return [p.strip() for p in parts[1].split("|")]


def _int(value):
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def register(bot, pipeline, picker, gate):
    owner = filters.private & filters.user(config.OWNER_ID)

    @bot.on_message(filters.command(["start", "help"]) & owner)
    async def _help(_, msg):
        await msg.reply(HELP)

    @bot.on_message(filters.command("addlicense") & owner)
    async def _add(_, msg):
        args = _args(msg.text)
        if not args or not args[0]:
            return await msg.reply("Usage: /addlicense Title | Year | note")
        year = _int(args[1]) if len(args) > 1 else None
        note = args[2] if len(args) > 2 else ""
        await db.add_license(args[0], year, note)
        await msg.reply(f"✅ Licensed: {args[0]}" + (f" ({year})" if year else " (any year)"))

    @bot.on_message(filters.command("removelicense") & owner)
    async def _remove(_, msg):
        args = _args(msg.text)
        if not args:
            return await msg.reply("Usage: /removelicense Title | Year")
        year = _int(args[1]) if len(args) > 1 else None
        done = await db.remove_license(args[0], year)
        await msg.reply("🗑 Removed." if done else "Not found in the list.")

    @bot.on_message(filters.command("licenses") & owner)
    async def _list(_, msg):
        items = await db.list_licenses()
        if not items:
            return await msg.reply("Licensed list is empty.")
        lines = [f"• {i['title']}" + (f" ({i['year']})" if i.get("year") else "") for i in items]
        await msg.reply("📄 Licensed list\n\n" + "\n".join(lines))

    @bot.on_message(filters.command("post") & owner)
    async def _post(_, msg):
        args = _args(msg.text)
        if not args or not args[0]:
            return await msg.reply("Usage: /post Title | Year")
        job = Job(title=args[0], year=_int(args[1]) if len(args) > 1 else None, kind="movie")
        await pipeline.enqueue(job)
        await msg.reply(f"⏳ Queued: {job.name()}")

    @bot.on_message(filters.command("series") & owner)
    async def _series(_, msg):
        args = _args(msg.text)
        if len(args) < 3 or not _int(args[2]):
            return await msg.reply("Usage: /series Title | Year | Season")
        job = Job(title=args[0], year=_int(args[1]), kind="tv", season=_int(args[2]))
        await pipeline.enqueue(job)
        await msg.reply(f"⏳ Queued: {job.name()}")

    @bot.on_message(filters.command("auto") & owner)
    async def _auto(_, msg):
        parts = msg.text.split()
        if len(parts) > 1 and parts[1].lower() in ("on", "off"):
            await db.set_meta("auto_on", parts[1].lower() == "on")
        state = "ON ✅" if await picker.enabled() else "OFF ⏸"
        await msg.reply(f"🤖 Auto Picker is {state}\nRuns every {config.AUTO_INTERVAL_MIN} min, "
                        f"up to {config.AUTO_PER_RUN} titles per run.")

    @bot.on_message(filters.command("autonow") & owner)
    async def _autonow(_, msg):
        await msg.reply("🔎 Checking what's trending…")
        picked = await picker.run_once()
        if not picked:
            await msg.reply("Nothing new to pick right now.")

    @bot.on_message(filters.command("skip") & owner)
    async def _skip(_, msg):
        args = _args(msg.text)
        if not args or not args[0]:
            return await msg.reply("Usage: /skip Title")
        await db.skip_title(args[0])
        await msg.reply(f"⏭ Auto Picker will skip: {args[0]}")

    @bot.on_message(filters.command("setupindex") & owner)
    async def _setup(_, msg):
        created = await publisher.setup_index(bot)
        await msg.reply("✅ Index created and pinned." if created else "Index already exists.")

    @bot.on_message(filters.command("status") & owner)
    async def _status(_, msg):
        total = await db.count_posts()
        userbot = "connected ✅" if pipeline.ready.is_set() else "waiting for session ⏳"
        await msg.reply(f"📊 Posts: {total}\n⏳ In queue: {pipeline.queue.qsize()}\n👤 Userbot: {userbot}\n{tmdb.health_text()}\n{pipeline.status_line()}")

    @bot.on_message(filters.command("session") & owner)
    async def _session(_, msg):
        await gate.ask()

    @bot.on_message(owner & (filters.document | (filters.text & ~filters.regex(r"^/"))), group=1)
    async def _incoming(_, msg):
        if gate.waiting:
            await gate.receive(msg)

    @bot.on_callback_query(filters.regex(r"^(retry|skip):(\d+)$") & filters.user(config.OWNER_ID))
    async def _buttons(_, query):
        action, job_id = query.matches[0].group(1), int(query.matches[0].group(2))
        job = pipeline.failed.pop(job_id, None)
        if not job:
            return await query.answer("This job is no longer pending.", show_alert=True)
        if action == "retry":
            await pipeline.enqueue(job)
            await query.answer("Retrying")
            await query.message.edit_reply_markup(None)
            await query.message.reply(f"🔁 Retrying {job.name()}")
        else:
            if job.auto:
                await db.skip_title(job.title)
            await query.answer("Skipped")
            await query.message.edit_reply_markup(None)

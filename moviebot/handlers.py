import asyncio
from pyrogram import filters
from pyrogram.types import ChatPrivileges

import channels
import config
import db
import logbuffer
import publisher
import searcher
import tmdb
from fileparse import pick_best
from pipeline import Job

HELP = (
    "🤖 Commands\n\n"
    "/auto on|off – Auto Picker (posts trending by itself)\n"
    "/autonow – run Auto Picker right now\n"
    "/skip Title – never auto-pick this title\n"
    "/post Title | Year – post a movie\n"
    "/test Title | Year – dry run: shows what the bot finds (posts nothing)\n"
    "/series Title | Year | Season – post a series season\n"
    "/setupchannels – create/fix both channels, make this bot admin, create the pinned index\n"
    "/channels – show the current channels\n"
    "/movechannels @content @index – switch to new channels and re-post everything from the database\n"
    "/reformat – rewrite all old posts in the current caption format\n"
    "/setupindex – create the pinned index only\n"
    "/resettried – forget which titles Auto Picker already tried, so it starts over\n"
    "/status – queue and post count\n"
    "/logs [lines] – recent bot logs (secrets masked)\n"
    "/check – is the bot admin in both channels?\n"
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


async def _ensure_channel(user, bot_id, username, title, about):
    """Finds the channel with this account, creates it if it does not exist, and makes the control bot admin."""
    chat, created = None, False
    try:
        chat = await user.get_chat(username)
    except Exception:
        chat = None
    if chat is None:
        try:
            chat = await user.create_channel(title, about)
        except Exception as e:
            return False, f"❌ @{username}: could not create the channel ({type(e).__name__})."
        try:
            await user.set_chat_username(chat.id, username)
        except Exception as e:
            try:
                await user.delete_channel(chat.id)
            except Exception:
                pass
            return False, (f"❌ @{username}: the username is not available ({type(e).__name__}). "
                           f"Set another one with MB_CONTENT_CHANNEL / MB_INDEX_CHANNEL.")
        created = True
    try:
        await user.promote_chat_member(chat.id, bot_id, privileges=ChatPrivileges(
            can_manage_chat=True, can_post_messages=True, can_edit_messages=True,
            can_delete_messages=True, can_invite_users=True, can_pin_messages=True))
    except Exception as e:
        return False, (f"❌ @{username}: found, but I could not make the bot admin ({type(e).__name__}). "
                       f"The userbot account must be the owner of this channel.")
    return True, f"✅ @{username}: {'created' if created else 'found'}, bot is admin."


def _next_round(picker):
    import time
    if picker.next_run and picker.next_run > time.time():
        return f"\n🤖 Next Auto Picker round in {int((picker.next_run - time.time()) // 60) + 1} min"
    return ""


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

    @bot.on_message(filters.command("test") & owner)
    async def _test(_, msg):
        args = _args(msg.text)
        if not args or not args[0]:
            return await msg.reply("Usage: /test Title | Year")
        if not pipeline.ready.is_set():
            return await msg.reply("Userbot is not connected yet. Send /session.")
        title, year = args[0], (_int(args[1]) if len(args) > 1 else None)
        steps = []
        wait = await msg.reply(f"🔎 Testing {title}…")
        bots = sorted(await searcher._bots_in_group(pipeline.user))
        try:
            options = await searcher.search(pipeline.user, title, year, steps.append)
        except searcher.SearchSilent:
            return await wait.edit_text(
                f"🔇 No bot answered in the group.\nBots seen in the group: {', '.join(bots) or 'none found'}\n"
                f"Last query: {steps[-1] if steps else '-'}")
        best = pick_best(options, title, year)
        lines = [f"🔎 {title}" + (f" ({year})" if year else ""),
                 f"Bots in group: {', '.join(bots) or 'unknown'}",
                 f"Queries: {len(steps)} (last: {steps[-1] if steps else '-'})",
                 f"Files seen: {len(options)}"]
        for quality in (480, 720, 1080):
            opt = best.get(quality)
            lines.append(f"{quality}p: " + (f"✅ {opt.label[:70]}" if opt else "❌ none"))
        if not best and options:
            lines.append("\nFirst files seen (none matched the title):")
            lines += [f"• {o.label[:70]}" for o in options[:5]]
        await wait.edit_text("\n".join(lines))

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
        picked = await picker.run_until_found()
        if not picked:
            await msg.reply("Nothing new to pick right now.")

    @bot.on_message(filters.command("skip") & owner)
    async def _skip(_, msg):
        args = _args(msg.text)
        if not args or not args[0]:
            return await msg.reply("Usage: /skip Title")
        await db.skip_title(args[0])
        await msg.reply(f"⏭ Auto Picker will skip: {args[0]}")

    @bot.on_message(filters.command("setupchannels") & owner)
    async def _setup_channels(_, msg):
        if not pipeline.ready.is_set():
            return await msg.reply("Userbot is not connected yet. Send /session first.")
        wait = await msg.reply("⏳ Setting up the channels…")
        me = await bot.get_me()
        lines, ok_all = [], True
        for username, title, about in (
            (config.CONTENT_CHANNEL, "Movies & Series", "Latest movies and series. Find any post number in the index channel."),
            (config.INDEX_CHANNEL, "Movies & Series Index", "Pinned index of every post number."),
        ):
            ok, text = await _ensure_channel(pipeline.user, me.id, username, title, about)
            ok_all &= ok
            lines.append(text)
        if ok_all:
            try:
                created = await publisher.setup_index(bot)
                lines.append("✅ Index created and pinned." if created else "✅ Index already exists.")
            except Exception as e:
                lines.append(f"❌ Index could not be created ({type(e).__name__}). Send /check, then /setupindex.")
            await pipeline.flush_waiting()
        await wait.edit_text("\n".join(lines))

    @bot.on_message(filters.command("resettried") & owner)
    async def _reset_tried(_, msg):
        count = await db.clear_tried()
        await db.set_meta("auto_depth", 0)
        await msg.reply(f"♻️ Forgot {count} tried titles. Send /autonow to start again.")

    @bot.on_message(filters.command("channels") & owner)
    async def _channels(_, msg):
        await msg.reply(f"📣 Content: @{config.CONTENT_CHANNEL}\n📚 Index: @{config.INDEX_CHANNEL}\n"
                        f"📊 Posts saved in the database: {await db.count_posts()}")

    @bot.on_message(filters.command("reformat") & owner)
    async def _reformat(_, msg):
        note = await msg.reply("✏️ Editing posts…")

        async def run():
            async with pipeline.publish_lock:
                done, failed, total = await channels.reformat_all(bot, note.edit_text)
            await msg.reply(f"✅ Edited {done} of {total} posts." + (f"\n⚠️ {failed} failed (see /logs)." if failed else ""))

        asyncio.create_task(run())

    @bot.on_message(filters.command("movechannels") & owner)
    async def _move(_, msg):
        names = [w.lstrip("@") for w in msg.text.split()[1:3]]
        if len(names) != 2:
            return await msg.reply("Usage: /movechannels @newcontent @newindex")
        if not pipeline.ready.is_set():
            return await msg.reply("Userbot is not connected yet. Send /session first.")
        note = await msg.reply("⏳ Setting up the new channels…")
        old = (config.CONTENT_CHANNEL, config.INDEX_CHANNEL)
        await db.save_channels(*names)
        me = await bot.get_me()
        ok_all, lines = True, []
        for username, title, about in (
            (names[0], "Movies & Series", "Latest movies and series. Find any post number in the index channel."),
            (names[1], "Movies & Series Index", "Pinned index of every post number."),
        ):
            ok, text = await _ensure_channel(pipeline.user, me.id, username, title, about)
            ok_all &= ok
            lines.append(text)
        if not ok_all:
            await db.save_channels(*old)  # nothing changed
            return await note.edit_text("\n".join(lines) + "\n\nNothing was moved. The old channels are still in use.")
        await note.edit_text("\n".join(lines) + "\n\n📦 Moving all posts…")

        async def run():
            async with pipeline.publish_lock:
                done, failed, total = await channels.move_all(bot, note.edit_text)
            await msg.reply(f"✅ Moved {done} of {total} posts to @{names[0]}, index is at @{names[1]}."
                            + (f"\n⚠️ {failed} failed (see /logs)." if failed else ""))
            await pipeline.flush_waiting()

        asyncio.create_task(run())

    @bot.on_message(filters.command("setupindex") & owner)
    async def _setup(_, msg):
        created = await publisher.setup_index(bot)
        await msg.reply("✅ Index created and pinned." if created else "Index already exists.")

    @bot.on_message(filters.command("status") & owner)
    async def _status(_, msg):
        total = await db.count_posts()
        userbot = "connected ✅" if pipeline.ready.is_set() else "waiting for session ⏳"
        await msg.reply(f"📊 Posts: {total}\n⏳ In queue: {pipeline.queue.qsize()}\n👤 Userbot: {userbot}\n{tmdb.health_text()}\n{pipeline.status_line()}{_next_round(picker)}")

    @bot.on_message(filters.command("check") & owner)
    async def _check(_, msg):
        problems = await publisher.channel_report(bot)
        await msg.reply("\n".join(problems) if problems else
                        f"✅ Bot can post in @{config.CONTENT_CHANNEL} and manage @{config.INDEX_CHANNEL}.")
        if not problems:
            await pipeline.flush_waiting()

    @bot.on_message(filters.command("logs") & owner)
    async def _logs(_, msg):
        parts = msg.text.split()
        count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 40
        text = logbuffer.tail(min(count, 500))
        if not text:
            return await msg.reply("No log lines yet.")
        for start in range(0, len(text), 3800):  # Telegram message limit
            await msg.reply(text[start:start + 3800])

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

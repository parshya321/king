import asyncio
import logging

from pyrogram import Client, idle

import config
import db
from autopicker import AutoPicker
from gate import SessionGate
from handlers import register
import logbuffer
from pipeline import Pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logbuffer.install()
log = logging.getLogger("main")


async def watchdog(pipeline, gate):
    """Pings Telegram through the userbot. If it stops answering, the connection is rebuilt."""
    fails = 0
    while True:
        await asyncio.sleep(45)
        if not pipeline.ready.is_set() or not pipeline.user:
            fails = 0
            continue
        try:
            await asyncio.wait_for(pipeline.user.get_me(), 25)
            fails = 0
        except Exception as e:
            fails += 1
            log.warning("Userbot health check failed (%s): %s/2", type(e).__name__, fails)
            if fails >= 2:
                fails = 0
                await gate.reconnect()


async def main():
    bot = Client("controlbot", api_id=config.API_ID, api_hash=config.API_HASH,
                 bot_token=config.BOT_TOKEN, in_memory=True)

    pipeline = Pipeline(None, bot)
    picker = AutoPicker(pipeline)
    gate = SessionGate(bot, pipeline)
    register(bot, pipeline, picker, gate)
    pipeline.reconnect = gate.reconnect

    try:
        await db.load_channels()  # channels saved in MongoDB win over the variables
    except Exception as e:
        log.warning("Could not load saved channels: %s", e)
    await bot.start()
    log.info("Control bot running")
    try:
        await bot.send_message(config.OWNER_ID, "✅ Bot is online. Send /help")
    except Exception as e:
        log.warning("Could not message owner (send /start to the bot first): %s", e)

    try:
        import publisher
        problems = await publisher.channel_report(bot)
        if problems:
            await bot.send_message(config.OWNER_ID, "⚠️ Channel setup:\n" + "\n".join(problems)
                                   + "\n\nFix it, then send /check.")
    except Exception as e:
        log.warning("Channel check failed: %s", e)

    await gate.boot()
    worker = asyncio.create_task(pipeline.run())
    auto = asyncio.create_task(picker.loop())
    health = asyncio.create_task(watchdog(pipeline, gate))
    held = asyncio.create_task(pipeline.waiting_loop())

    await idle()
    worker.cancel()
    auto.cancel()
    health.cancel()
    held.cancel()
    if pipeline.user:
        await pipeline.user.stop()
    await bot.stop()


if __name__ == "__main__":
    asyncio.run(main())

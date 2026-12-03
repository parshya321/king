import asyncio
import logging

from pyrogram import Client, idle

import config
from autopicker import AutoPicker
from gate import SessionGate
from handlers import register
import logbuffer
from pipeline import Pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logbuffer.install()
log = logging.getLogger("main")


async def main():
    bot = Client("controlbot", api_id=config.API_ID, api_hash=config.API_HASH,
                 bot_token=config.BOT_TOKEN, in_memory=True)

    pipeline = Pipeline(None, bot)
    picker = AutoPicker(pipeline)
    gate = SessionGate(bot, pipeline)
    register(bot, pipeline, picker, gate)

    await bot.start()
    log.info("Control bot running")
    try:
        await bot.send_message(config.OWNER_ID, "✅ Bot is online. Send /help")
    except Exception as e:
        log.warning("Could not message owner (send /start to the bot first): %s", e)

    await gate.boot()
    worker = asyncio.create_task(pipeline.run())
    auto = asyncio.create_task(picker.loop())

    await idle()
    worker.cancel()
    auto.cancel()
    if pipeline.user:
        await pipeline.user.stop()
    await bot.stop()


if __name__ == "__main__":
    asyncio.run(main())

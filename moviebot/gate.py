"""Starts the userbot from the saved session, or asks the owner to send one."""
import asyncio
import io
import logging
import time

from pyrogram import Client

import config
import sessions

log = logging.getLogger(__name__)

ASK_TEXT = (
    "📂 SESSION NEEDED\n\n"
    "Send your userbot session here:\n"
    "• a .session file (Pyrogram or Telethon),\n• a .txt file holding a Pyrogram session string, or\n"
    "• a Pyrogram session string as text\n\n"
    "It's stored encrypted, and I'll delete your message right after."
)


class SessionGate:
    def __init__(self, bot, pipeline):
        self.bot = bot
        self.pipeline = pipeline
        self.waiting = False
        self._lock = asyncio.Lock()
        self._last_ok = 0.0

    async def boot(self):
        saved = await sessions.load()
        if saved:
            for attempt in range(3):  # a short network hiccup should not throw the session away
                if await self.try_start(saved, quiet=True):
                    return
                await asyncio.sleep(5)
        await self.ask()

    async def ask(self):
        self.waiting = True
        await self.pipeline.notify(ASK_TEXT)

    async def try_start(self, session_string: str, quiet=False, announce=True) -> bool:
        user = Client("userbot", api_id=config.API_ID, api_hash=config.API_HASH,
                      session_string=session_string, in_memory=True, no_updates=True)
        try:
            await user.start()
            me = await user.get_me()
        except Exception as e:
            log.warning("Userbot session failed: %s", e)
            try:
                await user.stop()
            except Exception:
                pass
            if not quiet:
                await self.pipeline.notify(f"❌ That session didn't work: {e}")
            return False

        try:
            await user.storage.user_id(me.id)
            session_string = await user.export_session_string()
        except Exception as e:
            log.info("Could not refresh session string: %s", e)
        await sessions.save(session_string)

        async for _ in user.get_dialogs(limit=300):
            pass

        old = self.pipeline.user
        self.pipeline.user = user
        self.pipeline.ready.set()
        self.waiting = False
        if old:
            try:
                await asyncio.wait_for(old.stop(), 15)  # a dead connection can hang here
            except Exception:
                pass
        self._last_ok = time.monotonic()
        if announce:
            name = me.first_name + (f" (@{me.username})" if me.username else "")
            await self.pipeline.notify(f"✅ Userbot connected: {name}")
        return True

    async def reconnect(self) -> bool:
        """Rebuilds the userbot connection from the saved session (used when Telegram drops us)."""
        async with self._lock:
            if self.pipeline.ready.is_set() and time.monotonic() - self._last_ok < 20:
                return True  # someone just did it
            self.pipeline.ready.clear()
            saved = await sessions.load()
            if not saved:
                await self.ask()
                return False
            for attempt in range(4):
                if await self.try_start(saved, quiet=True, announce=False):
                    log.info("Userbot reconnected")
                    return True
                await asyncio.sleep(10 * (attempt + 1))
            await self.pipeline.notify("❌ Could not reconnect the userbot to Telegram. Will keep trying.")
            return False

    async def receive(self, msg):
        try:
            if msg.document:
                try:
                    buf = await msg.download(in_memory=True)
                    raw = bytes(buf.getbuffer()) if isinstance(buf, io.BytesIO) else open(buf, "rb").read()
                except TypeError:
                    path = await msg.download()
                    raw = open(path, "rb").read()
                session_string = sessions.from_file(raw)
            else:
                session_string = sessions.normalize(msg.text or "")
        except Exception as e:
            await msg.reply(f"❌ {e}")
            return
        finally:
            try:
                await msg.delete()
            except Exception:
                pass
        await msg.reply("⏳ Checking session…")
        if not await self.try_start(session_string):
            await self.ask()

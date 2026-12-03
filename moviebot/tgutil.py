import asyncio
import logging
import time

from pyrogram.errors import FloodWait

log = logging.getLogger(__name__)


async def safe(fn, *args, **kwargs):
    """Runs a Telegram call and waits out FloodWait instead of crashing."""
    for _ in range(3):
        try:
            return await fn(*args, **kwargs)
        except FloodWait as e:
            wait = int(getattr(e, "value", 5) or 5) + 1
            log.warning("FloodWait %ss on %s", wait, getattr(fn, "__name__", fn))
            await asyncio.sleep(wait)
    return await fn(*args, **kwargs)


async def latest_id(client, chat) -> int:
    try:
        async for msg in client.get_chat_history(chat, limit=1):
            return msg.id
    except Exception as e:
        log.warning("Could not read history of %s: %s", chat, e)
    return 0


async def wait_for(client, chat, predicate, after_id: int, timeout: float, poll: float = 2.0):
    """Polls a chat until messages newer than after_id match predicate. Oldest first."""
    end = time.monotonic() + timeout
    while True:
        found = []
        async for msg in client.get_chat_history(chat, limit=30):
            if msg.id <= after_id:
                break
            if predicate(msg):
                found.append(msg)
        if found or time.monotonic() >= end:
            return sorted(found, key=lambda m: m.id)
        await asyncio.sleep(poll)

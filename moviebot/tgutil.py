import asyncio
import logging
import time

from pyrogram.errors import FloodWait

log = logging.getLogger(__name__)


NET_ERRORS = (ConnectionError, OSError, asyncio.TimeoutError)


NET_TIMEOUT = 45


async def safe(fn, *args, **kwargs):
    """Runs a Telegram call. Waits out FloodWait. A dead connection fails fast (Pyrogram alone would
    retry for minutes) so the pipeline can reconnect the userbot and run the job again."""
    for attempt in range(4):
        try:
            return await asyncio.wait_for(fn(*args, **kwargs), NET_TIMEOUT)
        except FloodWait as e:
            wait = int(getattr(e, "value", 5) or 5) + 1
            log.warning("FloodWait %ss on %s", wait, getattr(fn, "__name__", fn))
            await asyncio.sleep(wait)
        except NET_ERRORS as e:
            log.warning("Connection problem (%s) on %s, attempt %s", e, getattr(fn, "__name__", fn), attempt + 1)
            if attempt >= 1:
                raise
            await asyncio.sleep(3)
    return await asyncio.wait_for(fn(*args, **kwargs), NET_TIMEOUT)


async def latest_id(client, chat) -> int:
    async def read():
        async for msg in client.get_chat_history(chat, limit=1):
            return msg.id
        return 0
    try:
        return await asyncio.wait_for(read(), 30)
    except NET_ERRORS:
        raise  # a dead connection must not look like "empty chat" (we would pick up old files)
    except Exception as e:
        log.warning("Could not read history of %s: %s", chat, e)
        return 0


async def wait_for(client, chat, predicate, after_id: int, timeout: float, poll: float = 1.0):
    """Polls a chat until messages newer than after_id match predicate. Oldest first.
    If Telegram stops answering twice in a row, the connection error is raised so the job can be rerun."""
    end = time.monotonic() + timeout
    bad = 0

    async def scan():
        found = []
        async for msg in client.get_chat_history(chat, limit=30):
            if msg.id <= after_id:
                break
            if predicate(msg):
                found.append(msg)
        return found

    while True:
        found = []
        try:
            found = await asyncio.wait_for(scan(), 30)
            bad = 0
        except NET_ERRORS as e:
            bad += 1
            log.warning("Connection problem while polling %s: %s (%s)", chat, type(e).__name__, bad)
            if bad >= 2:
                raise
            await asyncio.sleep(3)
        if found or time.monotonic() >= end:
            return sorted(found, key=lambda m: m.id)
        await asyncio.sleep(poll)


async def click(client, chat_id, msg_id, data, timeout=10):
    """Presses an inline button once. Never retried: many bots do not answer the click, and every
    retry would make them send the file again. Returns the answer, or None if there was none."""
    for _ in range(2):
        try:
            return await client.request_callback_answer(chat_id, msg_id, data, timeout=timeout)
        except FloodWait as e:
            await asyncio.sleep(int(getattr(e, "value", 5) or 5) + 1)
        except Exception as e:
            log.info("Button click gave: %s", e)
            return None
    return None

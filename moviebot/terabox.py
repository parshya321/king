"""Forwards files to the TeraBox bot and collects the share links as they arrive."""
import asyncio
import logging
import re
import time

import config
from tgutil import NET_ERRORS, safe

log = logging.getLogger(__name__)

LINK_RE = re.compile(r"https?://[^\s]*tera[^\s]*/s/[A-Za-z0-9_-]+", re.I)


def _link_in(msg):
    text = msg.text or msg.caption or ""
    match = LINK_RE.search(str(text))
    if match:
        return match.group(0)
    for entity in (getattr(msg, "entities", None) or getattr(msg, "caption_entities", None) or []):
        link = getattr(entity, "url", None)
        if link and LINK_RE.search(link):
            return LINK_RE.search(link).group(0)
    return None


async def send(user, file_msg):
    """Forwards the file and returns right away (the TeraBox bot can be slow)."""
    try:
        forwarded = await safe(file_msg.forward, config.TERABOX_BOT)
        return forwarded.id
    except Exception as e:
        log.error("Could not forward file to TeraBox bot: %s", e)
        return None


async def collect(get_user, sent: dict, timeout: float, poll: float = 6.0) -> dict:
    """sent = {quality: forwarded_message_id}. Waits until every link arrived or time is up.
    get_user() returns the current userbot, so a reconnect in between is picked up."""
    links = {}
    if not sent:
        return links
    by_id = {fid: q for q, fid in sent.items()}
    first = min(sent.values())
    end = time.monotonic() + timeout
    while True:
        unmatched = []
        try:
            async for msg in get_user().get_chat_history(config.TERABOX_BOT, limit=60):
                if msg.id <= first:
                    break
                link = _link_in(msg)
                if not link:
                    continue
                quality = by_id.get(msg.reply_to_message_id)
                if quality:
                    links.setdefault(quality, link)
                else:
                    unmatched.append((msg.id, link))
        except NET_ERRORS as e:
            log.warning("Connection problem while waiting for links: %s", e)
        if unmatched:  # bot did not reply to our message: hand out in order
            pending = [q for q, _ in sorted(sent.items(), key=lambda kv: kv[1]) if q not in links]
            for (_, link), quality in zip(sorted(unmatched), pending):
                links.setdefault(quality, link)
        if len(links) >= len(sent) or time.monotonic() >= end:
            return links
        await asyncio.sleep(poll)

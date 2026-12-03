"""Forwards a file to the TeraBox bot and reads back the share link."""
import logging
import re

import config
from tgutil import safe, wait_for

log = logging.getLogger(__name__)

LINK_RE = re.compile(r"https?://[^\s]*tera[^\s]*/s/[A-Za-z0-9_-]+", re.I)


def _has_link(msg) -> bool:
    return bool(msg.text and LINK_RE.search(msg.text))


async def get_link(user, file_msg):
    try:
        forwarded = await safe(file_msg.forward, config.TERABOX_BOT)
    except Exception as e:
        log.error("Could not forward file to TeraBox bot: %s", e)
        return None

    replies = await wait_for(user, config.TERABOX_BOT, _has_link, forwarded.id, config.LINK_TIMEOUT, poll=5)
    for msg in replies:
        if msg.reply_to_message_id == forwarded.id:
            return LINK_RE.search(msg.text).group(0)
    if replies:
        return LINK_RE.search(replies[0].text).group(0)
    return None

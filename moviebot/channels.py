"""Rewrites old posts into the current format and moves everything to new channels (all data is in MongoDB)."""
import asyncio
import logging

import db
import publisher
import tmdb

log = logging.getLogger(__name__)


def _links(post):
    return {int(q): url for q, url in (post.get("links") or {}).items()}


async def reformat_all(bot, progress):
    """Edits every live post to the current caption format."""
    posts = await db.all_posts()
    done = failed = 0
    for post in posts:
        try:
            info = await tmdb.lookup(post["title"], post.get("year"), post.get("kind", "movie"))
            await publisher.edit_content(bot, post["msg_id"], post["number"], info, _links(post),
                                         post.get("kind", "movie"), post.get("season"))
            done += 1
        except Exception as e:
            failed += 1
            log.warning("Reformat failed for post %s: %s", post["number"], e)
        if (done + failed) % 10 == 0:
            await progress(f"✏️ Editing posts… {done + failed}/{len(posts)}")
        await asyncio.sleep(1.5)
    return done, failed, len(posts)


async def move_all(bot, progress):
    """Posts every saved post again, in the same order with the same numbers, into the (new) content channel,
    then builds a fresh index in the (new) index channel."""
    posts = await db.all_posts()
    await db.set_meta(publisher.INDEX_KEY, None)
    await publisher.setup_index(bot)
    done = failed = 0
    for post in posts:
        try:
            info = await tmdb.lookup(post["title"], post.get("year"), post.get("kind", "movie"))
            msg_id = await publisher.post_content(bot, post["number"], info, _links(post),
                                                  post.get("kind", "movie"), post.get("season"))
            await db.update_post_msg(post["number"], msg_id)
            done += 1
        except Exception as e:
            failed += 1
            log.warning("Move failed for post %s: %s", post["number"], e)
        if (done + failed) % 10 == 0:
            await progress(f"📦 Moving posts… {done + failed}/{len(posts)}")
        await asyncio.sleep(3)
    blocks = {}
    for post in posts:
        blocks[publisher._block_start(post["number"])] = post["number"]
    for number in blocks.values():
        await publisher.add_to_index(bot, number)
    return done, failed, len(posts)

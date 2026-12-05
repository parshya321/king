"""Control bot side: posts to the content channel and keeps the index channel updated."""
import html
import logging

from pyrogram.enums import ParseMode
from pyrogram.errors import MessageNotModified

import config
import db
from tgutil import safe

log = logging.getLogger(__name__)

INDEX_KEY = "index"
BLOCK = config.BLOCK_SIZE


def content_url(msg_id: int) -> str:
    return f"https://t.me/{config.CONTENT_CHANNEL}/{msg_id}"


def index_url(msg_id: int) -> str:
    return f"https://t.me/{config.INDEX_CHANNEL}/{msg_id}"


def build_caption(number, info, links, kind="movie", season=None) -> str:
    name = html.escape(info["title"])
    if season:
        name += f" Season {season}"
    name += " Series" if kind == "tv" else " Movie"
    if info.get("year"):
        name += f" ({info['year']})"
    lines = [f"🎥 <b>{name}</b>"]
    extra = []
    if info.get("rating"):
        extra.append(f"⭐ {info['rating']}")
    if info.get("genres"):
        extra.append("🎭 " + ", ".join(html.escape(g) for g in info["genres"]))
    if extra:
        lines.append(" | ".join(extra))
    lines += [f"🔢 Post #{number}", "",
              "🍿 Full Original Movie Download 🔗", "",
              "➡ First Sign-up On Terabox Then Watch Full Movies.....🔥"]
    for q in (480, 720, 1080):
        if q in links:
            lines += ["", f"📥{q}P : {html.escape(links[q])}"]
    return "\n".join(lines)


async def edit_content(bot, msg_id, number, info, links, kind="movie", season=None):
    """Rewrites the caption of a live post (photo posts have a caption, text-only posts have text)."""
    caption = build_caption(number, info, links, kind, season)
    try:
        await safe(bot.edit_message_caption, config.CONTENT_CHANNEL, msg_id, caption, parse_mode=ParseMode.HTML)
    except MessageNotModified:
        pass
    except Exception:
        try:
            await safe(bot.edit_message_text, config.CONTENT_CHANNEL, msg_id, caption, parse_mode=ParseMode.HTML)
        except MessageNotModified:
            pass


async def post_content(bot, number, info, links, kind="movie", season=None) -> int:
    caption = build_caption(number, info, links, kind, season)
    if info.get("banner"):
        try:
            msg = await safe(bot.send_photo, config.CONTENT_CHANNEL, info["banner"],
                             caption=caption, parse_mode=ParseMode.HTML)
            return msg.id
        except Exception as e:
            log.warning("Banner failed, posting text only: %s", e)
    msg = await safe(bot.send_message, config.CONTENT_CHANNEL, caption, parse_mode=ParseMode.HTML)
    return msg.id


def _block_start(number: int) -> int:
    return ((number - 1) // BLOCK) * BLOCK + 1


def render_block(start: int, items) -> str:
    head = f"📂 <b>POSTS {start}–{start + BLOCK - 1}</b>\n\n"
    cells = [f'<a href="{content_url(p["msg_id"])}">{p["number"]}</a>' for p in items]
    rows = ["   ".join(cells[i:i + 5]) for i in range(0, len(cells), 5)]
    return head + ("\n".join(rows) if rows else "Coming soon…")


def render_master(blocks) -> str:
    lines = ["🎬 <b>ALL POSTS</b>", "", "Tap a range, then tap your post number 👇", ""]
    for block in sorted(blocks, key=lambda b: b["start"]):
        lines.append(f'📂 <a href="{index_url(block["msg_id"])}">{block["start"]}–{block["start"] + BLOCK - 1}</a>')
    if not blocks:
        lines.append("No posts yet.")
    return "\n".join(lines)


async def _edit(bot, msg_id, text):
    try:
        try:
            await safe(bot.edit_message_text, config.INDEX_CHANNEL, msg_id, text,
                       parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        except TypeError:
            await safe(bot.edit_message_text, config.INDEX_CHANNEL, msg_id, text, parse_mode=ParseMode.HTML)
    except MessageNotModified:
        pass


async def setup_index(bot) -> bool:
    if await db.get_meta(INDEX_KEY):
        return False
    msg = await safe(bot.send_message, config.INDEX_CHANNEL, render_master([]), parse_mode=ParseMode.HTML)
    try:
        await bot.pin_chat_message(config.INDEX_CHANNEL, msg.id, disable_notification=True)
    except Exception as e:
        log.warning("Could not pin index message: %s", e)
    await db.set_meta(INDEX_KEY, {"master_id": msg.id, "blocks": []})
    return True


async def add_to_index(bot, number: int):
    state = await db.get_meta(INDEX_KEY)
    if not state:
        await setup_index(bot)
        state = await db.get_meta(INDEX_KEY)
    start = _block_start(number)
    block = next((b for b in state["blocks"] if b["start"] == start), None)
    if not block:
        msg = await safe(bot.send_message, config.INDEX_CHANNEL, render_block(start, []), parse_mode=ParseMode.HTML)
        block = {"start": start, "msg_id": msg.id}
        state["blocks"].append(block)
        await db.set_meta(INDEX_KEY, state)
        await _edit(bot, state["master_id"], render_master(state["blocks"]))
    items = await db.posts_in_range(start, start + BLOCK - 1)
    await _edit(bot, block["msg_id"], render_block(start, items))


async def channel_report(bot) -> list:
    """Checks that the control bot can post in the content channel and edit/pin in the index channel."""
    problems = []
    for name, need in ((config.CONTENT_CHANNEL, "can_post_messages"), (config.INDEX_CHANNEL, "can_edit_messages")):
        try:
            member = await bot.get_chat_member(name, "me")
        except Exception as e:
            problems.append(f"❌ @{name}: bot cannot see it ({type(e).__name__}). Add the bot as admin.")
            continue
        status = str(getattr(member.status, "name", member.status)).upper()
        if "ADMIN" not in status and "OWNER" not in status:
            problems.append(f"❌ @{name}: bot is not an admin.")
            continue
        privileges = getattr(member, "privileges", None)
        if privileges is not None and getattr(privileges, need, True) is False:
            problems.append(f"❌ @{name}: admin but missing '{need.replace('can_', '').replace('_', ' ')}' permission.")
    return problems

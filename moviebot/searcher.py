"""Userbot side: searches your movie bot in the search group and collects the files."""
import asyncio
import html
import logging
import re
import time
from urllib.parse import parse_qs, urlparse

import config
from fileparse import FileOption, parse_option
from tgutil import click, latest_id, safe, wait_for

log = logging.getLogger(__name__)

MAX_PAGES = 5
_NEXT_HINTS = ("next", "⏩", "➡", "»", "→", "▶", "⏭", "›", ">")
_PREV_HINTS = ("prev", "back", "⏪", "⬅", "«", "←", "◀", "⏮", "‹", "<")
_ANCHOR_RE = re.compile(r'<a href="([^"]+)">(.*?)</a>', re.S)
_TAG_RE = re.compile(r"<[^>]+>")


def _looks_like_file(text: str) -> bool:
    return bool(re.search(r"\d\s*(MB|GB)|(480|720|1080)\s*p", text, re.I))


def _inline_buttons(msg):
    markup = getattr(msg, "reply_markup", None)
    for row in getattr(markup, "inline_keyboard", None) or []:
        for button in row:
            yield button


def _from_my_bot(msg) -> bool:
    """Any bot in the search group (the owner keeps only their own bots there).
    MB_SEARCH_BOTS=a,b limits it to those usernames."""
    user = msg.from_user
    if not (user and user.is_bot):
        return False
    return not config.SEARCH_BOTS or (user.username or "").lower() in config.SEARCH_BOTS


def _has_results(msg) -> bool:
    if not _from_my_bot(msg):
        return False
    if any(_looks_like_file(b.text or "") for b in _inline_buttons(msg)):
        return True
    body = msg.text or msg.caption
    return bool(body and _ANCHOR_RE.search(getattr(body, "html", "") or ""))


def _options_from(msg) -> list:
    bot = msg.from_user.username if msg.from_user else None
    out = []
    for button in _inline_buttons(msg):
        text = button.text or ""
        if not _looks_like_file(text):
            continue
        if button.callback_data:
            src = {"kind": "callback", "chat_id": msg.chat.id, "msg_id": msg.id,
                   "data": button.callback_data, "bot": bot, "text": text}
        elif button.url:
            src = {"kind": "url", "url": button.url, "bot": bot}
        else:
            continue
        out.append(parse_option(text, src))
    body = msg.text or msg.caption
    for url, inner in _ANCHOR_RE.findall(getattr(body, "html", "") or ""):
        text = html.unescape(_TAG_RE.sub("", inner))
        if _looks_like_file(text):
            out.append(parse_option(text, {"kind": "url", "url": html.unescape(url), "bot": bot}))
    return out


def _nav_button(msg, hints):
    for button in _inline_buttons(msg):
        text = (button.text or "").lower()
        if button.callback_data and not _looks_like_file(text) and any(h in text for h in hints):
            return button
    return None


def _next_button(msg):
    return _nav_button(msg, _NEXT_HINTS)


async def _fresh_data(user, src):
    """The results message changes when pages are turned, so the saved button data can be stale
    (DATA_INVALID). Finds the same button on the message as it is now, turning pages if needed."""
    label = (src.get("text") or "").strip()
    if not label:
        return src["data"]
    msg = await user.get_messages(src["chat_id"], src["msg_id"])
    button = next((b for b in _inline_buttons(msg) if b.callback_data and (b.text or "").strip() == label), None)
    if button:
        return button.callback_data
    seen = [(b.text or "")[:18] for b in _inline_buttons(msg)]
    log.info("Button not on the current page, turning pages. Buttons now: %s", seen[-6:])
    for name, hints in (("back", _PREV_HINTS), ("forward", _NEXT_HINTS)):  # first page first, then forward
        for _ in range(MAX_PAGES):
            nav = _nav_button(msg, hints)
            if not nav:
                break
            await click(user, msg.chat.id, msg.id, nav.callback_data, timeout=4)
            await asyncio.sleep(2)
            msg = await user.get_messages(src["chat_id"], src["msg_id"])
            button = next((b for b in _inline_buttons(msg)
                           if b.callback_data and (b.text or "").strip() == label), None)
            if button:
                log.info("Found the button after turning pages %s", name)
                return button.callback_data
    log.info("Button '%s' not found on any page", label[:40])
    return src["data"]


async def _collect(user, messages) -> list:
    found = {}
    for msg in messages:
        page = msg
        for _ in range(MAX_PAGES):
            for opt in _options_from(page):
                found.setdefault(opt.label, opt)
            nxt = _next_button(page)
            if not nxt:
                break
            await click(user, page.chat.id, page.id, nxt.callback_data)
            await asyncio.sleep(2)
            page = await user.get_messages(page.chat.id, page.id)
    return list(found.values())


_NOT_FOUND_RE = re.compile(r"not added|not found|no (?:movie|result|file)|couldn.?t find|did not match|can.?t find", re.I)


def _is_not_found(msg) -> bool:
    if not _from_my_bot(msg):
        return False
    return bool(_NOT_FOUND_RE.search(str(msg.text or msg.caption or "")))


def query_variants(title: str, year=None) -> list:
    """Different ways to ask the movie bot, best first. Results are checked against the real title later."""
    base = re.sub(r"\s+", " ", title).strip()
    seen, out = set(), []

    def add(text):
        text = re.sub(r"\s+", " ", text or "").strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)

    if year:
        add(f"{base} {year}")
    add(base)
    clean = re.sub(r"[^\w\s]", " ", base.replace("&", " and "))
    add(clean)
    short = re.split(r"\s*:\s*|\s+[-–—]\s+", base)[0]
    add(short)
    if re.match(r"(?i)the\s+", base):
        add(re.sub(r"(?i)^the\s+", "", base))
    words = clean.split()
    if len(words) > 3:
        add(" ".join(words[:3]))
    if year:
        add(f"{short} {year}")
    return out[:8]


_bots_cache = {"at": 0.0, "names": set()}


async def _bots_in_group(user) -> set:
    """Usernames of the bots in the search group (cached), so we know whose answer to wait for."""
    if time.monotonic() - _bots_cache["at"] < 600 and _bots_cache["names"]:
        return _bots_cache["names"]
    names = set()
    try:
        from pyrogram.enums import ChatMembersFilter
        async for member in user.get_chat_members(config.SEARCH_GROUP, filter=ChatMembersFilter.BOTS):
            if member.user and member.user.username:
                names.add(member.user.username.lower())
    except Exception as e:
        log.info("Could not list the bots of the group: %s", e)
    _bots_cache.update(at=time.monotonic(), names=names)
    return names


async def _wait_for_bots(user, sent_id):
    """Returns as soon as every bot of the group answered (results or 'not added'). If one bot stays
    quiet, the others are not held up for more than a few seconds."""
    wanted = set(config.SEARCH_BOTS) or await _bots_in_group(user)
    end = time.monotonic() + config.SEARCH_TIMEOUT
    first = None
    while True:
        answers = await wait_for(user, config.SEARCH_GROUP,
                                 lambda m: _has_results(m) or _is_not_found(m), sent_id, 1)
        now = time.monotonic()
        if answers and first is None:
            first = now
        names = {(m.from_user.username or "").lower() for m in answers}
        if answers and ((wanted and names >= wanted) or now - first >= 4):
            return answers
        if now >= end:
            return answers
        await asyncio.sleep(1)


class SearchSilent(Exception):
    """The movie bot did not answer at all (not even 'not added')."""


async def search(user, title: str, year=None, on_step=None) -> list:
    variants = query_variants(title, year)
    silent = 0
    for number, query in enumerate(variants, 1):
        if on_step:
            on_step(f"searching '{query}' ({number}/{len(variants)})")
        sent = await safe(user.send_message, config.SEARCH_GROUP, query)
        answers = await _wait_for_bots(user, sent.id)
        silent = 0 if answers else silent + 1
        if silent >= 2:
            raise SearchSilent()
        if any(_has_results(m) for m in answers):
            results = await wait_for(user, config.SEARCH_GROUP, _has_results, sent.id, 1)
            replies = [m for m in results if m.reply_to_message_id == sent.id] or results
            options = await _collect(user, replies)
            if options:
                return options
        await asyncio.sleep(0.5)  # not found or nothing usable: straight to the next spelling
    return []


def _deep_link(url: str):
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.netloc in ("t.me", "telegram.me"):
        target = parsed.path.strip("/").split("/")[0]
        param = parse_qs(parsed.query).get("start", [None])[0]
        return target, param
    if parsed.scheme == "tg":
        query = parse_qs(parsed.query)
        return query.get("domain", [None])[0], query.get("start", [None])[0]
    return None, None


def _is_media(msg) -> bool:
    return bool(msg.document or msg.video)


_RETRY_HINTS = ("try again", "retry", "again", "joined", "verify", "check", "🔄", "♻", "✅")


def _channel_ref(url: str, bot_name):
    """Returns the channel link to join, or None if the button is not a channel link."""
    parsed = urlparse(url or "")
    if parsed.netloc not in ("t.me", "telegram.me") or parse_qs(parsed.query).get("start"):
        return None
    path = parsed.path.strip("/")
    if not path or path.split("/")[0].lower() == str(bot_name or "").lower().lstrip("@"):
        return None
    if path.endswith("bot") and "/" not in path and not path.startswith("+"):
        return None
    return url


async def _pass_gate(user, bot, before) -> bool:
    """If the bot asks to join channels first: join them, then press 'try again'."""
    if not bot:
        return False
    prompt = None
    async for msg in user.get_chat_history(bot, limit=6):
        if msg.id <= before:
            break
        if msg.from_user and msg.from_user.is_bot and any(True for _ in _inline_buttons(msg)):
            prompt = msg
            break
    if not prompt:
        return False

    joined = 0
    retry = None
    for button in _inline_buttons(prompt):
        text = (button.text or "").lower()
        ref = _channel_ref(button.url, bot) if button.url else None
        if ref and joined < config.MAX_JOINS_PER_FILE:
            try:
                await safe(user.join_chat, ref)
                joined += 1
                log.info("Joined %s for %s", ref, bot)
            except Exception as e:
                log.info("Join %s gave: %s", ref, e)
            await asyncio.sleep(config.ACTION_DELAY)
        elif any(h in text for h in _RETRY_HINTS) and retry is None:
            retry = button
    if not joined and retry is None:
        return False

    if retry is not None:
        if retry.callback_data:
            await click(user, prompt.chat.id, prompt.id, retry.callback_data, timeout=15)
        elif retry.url:
            target, param = _deep_link(retry.url)
            if target and param:
                await safe(user.send_message, target, f"/start {param}")
    return True


async def fetch_file(user, opt: FileOption):
    """Gets the file into the userbot's chat with the movie bot. Nothing is downloaded."""
    src = opt.source
    bot = src.get("bot")
    url = src.get("url")
    before = await latest_id(user, bot) if bot else 0
    if src["kind"] == "callback":
        try:
            data = await _fresh_data(user, src)
        except Exception as e:
            log.info("Could not refresh the button: %s", e)
            data = src["data"]
        answer = await click(user, src["chat_id"], src["msg_id"], data, timeout=15)
        url = getattr(answer, "url", None) or url

    if url:
        target, param = _deep_link(url)
        if target and param:
            bot = target
            before = await latest_id(user, bot)
            await safe(user.send_message, bot, f"/start {param}")

    if not bot:
        return None
    wait = config.FILE_TIMEOUT  # short on purpose: the file shows up in the bot's chat within seconds
    files = await wait_for(user, bot, _is_media, before, wait)
    if not files and await _pass_gate(user, bot, before):
        files = await wait_for(user, bot, _is_media, before, wait + 15)
    if not files:
        return None
    file_msg = files[0]

    media = file_msg.document or file_msg.video
    if opt.size_mb and media.file_size:
        got_mb = media.file_size / (1024 * 1024)
        if abs(got_mb - opt.size_mb) / opt.size_mb > 0.15:
            log.warning("Size mismatch for %s: expected %.0f MB, got %.0f MB", opt.label, opt.size_mb, got_mb)
            return None
    return file_msg

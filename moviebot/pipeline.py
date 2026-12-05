"""One job = one movie or series season: license check → search → TeraBox → post → index."""
import asyncio
import datetime
import itertools
import logging
import time
from dataclasses import dataclass
from typing import Optional

from pyrogram.errors import ChannelPrivate, ChatAdminRequired, ChatWriteForbidden, UserNotParticipant
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config
import db
import publisher
import searcher
import terabox
import tmdb
from fileparse import pick_best
from tgutil import NET_ERRORS

log = logging.getLogger(__name__)
_ids = itertools.count(1)
NO_ACCESS = (ChatWriteForbidden, ChatAdminRequired, ChannelPrivate, UserNotParticipant)


@dataclass
class Job:
    title: str
    year: Optional[int] = None
    kind: str = "movie"
    season: Optional[int] = None
    id: int = 0
    auto: bool = False
    score: int = 0
    retries: int = 0
    alert: bool = True

    def name(self) -> str:
        text = self.title + (f" ({self.year})" if self.year else "")
        return text + (f" S{self.season}" if self.season else "")


class Pipeline:
    def __init__(self, user, bot):
        self.user = user
        self.bot = bot
        self.queue = asyncio.Queue()
        self.failed = {}
        self.ready = asyncio.Event()
        self.tasks = set()
        self.current = None
        self.reconnect = None
        self.step = ''
        self.publish_lock = asyncio.Lock()
        self.waiting_posts = []  # (job, links) that could not be posted yet
        self._alert_at = None

    async def enqueue(self, job: Job) -> int:
        job.id = next(_ids)
        await self.queue.put(job)
        return job.id

    async def notify(self, text, buttons=None):
        markup = InlineKeyboardMarkup(buttons) if buttons else None
        try:
            await self.bot.send_message(config.OWNER_ID, text, reply_markup=markup)
        except Exception as e:
            log.error("Could not notify owner: %s", e)

    async def run(self):
        while True:
            job = await self.queue.get()
            await self.ready.wait()
            self.current, self.step = job, "starting"
            log.info("Job start: %s", job.name())
            try:
                await self.process(job)
            except NET_ERRORS as e:
                log.warning("Connection problem on %s: %s", job.name(), e)
                job.retries += 1
                if job.retries <= 3 and self.reconnect:
                    if job.retries == 1:
                        await self.notify(f"🔌 Telegram connection dropped. Reconnecting, {job.name()} will run again by itself.")
                    await self.reconnect()
                    await self.queue.put(job)
                else:
                    self._remember(job)
                    await self.notify(f"⚠️ Connection kept failing on {job.name()}: {e}", self._retry_buttons(job))
            except Exception as e:
                log.exception("Job failed: %s", job.name())
                self._remember(job)
                await self.notify(f"⚠️ Error on {job.name()}: {e}", self._retry_buttons(job))
            finally:
                self.current, self.step = None, ""
                self.queue.task_done()
                await asyncio.sleep(config.ACTION_DELAY)

    def _set_step(self, text):
        self.step = text
        log.info("Step: %s", text)

    def status_line(self):
        working = f"🔧 Now: {self.current.name()} – {self.step}" if self.current else "🔧 Now: idle"
        held = f"\n📮 Posts waiting (bot cannot write to the channel): {len(self.waiting_posts)}" if self.waiting_posts else ""
        return f"{working}\n⏱ Waiting for TeraBox links: {len(self.tasks)}{held}"

    def _remember(self, job):
        self.failed[job.id] = job

    @staticmethod
    def _retry_buttons(job):
        return [[InlineKeyboardButton("🔁 Retry", callback_data=f"retry:{job.id}"),
                 InlineKeyboardButton("⏭ Skip", callback_data=f"skip:{job.id}")]]

    async def process(self, job: Job):
        if config.LICENSE_CHECK and not await db.has_license(job.title, job.year):
            await self.notify(f"🚫 {job.name()} is not in your licensed list. Add it with /addlicense first.")
            return
        if await db.find_post(job.title, job.year, job.season):
            if not job.auto:
                await self.notify(f"ℹ️ {job.name()} is already posted. Skipped.")
            return

        try:
            options = await searcher.search(self.user, job.title, job.year, self._set_step)
        except searcher.SearchSilent:
            self._remember(job)
            await self.notify(
                f"🔇 The movie bot did not answer in the group for {job.name()} (2 searches, no reply, not even 'not added').\n"
                f"Check that your movie bot is online and replies there, then tap Retry.",
                self._retry_buttons(job))
            return
        best = pick_best(options, job.title, job.year, job.season)
        if not best and job.auto and not job.alert:
            log.info("Not in the movie bot (quiet): %s", job.name())
            return
        if not best and job.auto:
            self._remember(job)
            await self.notify(
                f"📥 NEED THIS\n{'📺' if job.kind == 'tv' else '🎬'} {job.name()}\n📈 Score: {job.score}\n\n"
                f"Not in your bot yet. Add it, then tap Added.",
                [[InlineKeyboardButton("✅ Added", callback_data=f"retry:{job.id}"),
                  InlineKeyboardButton("⏭ Skip", callback_data=f"skip:{job.id}")]],
            )
            return
        if not best:
            self._remember(job)
            await self.notify(
                f"❌ NOT FOUND\n🎬 {job.name()}\nSearched the search group, no 480p/720p/1080p file matched.\n"
                f"Fix the name in your bot or send /post with a different spelling.",
                self._retry_buttons(job),
            )
            return

        self.step = 'getting files'
        log.info("Best files for %s: %s", job.name(), {q: o.label[:60] for q, o in best.items()})
        sent = {}
        for quality in (480, 720, 1080):
            opt = best.get(quality)
            if not opt:
                continue
            file_msg = await searcher.fetch_file(self.user, opt)
            log.info("%sp file %s", quality, "received" if file_msg else "NOT received (7s wait over)")
            if file_msg:
                fid = await terabox.send(self.user, file_msg)
                if fid:
                    sent[quality] = fid
            await asyncio.sleep(config.ACTION_DELAY)

        if not sent:
            self._remember(job)
            await self.notify(f"❌ Files found but none could be sent to TeraBox for {job.name()}.",
                              self._retry_buttons(job))
            return

        # The TeraBox bot can be slow: links are collected in the background, the queue moves on.
        try:
            await db.save_collecting(job, sent)  # a redeploy now will not lose the wait
        except Exception:
            log.exception("Could not save collecting state")
        self._spawn_finish(job, sent)

    def _spawn_finish(self, job: Job, sent: dict, timeout=None):
        task = asyncio.create_task(self._finish(job, sent, timeout))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _finish(self, job: Job, sent: dict, timeout=None):
        try:
            links = await terabox.collect(lambda: self.user, sent, timeout or config.LINK_TIMEOUT)
            try:
                await db.delete_collecting(job)
            except Exception:
                log.exception("Could not clear collecting state")
            if not links:
                self._remember(job)
                await self.notify(f"❌ No TeraBox link came back for {job.name()} in time.",
                                  self._retry_buttons(job))
                return
            await self._publish_or_hold(job, links)
        except Exception as e:
            log.exception("Finishing job failed: %s", job.name())
            self._remember(job)
            await self.notify(f"⚠️ Error on {job.name()}: {e}", self._retry_buttons(job))

    async def _publish_or_hold(self, job: Job, links: dict) -> bool:
        """Posts. If the bot is not allowed to write to the channel, the links are kept and posted later."""
        try:
            await db.save_pending(job, links)  # kept in MongoDB until the post is really live
        except Exception:
            log.exception("Could not save pending links")
        try:
            await self._publish(job, links)
            await self._clear_pending(job)
            return True
        except NO_ACCESS as e:
            log.warning("No access to the channel for %s: %s", job.name(), type(e).__name__)
            if not any(j.title == job.title and j.year == job.year and j.season == job.season
                       for j, _ in self.waiting_posts):
                self.waiting_posts.append((job, links))
            if self._alert_at is None or time.monotonic() - self._alert_at > 1800:
                self._alert_at = time.monotonic()
                await self.notify(
                    f"🚫 I cannot post to @{config.CONTENT_CHANNEL} ({type(e).__name__}).\n"
                    f"Add this control bot as an admin of @{config.CONTENT_CHANNEL} and @{config.INDEX_CHANNEL} "
                    f"with 'Post messages', 'Edit messages' and 'Pin messages'.\n"
                    f"Your links are saved ({len(self.waiting_posts)} waiting) and go out by themselves once it works.")
            return False

    async def _clear_pending(self, job):
        try:
            await db.delete_pending(job)
        except Exception:
            log.exception("Could not clear pending links")

    async def resume_collecting(self):
        """After a restart: keep waiting for TeraBox links of files that were already forwarded."""
        try:
            docs = await db.load_collecting()
        except Exception:
            log.exception("Could not load collecting state")
            return
        if not docs:
            return
        await self.ready.wait()
        now = datetime.datetime.utcnow()
        for d in docs:
            job = Job(d["title"], d.get("year"), d.get("kind", "movie"), d.get("season"), auto=d.get("auto", False))
            sent = {int(q): fid for q, fid in d.get("sent", {}).items()}
            left = config.LINK_TIMEOUT - (now - d["at"]).total_seconds()
            if sent:
                log.info("Resuming link wait for %s", job.name())
                self._spawn_finish(job, sent, max(120, left))
            else:
                await db.delete_collecting(job)

    async def load_pending(self):
        """After a restart: links saved in MongoDB but never posted go back to the waiting list."""
        try:
            docs = await db.load_pending()
        except Exception:
            log.exception("Could not load pending links")
            return
        for d in docs:
            job = Job(d["title"], d.get("year"), d.get("kind", "movie"), d.get("season"), auto=d.get("auto", False))
            links = {int(q): url for q, url in d.get("links", {}).items()}
            if links:
                self.waiting_posts.append((job, links))
        if docs:
            log.info("Restored %d unposted links from MongoDB", len(docs))
            await self.flush_waiting()

    async def flush_waiting(self):
        if not self.waiting_posts:
            return
        items, self.waiting_posts = self.waiting_posts, []
        for index, (job, links) in enumerate(items):
            if not await self._publish_or_hold(job, links):
                self.waiting_posts.extend(items[index + 1:])
                break

    async def waiting_loop(self):
        await self.load_pending()
        asyncio.create_task(self.resume_collecting())
        while True:
            await asyncio.sleep(180)
            try:
                await self.flush_waiting()
            except Exception:
                log.exception("Posting held links failed")

    async def _publish(self, job: Job, links: dict):
        info = await tmdb.lookup(job.title, job.year, job.kind)
        async with self.publish_lock:  # one post at a time keeps numbers and the index in order
            await db.reset_counter_if_empty()
            number = await db.next_number()
            try:
                msg_id = await publisher.post_content(self.bot, number, info, links, job.kind, job.season)
            except Exception:
                await db.give_back_number(number)  # no gaps in the numbering
                raise
            await db.save_post(number, job.title, job.year, job.season, job.kind, msg_id, links)
            try:
                await publisher.add_to_index(self.bot, number)
            except Exception as e:
                log.warning("Index update failed for post %s: %s", number, e)
                await self.notify(f"⚠️ Post {number} is live but the index could not be updated ({type(e).__name__}). "
                                  f"Check the bot is admin in @{config.INDEX_CHANNEL}.")

        status = " ".join(f"{q}p {'✅' if q in links else '❌'}" for q in (480, 720, 1080))
        await self.notify(f"✅ Post {number} – {job.name()} is live\n🔗 {status}\n{publisher.content_url(msg_id)}")

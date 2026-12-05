"""Auto Picker: finds what is popular or about to be popular (TMDB) and queues it by itself."""
import asyncio
import logging
import time
from datetime import date, timedelta

import aiohttp

import config
import db
import tmdb
from pipeline import Job

log = logging.getLogger(__name__)

MAX_DEPTH = 56    # one release year per step, back to 1970


def _sources(depth=0):
    return [src for src in _all_sources(depth) if src[1] == "movie" or config.AUTO_SERIES]


def _all_sources(depth=0):
    """Last value is a bonus for titles that are new or about to release.

    India mode (default): regional-language films of every year (new, upcoming and older popular ones,
    plus comedies; no Hindi/Bollywood, no Hollywood) and Indian web series including Hindi ones. MB_AUTO_REGION=all brings back the world-wide lists."""
    if config.AUTO_REGION != "india":
        return [
            ("/trending/movie/day", "movie", {}, 0),
            ("/trending/movie/week", "movie", {}, 0),
            ("/trending/tv/day", "tv", {}, 0),
            ("/trending/tv/week", "tv", {}, 0),
            ("/movie/popular", "movie", {}, 0),
            ("/tv/popular", "tv", {}, 0),
            ("/movie/now_playing", "movie", {}, 5),
            ("/tv/on_the_air", "tv", {}, 5),
            ("/movie/upcoming", "movie", {}, 10),
        ]
    today = date.today()
    day = lambda n: (today + timedelta(days=n)).isoformat()
    regional = "ta|te|ml|kn|bn|mr|pa|gu|bho"
    web = "hi|" + regional
    older = {"with_original_language": regional, "vote_count.gte": "20",
             "primary_release_date.gte": "1970-01-01", "primary_release_date.lte": day(-121),
             "sort_by": "popularity.desc"}
    langs = regional.split("|")
    # one release year per depth step, every regional language, so the pool is every film of every year
    year = today.year - depth
    by_year = [("/discover/movie", "movie", {"with_original_language": lang, "primary_release_year": str(year),
                                             "vote_count.gte": "3", "sort_by": "popularity.desc",
                                             "page": str(n)}, 0)
               for lang in langs for n in (1, 2, 3)]
    if depth > 0:   # the new/upcoming lists are the same every round, only the year moves on
        return by_year
    evergreen = [("/discover/movie", "movie", {**older, "page": str(n)}, 0) for n in range(1, 31)]
    genres = [("/discover/movie", "movie", {**older, "with_genres": g, "page": str(n)}, 0)
              for g in ("35", "28", "18", "10749", "53", "27") for n in range(1, 9)]
    return [
        ("/discover/movie", "movie", {"with_original_language": regional, "region": "IN",
                                      "primary_release_date.gte": day(-120),
                                      "primary_release_date.lte": day(0),
                                      "sort_by": "popularity.desc"}, 0),
        ("/discover/movie", "movie", {"with_original_language": regional, "region": "IN",
                                      "primary_release_date.gte": day(1),
                                      "primary_release_date.lte": day(90),
                                      "sort_by": "popularity.desc"}, 10),
        ("/discover/tv", "tv", {"with_origin_country": "IN", "with_original_language": web,
                                "air_date.gte": day(-60), "air_date.lte": day(0),
                                "sort_by": "popularity.desc"}, 0),
        ("/discover/tv", "tv", {"with_origin_country": "IN", "with_original_language": web,
                                "first_air_date.gte": day(1), "first_air_date.lte": day(60),
                                "sort_by": "popularity.desc"}, 10),
    ] + by_year + evergreen + genres


def _score(item, bonus):
    points = min(float(item.get("popularity") or 0), 500) / 5
    return int(min(points + bonus, 100))


async def candidates(depth=0):
    found = {}
    gate = asyncio.Semaphore(8)

    async def fetch(session, path, params):
        async with gate:
            try:
                return await tmdb._get(session, path, **params)
            except Exception as e:
                log.warning("TMDB %s failed: %s", path, e)
                return None

    async with aiohttp.ClientSession() as session:
        sources = _sources(depth)
        pages = await asyncio.gather(*(fetch(session, path, params) for path, _, params, _ in sources))
        for (path, kind, params, bonus), data in zip(sources, pages):
            for item in (data or {}).get("results", [])[:20]:
                key = (kind, item["id"])
                score = _score(item, bonus)
                if key not in found or score > found[key]["score"]:
                    date = item.get("release_date") or item.get("first_air_date") or ""
                    found[key] = {
                        "kind": kind,
                        "id": item["id"],
                        "title": item.get("title") or item.get("name") or "",
                        "year": int(date[:4]) if date[:4].isdigit() else None,
                        "score": score,
                    }
        ranked = sorted(found.values(), key=lambda c: c["score"], reverse=True)
        for cand in ranked:
            cand["season"] = None
            if cand["kind"] == "tv":
                cand["season"] = await _latest_season(session, cand["id"])
        return ranked


_FRANCHISE = {}  # (kind, id) -> every part of the same movie collection / every season of a series


async def expand(session, cand) -> list:
    """A movie that belongs to a collection brings all its released parts, a series brings all its seasons,
    in order, so nothing like 'Part 2 posted but Part 1 missing' can happen."""
    key = (cand["kind"], cand["id"])
    if key in _FRANCHISE:
        return _FRANCHISE[key]
    parts = [cand]
    try:
        if cand["kind"] == "movie":
            data = await tmdb._get(session, f"/movie/{cand['id']}")
            coll = (data or {}).get("belongs_to_collection")
            if coll:
                col = await tmdb._get(session, f"/collection/{coll['id']}")
                today = date.today().isoformat()
                found = {}
                for item in (col or {}).get("parts", []):
                    day = item.get("release_date") or ""
                    if item["id"] == cand["id"] or (day and day <= today):
                        found[item["id"]] = {
                            "kind": "movie", "id": item["id"], "season": None, "score": cand["score"],
                            "title": item.get("title") or item.get("name") or "",
                            "year": int(day[:4]) if day[:4].isdigit() else None,
                            "_day": day or "9999"}
                parts = sorted(found.values(), key=lambda c: c["_day"]) or [cand]
        else:
            data = await tmdb._get(session, f"/tv/{cand['id']}")
            count = int((data or {}).get("number_of_seasons") or 0)
            if count > 1:
                parts = [{**cand, "season": n} for n in range(1, count + 1)]
    except Exception as e:
        log.warning("Could not expand %s: %s", cand.get("title"), e)
        return [cand]
    _FRANCHISE[key] = parts
    return parts


async def _latest_season(session, tv_id):
    try:
        data = await tmdb._get(session, f"/tv/{tv_id}")
    except Exception:
        return 1
    last = (data or {}).get("last_episode_to_air") or {}
    return last.get("season_number") or (data or {}).get("number_of_seasons") or 1


class AutoPicker:
    def __init__(self, pipeline):
        self.pipeline = pipeline
        self.next_run = None

    async def enabled(self) -> bool:
        value = await db.get_meta("auto_on")
        return config.AUTO_DEFAULT if value is None else bool(value)

    async def run_once(self, depth=None) -> list:
        if not config.TMDB_API_KEY:
            await self.pipeline.notify("⚠️ Auto Picker needs MB_TMDB_API_KEY.")
            return []
        if depth is None:
            depth = await db.get_meta("auto_depth") or 0
        picked = []
        alerts = 0
        cands = await candidates(depth)
        if not cands and tmdb.HEALTH["ok"] is False:
            await self.pipeline.notify(tmdb.health_text())
            return []
        async with aiohttp.ClientSession() as session:
            ordered, seen = [], set()
            gate = asyncio.Semaphore(8)

            async def one(base):
                async with gate:
                    return await expand(session, base)

            expanded = await asyncio.gather(*(one(base) for base in cands))
            for parts in expanded:
                for part in parts:
                    if (part["kind"], part["id"], part["season"]) not in seen:
                        seen.add((part["kind"], part["id"], part["season"]))
                        ordered.append(part)
        for cand in ordered:
            if config.AUTO_PER_RUN and len(picked) >= config.AUTO_PER_RUN:
                break
            if not cand["title"] or await db.is_skipped(cand["title"]):
                continue
            key = f"{cand['kind']}:{cand['id']}:{cand['season'] or ''}"
            if await db.was_tried(key, config.AUTO_RETRY_DAYS):
                continue
            await db.mark_tried(key)
            if await db.find_post(cand["title"], cand["year"], cand["season"]):
                continue
            alerts += 1  # only the first few misses of a round ping the owner, the rest stay quiet
            job = Job(title=cand["title"], year=cand["year"], kind=cand["kind"],
                      season=cand["season"], auto=True, score=cand["score"],
                      alert=alerts <= config.AUTO_ALERTS)
            await self.pipeline.enqueue(job)
            picked.append(job)
        log.info("Auto Picker depth %s: %d candidates, %d new queued", depth, len(ordered), len(picked))
        if picked:
            lines = "\n".join(f"• {j.name()} – score {j.score}" for j in picked[:10])
            more = f"\n… and {len(picked) - 10} more" if len(picked) > 10 else ""
            await self.pipeline.notify(f"🤖 Auto Picker queued {len(picked)} titles:\n{lines}{more}")
        return picked

    async def run_until_found(self) -> list:
        """Never waits for nothing: when a round has no new title, it goes straight to deeper pages."""
        depth = await db.get_meta("auto_depth") or 0
        for _ in range(MAX_DEPTH + 1):
            picked = await self.run_once(depth)
            if picked:
                await db.set_meta("auto_depth", depth)
                return picked
            depth += 1
            if depth > MAX_DEPTH:
                depth = 0
                await db.set_meta("auto_depth", 0)
                return []
        return []

    async def loop(self):
        await asyncio.sleep(30)
        while True:
            picked = []
            try:
                if await self.enabled() and self.pipeline.queue.qsize() == 0:
                    picked = await self.run_until_found()
            except Exception:
                log.exception("Auto Picker run failed")
            if picked:
                # Worked through a batch: as soon as the queue is empty, look for the next titles.
                while self.pipeline.queue.qsize() or self.pipeline.current:
                    await asyncio.sleep(10)
                await asyncio.sleep(3)
            else:
                # Everything everywhere was already tried: short pause, then start over from the top.
                self.next_run = time.time() + config.AUTO_INTERVAL_MIN * 60
                await asyncio.sleep(config.AUTO_INTERVAL_MIN * 60)

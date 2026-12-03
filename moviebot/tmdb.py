"""Banner, rating and genres from TMDB (free API)."""
import logging

import aiohttp

import config

log = logging.getLogger(__name__)

BASE = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/"
_genres = {}
HEALTH = {"ok": None, "error": ""}


def health_text():
    if HEALTH["ok"] is False:
        return f"⚠️ TMDB not working: {HEALTH['error']}. Posts continue without banner/rating."
    return "✅ TMDB OK" if HEALTH["ok"] else "TMDB not used yet"


async def _get(session, path, **params):
    params["api_key"] = config.TMDB_API_KEY
    try:
        async with session.get(BASE + path, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status == 200:
                HEALTH.update(ok=True, error="")
                return await resp.json()
            HEALTH.update(ok=False, error="key rejected (HTTP %s)" % resp.status
                          if resp.status in (401, 403) else "HTTP %s" % resp.status)
            return None
    except Exception as e:
        HEALTH.update(ok=False, error=type(e).__name__)
        raise


async def _genre_map(session):
    if not _genres:
        for kind in ("movie", "tv"):
            data = await _get(session, f"/genre/{kind}/list")
            for genre in (data or {}).get("genres", []):
                _genres[genre["id"]] = genre["name"]
    return _genres


async def lookup(title, year=None, kind="movie") -> dict:
    fallback = {"title": title, "year": year, "rating": None, "genres": [], "banner": None}
    if not config.TMDB_API_KEY:
        return fallback
    try:
        async with aiohttp.ClientSession() as session:
            params = {"query": title}
            if year:
                params["year" if kind == "movie" else "first_air_date_year"] = str(year)
            data = await _get(session, f"/search/{kind}", **params)
            results = (data or {}).get("results") or []
            if not results and year:
                data = await _get(session, f"/search/{kind}", query=title)
                results = (data or {}).get("results") or []
            if not results:
                return fallback
            item = results[0]
            genres = await _genre_map(session)
            date = item.get("release_date") or item.get("first_air_date") or ""
            if item.get("backdrop_path"):
                banner = f"{IMG}w1280{item['backdrop_path']}"
            elif item.get("poster_path"):
                banner = f"{IMG}w780{item['poster_path']}"
            else:
                banner = None
            rating = round(item.get("vote_average") or 0, 1)
            return {
                "title": item.get("title") or item.get("name") or title,
                "year": int(date[:4]) if date[:4].isdigit() else year,
                "rating": rating or None,
                "genres": [genres[g] for g in item.get("genre_ids", []) if g in genres][:3],
                "banner": banner,
            }
    except Exception as e:
        log.warning("TMDB lookup failed for %s: %s", title, e)
        return fallback

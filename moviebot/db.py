import datetime

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument

import config
from fileparse import normalize

_db = AsyncIOMotorClient(config.MONGO_URI)[config.DB_NAME]
licenses = _db.licenses
posts = _db.posts
counters = _db.counters
meta = _db.meta
tried = _db.tried
skips = _db.skips
pending = _db.pending
collecting = _db.collecting


def _lic_key(title, year):
    return f"{normalize(title)}|{year or ''}"


def _post_key(title, year, season):
    return f"{normalize(title)}|{year or ''}|{season or ''}"


async def add_license(title, year=None, note=""):
    await licenses.update_one(
        {"_id": _lic_key(title, year)},
        {"$set": {"title": title, "year": year, "note": note, "added": datetime.datetime.utcnow()}},
        upsert=True,
    )


async def remove_license(title, year=None) -> bool:
    result = await licenses.delete_one({"_id": _lic_key(title, year)})
    return result.deleted_count > 0


async def has_license(title, year=None) -> bool:
    keys = [_lic_key(title, year), _lic_key(title, None)]
    return await licenses.find_one({"_id": {"$in": keys}}) is not None


async def list_licenses(limit=40):
    return await licenses.find().sort("added", -1).to_list(limit)


async def next_number() -> int:
    doc = await counters.find_one_and_update(
        {"_id": "post"}, {"$inc": {"n": 1}}, upsert=True, return_document=ReturnDocument.AFTER
    )
    return doc["n"]


async def give_back_number(n: int):
    """A post that could not be sent must not eat its number."""
    await counters.update_one({"_id": "post", "n": n}, {"$inc": {"n": -1}})


async def reset_counter_if_empty():
    if await posts.count_documents({}) == 0:
        await counters.update_one({"_id": "post"}, {"$set": {"n": 0}}, upsert=True)


async def find_post(title, year=None, season=None):
    return await posts.find_one({"key": _post_key(title, year, season)})


async def save_post(number, title, year, season, kind, msg_id, links):
    await posts.insert_one({
        "number": number,
        "key": _post_key(title, year, season),
        "title": title,
        "year": year,
        "season": season,
        "kind": kind,
        "msg_id": msg_id,
        "links": {str(q): url for q, url in links.items()},
        "created": datetime.datetime.utcnow(),
    })


async def posts_in_range(start, end):
    return await posts.find({"number": {"$gte": start, "$lte": end}}).sort("number", 1).to_list(None)


async def count_posts() -> int:
    return await posts.count_documents({})


async def get_meta(key):
    doc = await meta.find_one({"_id": key})
    return doc.get("value") if doc else None


async def set_meta(key, value):
    await meta.update_one({"_id": key}, {"$set": {"value": value}}, upsert=True)


async def was_tried(key, days) -> bool:
    since = datetime.datetime.utcnow() - datetime.timedelta(days=days)
    return await tried.find_one({"_id": key, "at": {"$gte": since}}) is not None


async def mark_tried(key):
    await tried.update_one({"_id": key}, {"$set": {"at": datetime.datetime.utcnow()}}, upsert=True)


async def skip_title(title):
    await skips.update_one({"_id": normalize(title)}, {"$set": {"title": title}}, upsert=True)


async def is_skipped(title) -> bool:
    return await skips.find_one({"_id": normalize(title)}) is not None


async def save_pending(job, links):
    """Links that exist but are not posted yet, so a redeploy cannot lose them."""
    key = f"{job.title}|{job.year}|{job.season}"
    await pending.update_one({"_id": key}, {"$set": {
        "title": job.title, "year": job.year, "kind": job.kind, "season": job.season,
        "auto": job.auto, "links": {str(q): url for q, url in links.items()},
        "at": datetime.datetime.utcnow()}}, upsert=True)


async def delete_pending(job):
    await pending.delete_one({"_id": f"{job.title}|{job.year}|{job.season}"})


async def load_pending():
    return [d async for d in pending.find({}).sort("at", 1)]


async def save_collecting(job, sent):
    """Files already forwarded to the TeraBox bot, links not back yet."""
    await collecting.update_one({"_id": f"{job.title}|{job.year}|{job.season}"}, {"$set": {
        "title": job.title, "year": job.year, "kind": job.kind, "season": job.season,
        "auto": job.auto, "sent": {str(q): fid for q, fid in sent.items()},
        "at": datetime.datetime.utcnow()}}, upsert=True)


async def delete_collecting(job):
    await collecting.delete_one({"_id": f"{job.title}|{job.year}|{job.season}"})


async def load_collecting():
    return [d async for d in collecting.find({}).sort("at", 1)]


async def clear_tried() -> int:
    return (await tried.delete_many({})).deleted_count


async def update_post_msg(number, msg_id):
    await posts.update_one({"number": number}, {"$set": {"msg_id": msg_id}})


async def all_posts():
    return await posts.find({}).sort("number", 1).to_list(None)


async def load_channels():
    """Channel names saved in MongoDB win over the environment, so a new channel is one command away."""
    saved = await get_meta("channels") or {}
    if saved.get("content"):
        config.CONTENT_CHANNEL = saved["content"]
    if saved.get("index"):
        config.INDEX_CHANNEL = saved["index"]


async def save_channels(content, index):
    config.CONTENT_CHANNEL, config.INDEX_CHANNEL = content, index
    await set_meta("channels", {"content": content, "index": index})

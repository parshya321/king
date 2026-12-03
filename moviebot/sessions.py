"""Userbot session: received from the owner in the bot chat, stored encrypted in MongoDB.
Accepts a Pyrogram .session file, a Telethon .session file, or a Pyrogram session string."""
import base64
import hashlib
import logging
import os
import sqlite3
import struct
import tempfile

from cryptography.fernet import Fernet, InvalidToken

import config
import db

log = logging.getLogger(__name__)
META_KEY = "user_session"
PLACEHOLDER_USER_ID = 1


def _fernet() -> Fernet:
    digest = hashlib.sha256((config.BOT_TOKEN + config.API_HASH).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


async def save(session_string: str):
    await db.set_meta(META_KEY, _fernet().encrypt(session_string.encode()).decode())


async def load():
    stored = await db.get_meta(META_KEY)
    if stored:
        try:
            return _fernet().decrypt(stored.encode()).decode()
        except InvalidToken:
            log.warning("Saved session could not be decrypted (bot token or API hash changed)")
    return config.USER_SESSION or None


async def forget():
    await db.set_meta(META_KEY, None)


def _pack(dc_id, auth_key, user_id, is_bot=False, test_mode=False) -> str:
    if not auth_key or len(auth_key) != 256:
        raise ValueError("Session has no valid auth key")
    data = struct.pack(">BI?256sQ?", int(dc_id), config.API_ID, bool(test_mode),
                       bytes(auth_key), int(user_id or PLACEHOLDER_USER_ID), bool(is_bot))
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def from_file(raw: bytes) -> str:
    if not raw.startswith(b"SQLite format 3"):
        text = raw.decode("utf-8-sig", errors="ignore").strip()
        text = "".join(text.split())
        if len(text) < 100:
            raise ValueError("This file is neither a .session file nor a session string (.txt)")
        return text
    fd, path = tempfile.mkstemp(suffix=".session")
    con = None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        con = sqlite3.connect(path)
        cur = con.cursor()
        cols = [row[1] for row in cur.execute("PRAGMA table_info(sessions)")]
        if not cols:
            raise ValueError("This is not a .session file")
        if "is_bot" in cols:
            dc_id, auth_key, user_id, is_bot, test_mode = cur.execute(
                "SELECT dc_id, auth_key, user_id, is_bot, test_mode FROM sessions").fetchone()
            if is_bot:
                raise ValueError("This is a bot session, send a user account session")
            return _pack(dc_id, auth_key, user_id, False, test_mode)
        dc_id, auth_key = cur.execute("SELECT dc_id, auth_key FROM sessions").fetchone()
        return _pack(dc_id, auth_key, None)
    except sqlite3.DatabaseError:
        raise ValueError("This is not a .session file")
    finally:
        if con:
            con.close()
        os.remove(path)

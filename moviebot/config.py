"""All moviebot variables start with MB_ so they never clash with the scraper or claimer
(which already use BOT_TOKEN, API_ID, API_HASH, MONGO_URI and DB_NAME in the same service)."""
import base64
import hashlib
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv

load_dotenv()

# MB_MONGO_URI is the only variable you must always set. Every other MB_ value is saved
# (encrypted) in MongoDB the first time it is seen, and read back on later deploys, so a new
# Railway account needs only MB_MONGO_URI. A value set in the environment always wins and
# updates the saved copy.
MONGO_URI = os.getenv("MB_MONGO_URI", "").strip()
if not MONGO_URI:
    raise SystemExit("Missing environment variable: MB_MONGO_URI")
DB_NAME = os.getenv("MB_DB_NAME", "moviebot").strip() or "moviebot"

_CONFIG_ID = "config"
_fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("moviebot-config:" + MONGO_URI).encode()).digest()))


def _load_settings() -> dict:
    env = {k[3:]: v.strip() for k, v in os.environ.items()
           if k.startswith("MB_") and k not in ("MB_MONGO_URI", "MB_DB_NAME") and v.strip()}
    saved = {}
    try:
        from pymongo import MongoClient
        client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=15000)
        meta = client[DB_NAME].meta
        doc = meta.find_one({"_id": _CONFIG_ID})
        if doc and doc.get("value"):
            try:
                saved = json.loads(_fernet.decrypt(doc["value"].encode()).decode())
            except (InvalidToken, ValueError):
                print("[moviebot] saved settings could not be read, using environment only")
        merged = {**saved, **env}
        if merged != saved:
            meta.update_one({"_id": _CONFIG_ID},
                            {"$set": {"value": _fernet.encrypt(json.dumps(merged).encode()).decode()}},
                            upsert=True)
        client.close()
        return merged
    except Exception as e:
        print(f"[moviebot] could not reach MongoDB for settings ({e}), using environment only")
        return {**saved, **env}


_settings = _load_settings()


def _get(key: str, default: str = "") -> str:
    return str(_settings.get(key, default) or default).strip()


def _required(key: str) -> str:
    value = _get(key)
    if not value:
        raise SystemExit(f"Missing setting MB_{key}. Set it once in the environment and it is saved in MongoDB.")
    return value


def _chat_ref(value: str):
    value = value.strip().lstrip("@")
    return int(value) if value.lstrip("-").isdigit() else value


API_ID = int(_required("API_ID"))
API_HASH = _required("API_HASH")
BOT_TOKEN = _required("BOT_TOKEN")
USER_SESSION = _get("USER_SESSION")
OWNER_ID = int(_required("OWNER_ID"))
TMDB_API_KEY = _get("TMDB_API_KEY")

SEARCH_GROUP = _chat_ref(_required("SEARCH_GROUP"))
SEARCH_BOTS = [b.strip().lstrip("@").lower() for b in _get("SEARCH_BOTS", "").split(",") if b.strip()]
TERABOX_BOT = _chat_ref(_get("TERABOX_BOT", "VideoToolTeraBot"))
CONTENT_CHANNEL = _get("CONTENT_CHANNEL", "movies0Group").lstrip("@")
INDEX_CHANNEL = _get("INDEX_CHANNEL", "moviesxindex").lstrip("@")

BLOCK_SIZE = 60
SEARCH_TIMEOUT = int(_get("SEARCH_TIMEOUT", "20"))
FILE_TIMEOUT = int(_get("FILE_TIMEOUT", "7"))
LINK_TIMEOUT = int(_get("LINK_TIMEOUT", "1200"))
ACTION_DELAY = float(_get("ACTION_DELAY", "2"))
MAX_JOINS_PER_FILE = 3
LICENSE_CHECK = _get("LICENSE_CHECK", "off").lower() in ("on", "1", "true", "yes")

AUTO_DEFAULT = _get("AUTO", "on").lower() in ("on", "1", "true", "yes")
AUTO_REGION = _get("AUTO_REGION", "india").lower()
AUTO_INTERVAL_MIN = int(_get("AUTO_INTERVAL_MIN", "60"))
AUTO_PER_RUN = int(_get("AUTO_PER_RUN", "0")  # 0 = no limit)
AUTO_SERIES = _get("AUTO_SERIES", "off").lower() in ("on", "1", "true", "yes")
AUTO_ALERTS = int(_get("AUTO_ALERTS", "3"))
AUTO_RETRY_DAYS = int(_get("AUTO_RETRY_DAYS", "3"))

"""Reads file buttons like '1.46 GB • Movie 1998 WebRip 720p Hindi mkv'."""
import re
from dataclasses import dataclass, field
from typing import Any, Optional

QUALITIES = (480, 720, 1080)
SIZE_RANGES_MB = {480: (150, 1000), 720: (400, 2500), 1080: (900, 5000)}

_QUALITY_RE = re.compile(r"(?<!\d)(480|720|1080)\s*p", re.I)
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(GB|MB)", re.I)
_YEAR_RE = re.compile(r"(?<!\d)(19[2-9]\d|20[0-4]\d)(?!\d)")
_EXT_RE = re.compile(r"\b(mkv|mp4|avi|webm)\b", re.I)
_BAD_SOURCE_RE = re.compile(r"\b(cam|camrip|hdcam|hdts|telesync|predvd)\b", re.I)
_LOW_COMPAT_RE = re.compile(r"\b(hevc|x265|10bit)\b", re.I)


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


@dataclass
class FileOption:
    label: str
    quality: Optional[int]
    size_mb: Optional[float]
    ext: Optional[str]
    year: Optional[int]
    source: Any = field(default=None, repr=False, compare=False)


def parse_size_mb(text: str) -> Optional[float]:
    match = _SIZE_RE.search(text)
    if not match:
        return None
    value = float(match.group(1))
    return value * 1024 if match.group(2).upper() == "GB" else value


def parse_option(label: str, source: Any = None) -> FileOption:
    quality = _QUALITY_RE.search(label)
    exts = _EXT_RE.findall(label)
    years = _YEAR_RE.findall(label)
    return FileOption(
        label=label,
        quality=int(quality.group(1)) if quality else None,
        size_mb=parse_size_mb(label),
        ext=exts[-1].lower() if exts else None,
        year=int(years[0]) if years else None,
        source=source,
    )


_JUNK = {"mb", "gb", "movie", "series", "tv", "hd", "new", "www", "com", "in", "net", "org"}
_AFTER_OK = {"hdrip", "webrip", "web", "dl", "webdl", "hdtv", "bluray", "brrip", "bdrip", "dvdrip", "hdcam", "cam",
             "hindi", "tamil", "telugu", "malayalam", "kannada", "bengali", "marathi", "punjabi", "gujarati",
             "bhojpuri", "english", "dual", "multi", "audio", "esub", "esubs", "x264", "x265", "hevc", "nf", "amzn",
             "zee5", "sonyliv", "hotstar", "jio", "mkv", "mp4", "uncut", "proper", "true", "org", "predvd"}
_AFTER_RE = re.compile(r"^(19[2-9]\d|20[0-4]\d|\d{3,4}p|s\d{1,2}(e\d{1,3})?|480p|720p|1080p)$")


def title_matches(label: str, title: str) -> bool:
    """The title must start the file name (only size/site junk may come before it)."""
    words = normalize(title).split()
    have = normalize(label).split()
    n = len(words)
    if not n:
        return False
    for i in range(0, len(have) - n + 1):
        if have[i:i + n] == words and all(w in _JUNK or w.isdigit() for w in have[:i]):
            nxt = have[i + n] if i + n < len(have) else None
            # "Reality" must not match "Reality Check Inside Americas Next Top Model"
            return nxt is None or bool(_AFTER_RE.match(nxt)) or nxt in _AFTER_OK
    return False


_SEASON_RE = re.compile(r"\bs(\d{1,2})\s*e?\d*|season\s*(\d{1,2})", re.I)


def season_matches(label: str, season: Optional[int]) -> bool:
    if not season:
        return True
    for m in _SEASON_RE.finditer(label):
        found = int(m.group(1) or m.group(2))
        if found == season:
            return True
    return False


def score(opt: FileOption, want_year: Optional[int]) -> int:
    points = 0
    if opt.ext == "mp4":
        points += 3
    elif opt.ext == "mkv":
        points += 1
    if opt.quality in SIZE_RANGES_MB and opt.size_mb:
        low, high = SIZE_RANGES_MB[opt.quality]
        if low <= opt.size_mb <= high:
            points += 2
    if want_year and opt.year == want_year:
        points += 3
    if _LOW_COMPAT_RE.search(opt.label):
        points -= 1
    if _BAD_SOURCE_RE.search(opt.label):
        points -= 10
    return points


def pick_best(options, title: str, want_year: Optional[int], season: Optional[int] = None) -> dict:
    """Returns {480: FileOption, 720: ..., 1080: ...} with only the qualities found."""
    best = {}
    for opt in options:
        if opt.quality not in QUALITIES:
            continue
        if title and not title_matches(opt.label, title):
            continue
        if want_year and opt.year and opt.year != want_year:
            continue
        if not season_matches(opt.label, season):
            continue
        points = score(opt, want_year)
        if opt.quality not in best or points > best[opt.quality][0]:
            best[opt.quality] = (points, opt)
    return {q: opt for q, (_, opt) in best.items()}

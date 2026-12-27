import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

NO_ALBUM = "Single"
UNKNOWN = "Unknown"

# Linux limits a file name to 255 bytes. Three parts plus separators, a
# duplicate number and the extension must fit.
MAX_PART_BYTES = 75
MAX_TITLE_BYTES = 120
MAX_CHANNEL_BYTES = 60
MAX_FOLDER_BYTES = 200

WORD_BREAKS = set("-_/\\&+|:;~()[]{}")
NOISE = re.compile(
    r"\b(official|video|audio|lyrics?|visuali[sz]er|4k|hd|hq|mv)\b", re.IGNORECASE
)
MEANINGFUL = re.compile(
    r"\b(live|remix|acoustic|cover|version|edit|instrumental)\b", re.IGNORECASE
)
BRACKETS = re.compile(r"\s*(\([^()]*\)|\[[^\[\]]*\])")
TITLE_SPLIT = re.compile(r"\s+[-–—]\s+")
CHANNEL_SUFFIX = re.compile(r"(\s+-\s+Topic|\s*VEVO|\s+Official)$", re.IGNORECASE)


class InvalidFolder(ValueError):
    pass


@dataclass
class TrackDetails:
    artist: str
    album: str
    song: str


def guess_details(info):
    """Best guess at artist, album and song from yt-dlp's video information."""
    title = (info.get("title") or "").strip()
    artists = info.get("artists") or []
    artist = artists[0] if artists else info.get("artist")
    album = info.get("album") or ""

    if artist and info.get("track"):
        return TrackDetails(artist, album, info["track"])

    clean_title = _remove_noise(title)
    parts = TITLE_SPLIT.split(clean_title, maxsplit=1)
    if len(parts) == 2 and all(parts):
        return TrackDetails(artist or parts[0], album, parts[1])

    channel = CHANNEL_SUFFIX.sub("", info.get("channel") or "").strip()
    return TrackDetails(artist or channel, album, info.get("track") or clean_title)


def audio_filename(details):
    album = _name_part(details.album) if details.album.strip() else NO_ALBUM
    return f"{_name_part(details.artist)}-{album}-{_name_part(details.song)}.m4a"


def video_filename(upload_date, channel, title, video_id, playlist_index=None):
    date = "unknown-date"
    if re.fullmatch(r"[0-9]{8}", upload_date or ""):
        date = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:]}"
    number = f"{playlist_index:02d} - " if playlist_index is not None else ""
    channel = _readable(channel, MAX_CHANNEL_BYTES)
    title = _readable(title, MAX_TITLE_BYTES)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", video_id)[:20]
    return f"{number}{date} - {channel} - {title} [{safe_id}].mp4"


def playlist_folder(title):
    return _readable(title, MAX_FOLDER_BYTES)


def resolve_folder(root, folder):
    """Turn a folder typed by the user into a path that is inside root."""
    parts = [part.strip() for part in folder.strip().split("/")]
    if not any(parts):
        raise InvalidFolder("Choose a folder.")
    for part in parts:
        if not part:
            raise InvalidFolder("Folder names cannot be empty or start with /.")
        if part.startswith((".", "~")):
            raise InvalidFolder("Folder names cannot start with . or ~.")
        if "\\" in part or any(unicodedata.category(c).startswith("C") for c in part):
            raise InvalidFolder("The folder contains a character that is not allowed.")
        if len(part.encode()) > MAX_FOLDER_BYTES:
            raise InvalidFolder("The folder name is too long.")

    root = Path(root).resolve()
    target = root.joinpath(*parts).resolve()
    if not target.is_relative_to(root):
        raise InvalidFolder("The folder is outside the download folder.")
    return target


def unique_path(path):
    candidate = path
    number = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = path.with_name(f"{path.stem}_{number}{path.suffix}")
        number += 1
    return candidate


def _remove_noise(title):
    def replace(match):
        text = match.group(1)
        if NOISE.search(text) and not MEANINGFUL.search(text):
            return ""
        return match.group(0)

    return BRACKETS.sub(replace, title).strip()


def _name_part(text):
    kept = []
    for char in unicodedata.normalize("NFC", text):
        category = unicodedata.category(char)
        if category[0] in "LMN":
            kept.append(char)
        elif char.isspace() or char in WORD_BREAKS or category == "Pd":
            kept.append(" ")
    words = [word[0].upper() + word[1:] for word in "".join(kept).split()]
    return _shorten("_".join(words), MAX_PART_BYTES).strip("_") or UNKNOWN


def _readable(text, max_bytes):
    text = unicodedata.normalize("NFC", text or "")
    text = re.sub(r'[/\\:|]+', " ", text)
    text = "".join(
        c for c in text
        if c not in '<>"?*' and (c.isspace() or not unicodedata.category(c).startswith("C"))
    )
    text = " ".join(text.split()).lstrip(".~ ")
    return _shorten(text, max_bytes).rstrip(". ") or UNKNOWN


def _shorten(text, max_bytes):
    return text.encode()[:max_bytes].decode(errors="ignore")

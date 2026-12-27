import copy
import logging
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import deno
import yt_dlp
from mutagen.mp4 import MP4, MP4Cover

from pullmedia import naming

log = logging.getLogger(__name__)

VIDEO_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
SHORT_HOST = "youtu.be"
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
PLAYLIST_ID = re.compile(r"[A-Za-z0-9_-]{2,64}")

# YouTube slows down one long request; pieces of this size avoid that.
CHUNK_BYTES = 10 * 1024 * 1024

# Unfinished files live here, inside the folder the user chose. It is emptied
# at each start, so the name must never match a folder of the user's own.
PARTIAL_FOLDER = ".pullmedia-partial"

# A video arrives as a large picture stream, then a small sound stream.
PICTURE_SHARE = 0.9

# YouTube makes a file available a few seconds after the lookup, and its
# download addresses expire after about six hours. Reusing a recent lookup means
# that wait has usually passed by the time the user starts the download.
LOOKUP_LIFETIME_SECONDS = 5 * 60 * 60

COVER_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
COVER_SECONDS = 30

RATE_LIMIT_SIGNS = re.compile(r"not a bot|rate-limited|try again later|HTTP Error 429", re.IGNORECASE)

_place_lock = threading.Lock()


class InvalidLink(ValueError):
    pass


class DownloadFailed(Exception):
    pass


class RateLimited(DownloadFailed):
    def __init__(self):
        super().__init__("YouTube is limiting requests. Wait a while, up to an hour, then try again.")


class Cancelled(Exception):
    pass


def _never():
    return False


@dataclass(frozen=True)
class Link:
    kind: str
    id: str


@dataclass
class Playlist:
    title: str
    video_ids: list[str]


@dataclass
class Video:
    id: str
    title: str
    channel: str
    upload_date: str | None
    duration: int | None
    details: naming.TrackDetails
    lookup: dict = field(repr=False)
    looked_up_at: float = field(repr=False)


def parse_link(text):
    """Accept only YouTube links and keep nothing from them except the ID."""
    try:
        parts = urlsplit(text.strip())
        host = parts.hostname
    except ValueError:
        raise InvalidLink("This is not a valid link.") from None
    if parts.scheme != "https" or host not in VIDEO_HOSTS | {SHORT_HOST}:
        raise InvalidLink("Only https links to YouTube are accepted.")

    query = parse_qs(parts.query)
    path = parts.path.strip("/").split("/")
    video_id = None
    if host == SHORT_HOST:
        video_id = path[0]
    elif path == ["watch"]:
        video_id = query.get("v", [""])[0]
    elif len(path) == 2 and path[0] in {"shorts", "live", "embed"}:
        video_id = path[1]
    elif path == ["playlist"]:
        playlist_id = query.get("list", [""])[0]
        if PLAYLIST_ID.fullmatch(playlist_id):
            return Link("playlist", playlist_id)

    if video_id and VIDEO_ID.fullmatch(video_id):
        return Link("video", video_id)
    raise InvalidLink("This is not a link to a video or a playlist.")


def lookup_playlist(playlist_id):
    url = f"https://www.youtube.com/playlist?list={playlist_id}"
    info = _extract(url, {"extract_flat": "in_playlist"}, download=False)
    video_ids = [entry["id"] for entry in info.get("entries") or [] if entry]
    if not video_ids:
        raise DownloadFailed("This playlist is empty or private.")
    return Playlist(info.get("title") or "", list(dict.fromkeys(video_ids)))


def lookup_video(video_id):
    info = _extract(_video_url(video_id), {}, download=False)
    return Video(
        id=video_id,
        title=info.get("title") or "",
        channel=info.get("channel") or "",
        upload_date=info.get("upload_date"),
        duration=info.get("duration"),
        details=naming.guess_details(info),
        lookup=yt_dlp.YoutubeDL.sanitize_info(info, remove_private_keys=True),
        looked_up_at=time.monotonic(),
    )


def download_audio(
    video, details, root, folder, playlist_index=None,
    on_progress=lambda fraction: None, is_cancelled=_never,
):
    options = {
        "writethumbnail": True,
        "format": "ba[ext=m4a]/ba",
        "format_sort": ["lang", "channels:2"],
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}],
    }

    def tag(path):
        audio = MP4(path)
        audio["\xa9ART"] = details.artist
        audio["\xa9nam"] = details.song
        if details.album.strip():
            audio["\xa9alb"] = details.album
        if playlist_index is not None:
            audio["trkn"] = [(playlist_index, 0)]
        cover = _square_cover(path.parent)
        if cover:
            audio["covr"] = [MP4Cover(cover, MP4Cover.FORMAT_JPEG)]
        audio.save()

    name = naming.audio_filename(details)
    return _download(video, options, root, folder, name, on_progress, is_cancelled, finish=tag)


def download_video(
    video, root, folder, playlist_index=None,
    on_progress=lambda fraction: None, is_cancelled=_never,
):
    options = {
        "format": "bv*+ba/b",
        "format_sort": ["lang", "res:1080", "vcodec:h264", "channels:2", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
    }
    name = naming.video_filename(
        video.upload_date, video.channel, video.title, video.id, playlist_index
    )
    return _download(video, options, root, folder, name, on_progress, is_cancelled)


def _download(video, options, root, folder, name, on_progress, is_cancelled, finish=None):
    target_folder = naming.resolve_folder(root, folder)
    # Kept inside root so the finished file can be moved in one instant step.
    partial = Path(root) / PARTIAL_FOLDER
    partial.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=partial) as work:
        options = options | {
            "outtmpl": {"default": f"{work}/file.%(ext)s"},
            "progress_hooks": [_progress_hook(on_progress, is_cancelled)],
        }
        _fetch(video, options, is_cancelled)
        result = Path(work) / f"file{Path(name).suffix}"
        if not result.is_file():
            raise DownloadFailed("The download finished without producing a file.")
        if finish:
            finish(result)
        if is_cancelled():
            raise Cancelled
        with _place_lock:
            target_folder.mkdir(parents=True, exist_ok=True)
            target = naming.unique_path(target_folder / name)
            result.rename(target)
    on_progress(1.0)
    return target


def _square_cover(folder):
    """The middle of the thumbnail as a JPEG, or None. A song without a cover
    is still worth keeping, so problems here never fail the download."""
    source = next((p for p in folder.iterdir() if p.suffix in COVER_TYPES), None)
    if source is None:
        return None
    target = folder / "cover.out"
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-i", source, "-vf", "crop='min(iw,ih)':'min(iw,ih)'",
             "-frames:v", "1", "-q:v", "3", "-c:v", "mjpeg", "-f", "image2", target],
            check=True, capture_output=True, timeout=COVER_SECONDS,
        )
        return target.read_bytes()
    except (subprocess.SubprocessError, OSError) as error:
        log.warning("Saved a song without its cover: %s", error)
        return None


def _fetch(video, options, is_cancelled):
    if time.monotonic() - video.looked_up_at < LOOKUP_LIFETIME_SECONDS:
        try:
            with _youtube_dl(options) as ydl:
                ydl.process_ie_result(copy.deepcopy(video.lookup), download=True)
            return
        except yt_dlp.utils.YoutubeDLError as error:
            if RATE_LIMIT_SIGNS.search(str(error)):
                raise RateLimited from error
    if is_cancelled():
        raise Cancelled
    _extract(_video_url(video.id), options, download=True)


def _progress_hook(on_progress, is_cancelled=_never):
    streams = []

    def hook(status):
        if is_cancelled():
            raise Cancelled
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        if status.get("status") != "downloading" or not total:
            return
        if status["filename"] not in streams:
            streams.append(status["filename"])
        fraction = min(status.get("downloaded_bytes", 0) / total, 1.0)
        has_picture = status.get("info_dict", {}).get("vcodec") not in (None, "none")
        if len(streams) > 1:
            fraction = PICTURE_SHARE + (1 - PICTURE_SHARE) * fraction
        elif has_picture:
            fraction *= PICTURE_SHARE
        on_progress(fraction)

    return hook


def _youtube_dl(options):
    return yt_dlp.YoutubeDL({
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "color": "never",
        "logger": _SilentLogger(),
        "socket_timeout": 20,
        "http_chunk_size": CHUNK_BYTES,
        "concurrent_fragment_downloads": 4,
        "js_runtimes": {"deno": {"path": deno.find_deno_bin()}},
    } | options)


def _extract(url, options, download):
    try:
        with _youtube_dl(options) as ydl:
            return ydl.extract_info(url, download=download)
    except yt_dlp.utils.YoutubeDLError as error:
        if RATE_LIMIT_SIGNS.search(str(error)):
            raise RateLimited from error
        raise DownloadFailed(_readable_error(error)) from error


def _readable_error(error):
    text = re.sub(r"^ERROR:\s*", "", str(error))
    text = re.sub(r"^\[[^\]]+\]\s*(\S+:\s*)?", "", text)
    return text.strip() or "Unknown error"


def _video_url(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


class _SilentLogger:
    def debug(self, message):
        pass

    warning = error = info = debug

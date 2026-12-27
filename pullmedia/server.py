import hmac
import logging
import os
import secrets
import threading
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from pullmedia import downloader, naming
from pullmedia.jobs import AUDIO, VIDEO, Job
from pullmedia.pace import Pacer
from pullmedia.settings import InvalidSetting

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
PORT = 8765
TOKEN_HEADER = "X-PullMedia-Token"

PARALLEL_LOOKUPS = 3
MAX_REQUEST_BYTES = 1024 * 1024
MAX_TEXT_LENGTH = 500
MAX_FOLDERS_LISTED = 500
# The track number tag in an audio file cannot hold more than this.
MAX_PLAYLIST_INDEX = 65535

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


def create_app(settings, history, queue, port=PORT, pacer=None):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
    token = secrets.token_urlsafe(32)
    allowed_hosts = {f"{HOST}:{port}", f"localhost:{port}"}
    pacer = pacer or Pacer()
    videos = {}
    lookups = threading.BoundedSemaphore(PARALLEL_LOOKUPS)

    @app.before_request
    def check_caller():
        # A hostile site can point its own domain name at 127.0.0.1. The
        # browser then treats this app as part of that site, but still sends
        # the site's name in the Host header.
        if request.host not in allowed_hosts:
            abort(403, "Unknown host.")
        origin = request.headers.get("Origin")
        if origin is not None and origin != f"http://{request.host}":
            abort(403, "Requests from other sites are not allowed.")
        if request.path.startswith("/api/"):
            sent = request.headers.get(TOKEN_HEADER, "")
            if not hmac.compare_digest(sent.encode(), token.encode()):
                abort(403, "The app was restarted. Reload the page.")

    @app.after_request
    def add_security_headers(response):
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.errorhandler(Exception)
    def report_error(error):
        if isinstance(error, HTTPException):
            return jsonify(error=error.description), error.code
        if isinstance(error, (downloader.InvalidLink, naming.InvalidFolder, InvalidSetting)):
            return jsonify(error=str(error)), 400
        if isinstance(error, downloader.RateLimited):
            pacer.block()
            return jsonify(error=str(error)), 429
        if isinstance(error, downloader.DownloadFailed):
            return jsonify(error=str(error)), 502
        log.error("Unexpected server error", exc_info=error)
        return jsonify(error="Unexpected error. Details are in the terminal."), 500

    @app.get("/")
    def index():
        return render_template("index.html", token=token, save_roots=settings.shown())

    @app.post("/api/links")
    def open_link():
        link = downloader.parse_link(_text(_body(), "link"))
        if link.kind == "video":
            return jsonify(playlist_folder=None, video_ids=[link.id])
        with lookups:
            playlist = downloader.lookup_playlist(link.id)
        return jsonify(
            playlist_folder=naming.playlist_folder(playlist.title),
            video_ids=playlist.video_ids,
        )

    @app.post("/api/videos")
    def look_up_video():
        video_id = _text(_body(), "video_id")
        if not downloader.VIDEO_ID.fullmatch(video_id):
            abort(400, "This is not a video ID.")
        pacer.wait()
        with lookups:
            video = downloader.lookup_video(video_id)
        videos[video.id] = video
        return jsonify(
            id=video.id,
            title=video.title,
            channel=video.channel,
            duration=video.duration,
            artist=video.details.artist,
            album=video.details.album,
            song=video.details.song,
            downloaded=[kind for kind in (AUDIO, VIDEO) if history.contains(kind, video.id)],
        )

    @app.post("/api/jobs")
    def add_jobs():
        items = _body().get("items")
        if not isinstance(items, list) or not items:
            abort(400, "Nothing to download.")
        # All items are checked before the first is queued, so a mistake in
        # one row never leaves half a batch running.
        roots = settings.roots()
        jobs = [_read_job(item, roots) for item in items]
        return jsonify(ids=[queue.add(job) for job in jobs])

    @app.get("/api/jobs")
    def list_jobs():
        return jsonify(jobs=queue.snapshot())

    @app.post("/api/jobs/<job_id>/retry")
    def retry_job(job_id):
        try:
            queue.retry(job_id)
        except KeyError:
            abort(404, "This download no longer exists.")
        return jsonify(ok=True)

    @app.post("/api/jobs/<job_id>/cancel")
    def cancel_job(job_id):
        try:
            queue.cancel(job_id)
        except KeyError:
            abort(404, "This download no longer exists.")
        return jsonify(ok=True)

    @app.post("/api/jobs/cancel")
    def cancel_all_jobs():
        queue.cancel_all()
        return jsonify(ok=True)

    @app.get("/api/folders")
    def list_folders():
        return jsonify({kind: _folders(root) for kind, root in settings.roots().items()})

    @app.post("/api/settings")
    def change_settings():
        body = _body()
        settings.update({kind: _text(body, kind) for kind in (AUDIO, VIDEO)})
        return jsonify(settings.shown())

    def _read_job(item, roots):
        if not isinstance(item, dict):
            abort(400, "The request is not valid.")
        kind = _text(item, "kind")
        if kind not in roots:
            abort(400, "Choose audio or video.")
        video = videos.get(_text(item, "video_id"))
        if video is None:
            abort(400, "Look up this video again.")
        folder = _text(item, "folder")
        naming.resolve_folder(roots[kind], folder)
        index = item.get("playlist_index")
        if index is not None and (type(index) is not int or not 0 < index <= MAX_PLAYLIST_INDEX):
            abort(400, "The playlist number is not valid.")
        details = naming.TrackDetails(
            _text(item, "artist"), _text(item, "album"), _text(item, "song")
        )
        return Job(kind, video, details, roots[kind], folder, index)

    return app


def _body():
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400, "The request is not valid.")
    return body


def _text(body, name):
    value = body.get(name)
    if not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH:
        abort(400, f"Missing or too long: {name}.")
    return value


def _folders(root):
    root = Path(root)
    found = []
    for current, names, _ in os.walk(root):
        names[:] = sorted(name for name in names if not name.startswith("."))
        found += [str((Path(current) / name).relative_to(root)) for name in names]
        if len(found) >= MAX_FOLDERS_LISTED:
            break
    return sorted(found[:MAX_FOLDERS_LISTED])

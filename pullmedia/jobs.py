import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from pullmedia import downloader
from pullmedia.naming import InvalidFolder, TrackDetails

log = logging.getLogger(__name__)

PARALLEL_DOWNLOADS = 3

AUDIO = "audio"
VIDEO = "video"

QUEUED = "queued"
DOWNLOADING = "downloading"
DONE = "done"
FAILED = "failed"
CANCELLING = "cancelling"
CANCELLED = "cancelled"

ACTIVE = (QUEUED, DOWNLOADING, CANCELLING)


@dataclass
class Job:
    kind: str
    video: downloader.Video
    details: TrackDetails
    folder: str
    playlist_index: int | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = QUEUED
    progress: float = 0.0
    error: str | None = None
    path: Path | None = None


class DownloadQueue:
    def __init__(self, roots, history):
        """roots maps each kind, audio and video, to its download folder."""
        self._roots = roots
        self._history = history
        self._jobs = {}
        self._lock = threading.Lock()
        self._workers = ThreadPoolExecutor(PARALLEL_DOWNLOADS, "download")

    def add(self, job):
        """Queue a job. A repeat of one still in progress returns that one."""
        if job.kind not in self._roots:
            raise ValueError(f"Unknown kind: {job.kind}")
        with self._lock:
            for other in self._jobs.values():
                same = (other.kind, other.video.id, other.folder) == (job.kind, job.video.id, job.folder)
                if same and other.status in ACTIVE:
                    return other.id
            self._workers.submit(self._run, job)
            self._jobs[job.id] = job
        return job.id

    def retry(self, job_id):
        with self._lock:
            job = self._jobs[job_id]
            if job.status not in (FAILED, CANCELLED):
                return
            self._workers.submit(self._run, job)
            job.status, job.progress, job.error = QUEUED, 0.0, None

    def cancel(self, job_id):
        """A waiting job stops at once, a running one as soon as it can."""
        with self._lock:
            self._cancel(self._jobs[job_id])

    def cancel_all(self):
        with self._lock:
            for job in self._jobs.values():
                self._cancel(job)

    def _cancel(self, job):
        if job.status == QUEUED:
            job.status = CANCELLED
        elif job.status == DOWNLOADING:
            job.status = CANCELLING

    def snapshot(self):
        with self._lock:
            return [
                {
                    "id": job.id,
                    "video_id": job.video.id,
                    "kind": job.kind,
                    "title": job.video.title,
                    "folder": job.folder,
                    "status": job.status,
                    "progress": job.progress,
                    "error": job.error,
                    "file": job.path.name if job.path else None,
                }
                for job in self._jobs.values()
            ]

    def close(self, wait=False):
        """Drop waiting jobs. Downloads already running are left to finish."""
        self._workers.shutdown(wait=wait, cancel_futures=True)

    def _run(self, job):
        with self._lock:
            # A job that was cancelled while waiting, and perhaps retried
            # since, can still have an old turn in line. Only one may run.
            if job.status != QUEUED:
                return
            job.status = DOWNLOADING
        try:
            path = self._download(job)
        except downloader.Cancelled:
            self._update(job, status=CANCELLED, progress=0.0)
            return
        except Exception as error:
            self._update(job, status=FAILED, error=_reason(error))
            return
        try:
            self._history.add(job.kind, job.video.id, path)
        except OSError:
            log.exception("Could not save the download history")
        self._update(job, status=DONE, progress=1.0, path=path)

    def _download(self, job):
        root = self._roots[job.kind]

        def on_progress(fraction):
            self._update(job, progress=fraction)

        def is_cancelled():
            with self._lock:
                return job.status == CANCELLING

        if job.kind == AUDIO:
            return downloader.download_audio(
                job.video, job.details, root, job.folder, job.playlist_index, on_progress, is_cancelled
            )
        return downloader.download_video(
            job.video, root, job.folder, job.playlist_index, on_progress, is_cancelled
        )

    def _update(self, job, **changes):
        with self._lock:
            for name, value in changes.items():
                setattr(job, name, value)


def _reason(error):
    if isinstance(error, (downloader.DownloadFailed, InvalidFolder)):
        return str(error)
    if isinstance(error, OSError) and error.strerror:
        return f"Could not save the file: {error.strerror}"
    log.error("Unexpected download error", exc_info=error)
    return "Unexpected error. Details are in the terminal."

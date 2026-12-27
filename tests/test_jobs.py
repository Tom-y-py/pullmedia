import errno
import threading
import time
from pathlib import Path

import pytest

from pullmedia import downloader
from pullmedia.downloader import DownloadFailed, Video
from pullmedia.history import History
from pullmedia.jobs import DownloadQueue, Job
from pullmedia.naming import TrackDetails


def make_job(video_id, kind="audio", folder="Music", **extra):
    details = TrackDetails("Artist", "", video_id)
    video = Video(video_id, video_id, "Channel", None, 1, details, {}, 0)
    return Job(kind, video, details, folder, **extra)


def wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


class FakeDownloads:
    """Each download waits until the test releases it."""

    def __init__(self):
        self.release = threading.Event()
        self.errors = {}
        self.started = []

    def audio(self, video, details, root, folder, playlist_index, on_progress, is_cancelled):
        return self.run(video, on_progress, playlist_index, is_cancelled)

    def video(self, video, root, folder, playlist_index, on_progress, is_cancelled):
        return self.run(video, on_progress, playlist_index, is_cancelled)

    def run(self, video, on_progress, playlist_index, is_cancelled):
        self.started.append((video.id, playlist_index))
        on_progress(0.5)
        while not self.release.wait(0.005):
            if is_cancelled():
                raise downloader.Cancelled
        if video.id in self.errors:
            raise self.errors[video.id]
        return Path(f"/files/{video.id}")


@pytest.fixture
def downloads(monkeypatch):
    fake = FakeDownloads()
    monkeypatch.setattr(downloader, "download_audio", fake.audio)
    monkeypatch.setattr(downloader, "download_video", fake.video)
    yield fake
    fake.release.set()


@pytest.fixture
def history(tmp_path):
    return History(tmp_path / "history.json")


@pytest.fixture
def queue(downloads, history, tmp_path):
    queue = DownloadQueue({"audio": tmp_path / "a", "video": tmp_path / "v"}, history)
    yield queue
    downloads.release.set()
    queue.close(wait=True)


def statuses(queue):
    return {job["video_id"]: job["status"] for job in queue.snapshot()}


def finished(queue):
    return all(status in ("done", "failed") for status in statuses(queue).values())


def test_three_run_at_once_and_the_rest_wait(queue, downloads):
    for number in range(5):
        queue.add(make_job(f"v{number}"))
    wait_until(lambda: len(downloads.started) == 3)
    time.sleep(0.05)
    assert list(statuses(queue).values()) == ["downloading"] * 3 + ["queued"] * 2
    assert queue.snapshot()[0]["progress"] == 0.5

    downloads.release.set()
    wait_until(lambda: finished(queue))
    assert set(statuses(queue).values()) == {"done"}
    assert len(downloads.started) == 5


def test_failures_do_not_stop_the_rest(queue, downloads, history):
    downloads.errors = {
        "gone": DownloadFailed("Video unavailable"),
        "full": OSError(errno.ENOSPC, "No space left on device"),
        "bug": KeyError("secret internals"),
    }
    downloads.release.set()
    for video_id in ["gone", "full", "bug", "fine", "good"]:
        queue.add(make_job(video_id))
    wait_until(lambda: finished(queue))

    errors = {job["video_id"]: job["error"] for job in queue.snapshot()}
    assert errors == {
        "gone": "Video unavailable",
        "full": "Could not save the file: No space left on device",
        "bug": "Unexpected error. Details are in the terminal.",
        "fine": None,
        "good": None,
    }
    assert history.contains("audio", "fine") and not history.contains("audio", "gone")


def test_retry_runs_a_failed_job_again(queue, downloads, history):
    downloads.errors = {"v": DownloadFailed("Network problem")}
    downloads.release.set()
    job_id = queue.add(make_job("v"))
    wait_until(lambda: statuses(queue)["v"] == "failed")

    downloads.errors = {}
    queue.retry(job_id)
    wait_until(lambda: statuses(queue)["v"] == "done")
    assert queue.snapshot()[0]["error"] is None
    assert history.contains("audio", "v")

    queue.retry(job_id)
    assert statuses(queue)["v"] == "done"
    assert len(downloads.started) == 2


def test_cancelling_a_waiting_and_a_running_job(queue, downloads, history):
    ids = {name: queue.add(make_job(name)) for name in ["a", "b", "c", "waiting", "last"]}
    wait_until(lambda: len(downloads.started) == 3)
    queue.cancel(ids["waiting"])
    assert statuses(queue)["waiting"] == "cancelled"
    queue.cancel(ids["a"])
    wait_until(lambda: statuses(queue)["a"] == "cancelled")
    wait_until(lambda: statuses(queue)["last"] == "downloading")

    downloads.release.set()
    wait_until(lambda: list(statuses(queue).values()).count("done") == 3)
    assert statuses(queue)["waiting"] == "cancelled"
    assert "waiting" not in [name for name, _ in downloads.started]
    assert not history.contains("audio", "a")
    queue.cancel(ids["b"])
    assert statuses(queue)["b"] == "done"


def test_job_cancelled_while_waiting_and_retried_runs_once(queue, downloads):
    for name in ["a", "b", "c"]:
        queue.add(make_job(name))
    job_id = queue.add(make_job("again"))
    for _ in range(3):
        queue.cancel(job_id)
        queue.retry(job_id)
    downloads.release.set()
    wait_until(lambda: set(statuses(queue).values()) == {"done"})
    queue.close(wait=True)
    assert [name for name, _ in downloads.started].count("again") == 1


def test_cancel_all(queue, downloads):
    for number in range(6):
        queue.add(make_job(f"v{number}"))
    wait_until(lambda: len(downloads.started) == 3)
    queue.cancel_all()
    wait_until(lambda: set(statuses(queue).values()) == {"cancelled"})
    assert len(downloads.started) == 3


def test_adding_the_same_download_twice_runs_it_once(queue, downloads):
    first = queue.add(make_job("v"))
    assert queue.add(make_job("v")) == first
    assert queue.add(make_job("v", folder="Other")) != first
    assert queue.add(make_job("v", kind="video")) != first
    assert len(queue.snapshot()) == 3


@pytest.mark.parametrize("kind", ["audio", "video"])
def test_playlist_number_reaches_the_download(queue, downloads, kind):
    downloads.release.set()
    queue.add(make_job("v", kind=kind, playlist_index=7))
    wait_until(lambda: finished(queue))
    assert downloads.started == [("v", 7)]


def test_unwritable_history_does_not_fail_a_finished_download(queue, downloads, history, monkeypatch):
    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(history, "add", fail)
    downloads.release.set()
    queue.add(make_job("v"))
    wait_until(lambda: finished(queue))
    assert statuses(queue) == {"v": "done"}


def test_close_drops_waiting_jobs(queue, downloads):
    for number in range(5):
        queue.add(make_job(f"v{number}"))
    wait_until(lambda: len(downloads.started) == 3)
    queue.close()
    downloads.release.set()
    wait_until(lambda: list(statuses(queue).values()).count("done") == 3)
    time.sleep(0.05)
    assert len(downloads.started) == 3

"""Uses the real YouTube. Run by hand: python -m pytest -m live -s"""
import json
import subprocess
import time

import pytest
from mutagen.mp4 import MP4

from pullmedia import downloader

pytestmark = pytest.mark.live

SONG = "https://www.youtube.com/watch?v=LrM_Y39Gmhk"
PLAYLIST = "https://www.youtube.com/playlist?list=PLx53r85FKaLx0TOR7BzqDq-yEmTRDBKFI"
VIDEO = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
PLAYLIST_TRACKS = 3


def streams(path):
    output = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,height,channels", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return json.loads(output)["streams"]


def test_song(tmp_path):
    video = downloader.lookup_video(downloader.parse_link(SONG).id)
    path = downloader.download_audio(video, video.details, tmp_path, "Fun")
    print(f"\n{path.relative_to(tmp_path)} {streams(path)}")
    assert path.parent == tmp_path / "Fun"
    assert streams(path)[0]["codec_name"] == "aac"
    assert MP4(path)["covr"][0][:2] == b"\xff\xd8"
    assert MP4(path)["\xa9nam"] == [video.details.song]


def test_playlist(tmp_path):
    playlist = downloader.lookup_playlist(downloader.parse_link(PLAYLIST).id)
    folder = f"Fun/{downloader.naming.playlist_folder(playlist.title)}"
    print(f"\n{playlist.title}: {len(playlist.video_ids)} tracks")
    for video_id in playlist.video_ids[:PLAYLIST_TRACKS]:
        video = downloader.lookup_video(video_id)
        path = downloader.download_audio(video, video.details, tmp_path, folder)
        print(path.relative_to(tmp_path))
    assert len(list((tmp_path / folder).iterdir())) == PLAYLIST_TRACKS


def test_video(tmp_path):
    seen = []
    video = downloader.lookup_video(downloader.parse_link(VIDEO).id)
    path = downloader.download_video(video, tmp_path, "Films", on_progress=seen.append)
    print(f"\n{path.relative_to(tmp_path)} {streams(path)}")
    assert streams(path)[0]["codec_name"] == "h264"
    assert streams(path)[0]["height"] == 1080
    assert seen == sorted(seen)


def test_cancelling_a_running_video(tmp_path):
    video = downloader.lookup_video(downloader.parse_link(VIDEO).id)
    seen = []
    cancelled_at = []

    def is_cancelled():
        if not cancelled_at and seen and seen[-1] > 0.1:
            cancelled_at.append(time.monotonic())
        return bool(cancelled_at)

    with pytest.raises(downloader.Cancelled):
        downloader.download_video(video, tmp_path, "Films", on_progress=seen.append, is_cancelled=is_cancelled)
    print(f"\nstopped at {seen[-1]:.0%}, {time.monotonic() - cancelled_at[0]:.2f}s after cancelling")
    assert seen[-1] < 0.5
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_missing_video_has_a_readable_reason():
    with pytest.raises(downloader.DownloadFailed) as error:
        downloader.lookup_video("aaaaaaaaaaa")
    print(f"\n{error.value}")

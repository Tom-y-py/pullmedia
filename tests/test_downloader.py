import subprocess
import time
from pathlib import Path

import pytest
import yt_dlp
from mutagen.mp4 import MP4

from pullmedia import downloader
from pullmedia.downloader import DownloadFailed, InvalidLink, Link, parse_link
from pullmedia.naming import InvalidFolder, TrackDetails

ID = "LrM_Y39Gmhk"
DETAILS = TrackDetails("Kevin MacLeod", "", "Monkeys Spinning Monkeys")


def make_video(age=0):
    return downloader.Video(
        id=ID, title="t", channel="c", upload_date=None, duration=1, details=DETAILS,
        lookup={"id": ID}, looked_up_at=time.monotonic() - age,
    )


@pytest.mark.parametrize(
    "text, expected",
    [
        (f"https://www.youtube.com/watch?v={ID}", Link("video", ID)),
        (f"  https://youtu.be/{ID}?si=abc&t=5\n", Link("video", ID)),
        (f"https://music.youtube.com/watch?v={ID}&list=PL123", Link("video", ID)),
        (f"https://m.youtube.com/shorts/{ID}", Link("video", ID)),
        ("https://www.youtube.com/playlist?list=PL_12-3", Link("playlist", "PL_12-3")),
    ],
)
def test_youtube_links_are_accepted(text, expected):
    assert parse_link(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hello",
        f"http://www.youtube.com/watch?v={ID}",
        f"https://example.com/watch?v={ID}",
        f"https://youtube.com.example.com/watch?v={ID}",
        f"https://youtube.com@example.com/watch?v={ID}",
        f"https://example.com/#https://youtube.com/watch?v={ID}",
        "https://127.0.0.1/watch?v=" + ID,
        "https://[bad/watch",
        "file:///etc/passwd",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=" + ID + "%26x",
        "https://www.youtube.com/@channel",
        "https://www.youtube.com/playlist?list=../../x",
        "https://www.youtube.com/redirect?q=https://example.com",
    ],
)
def test_other_links_are_rejected(text):
    with pytest.raises(InvalidLink):
        parse_link(text)


@pytest.fixture
def fake_youtube(monkeypatch, sample_audio, sample_thumbnail):
    class FakeYoutubeDL:
        error = None
        reuse_error = None
        calls = []
        thumbnail = sample_thumbnail.read_bytes()
        on_save = staticmethod(lambda options: None)

        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def process_ie_result(self, info, download):
            self.calls.append("reused lookup")
            return self.save(self.error or self.reuse_error)

        def extract_info(self, url, download):
            self.calls.append("new lookup")
            return self.save(self.error)

        def save(self, error):
            target = Path(self.options["outtmpl"]["default"].replace("%(ext)s", "m4a"))
            target.write_bytes(sample_audio.read_bytes())
            if self.options.get("writethumbnail") and self.thumbnail:
                target.with_suffix(".webp").write_bytes(self.thumbnail)
            FakeYoutubeDL.on_save(self.options)
            if error:
                raise yt_dlp.utils.DownloadError(error)
            return {}

    FakeYoutubeDL.calls = []
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYoutubeDL)
    return FakeYoutubeDL


def test_playlist_keeps_its_order_without_repeats(monkeypatch):
    entries = [{"id": "b"}, {"id": "a"}, None, {"id": "b"}]
    monkeypatch.setattr(downloader, "_extract", lambda *a, **k: {"title": "Mix", "entries": entries})
    assert downloader.lookup_playlist("PL1") == downloader.Playlist("Mix", ["b", "a"])


def test_empty_playlist_is_an_error(monkeypatch):
    monkeypatch.setattr(downloader, "_extract", lambda *a, **k: {"title": "Mix", "entries": []})
    with pytest.raises(DownloadFailed, match="empty or private"):
        downloader.lookup_playlist("PL1")


def test_audio_lands_in_the_folder_with_tags(fake_youtube, tmp_path):
    root = tmp_path / "root"
    path = downloader.download_audio(make_video(), DETAILS, root, "Music/Fun")
    assert path == root / "Music/Fun/Kevin_MacLeod-Single-Monkeys_Spinning_Monkeys.m4a"
    tags = MP4(path)
    assert tags["\xa9ART"] == ["Kevin MacLeod"]
    assert tags["\xa9nam"] == ["Monkeys Spinning Monkeys"]
    assert "\xa9alb" not in tags
    assert "trkn" not in tags


def test_playlist_position_becomes_the_track_number(fake_youtube, tmp_path):
    path = downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "Fun", playlist_index=65535)
    assert MP4(path)["trkn"] == [(65535, 0)]


def test_cover_is_the_square_middle_of_the_thumbnail(fake_youtube, tmp_path):
    path = downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "Fun")
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(MP4(path)["covr"][0])
    size = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height", "-of", "csv=p=0", cover],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert size == "mjpeg,180,180"


@pytest.mark.parametrize("thumbnail", [None, b"not a picture"])
def test_song_is_kept_when_the_cover_is_missing_or_broken(fake_youtube, tmp_path, thumbnail):
    fake_youtube.thumbnail = thumbnail
    path = downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "Fun")
    assert "covr" not in MP4(path)
    assert MP4(path)["\xa9nam"] == ["Monkeys Spinning Monkeys"]


@pytest.mark.parametrize("during", ["download", "tagging"])
def test_cancelling_leaves_no_files(fake_youtube, tmp_path, during):
    cancelled = []

    def on_save(options):
        cancelled.append(True)
        if during == "download":
            options["progress_hooks"][0]({"status": "downloading"})

    fake_youtube.on_save = staticmethod(on_save)
    root = tmp_path / "root"
    with pytest.raises(downloader.Cancelled):
        downloader.download_audio(make_video(), DETAILS, root, "Fun", is_cancelled=lambda: bool(cancelled))
    assert [p for p in root.rglob("*") if p.is_file()] == []
    assert fake_youtube.calls == ["reused lookup"]


def test_second_file_with_the_same_name_does_not_overwrite(fake_youtube, tmp_path):
    first = downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "Fun")
    second = downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "Fun")
    assert first.exists() and second.exists() and first != second


def test_failure_leaves_no_files_and_has_a_readable_reason(fake_youtube, tmp_path):
    fake_youtube.error = f"ERROR: [youtube] {ID}: Video unavailable"
    root = tmp_path / "root"
    with pytest.raises(DownloadFailed, match="^Video unavailable$"):
        downloader.download_audio(make_video(), DETAILS, root, "Fun")
    assert [p for p in root.rglob("*") if p.is_file()] == []


@pytest.mark.parametrize(
    "age, reuse_error, expected_calls",
    [
        (0, None, ["reused lookup"]),
        (0, "HTTP Error 403", ["reused lookup", "new lookup"]),
        (4 * 60 * 60, None, ["reused lookup"]),
        (6 * 60 * 60, None, ["new lookup"]),
    ],
)
def test_lookup_is_reused_only_while_it_works(fake_youtube, tmp_path, age, reuse_error, expected_calls):
    fake_youtube.reuse_error = reuse_error
    path = downloader.download_audio(make_video(age), DETAILS, tmp_path / "root", "Fun")
    assert path.exists()
    assert fake_youtube.calls == expected_calls


@pytest.mark.parametrize("message", [
    "Sign in to confirm you\u2019re not a bot. Use --cookies",
    "The current session has been rate-limited by YouTube for up to an hour.",
    "HTTP Error 429: Too Many Requests",
])
def test_block_is_recognised_and_not_tried_again(fake_youtube, tmp_path, message):
    fake_youtube.error = message
    with pytest.raises(downloader.RateLimited, match="^YouTube is limiting requests"):
        downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "Fun")
    assert fake_youtube.calls == ["reused lookup"]


def test_bad_folder_is_rejected_before_downloading(fake_youtube, tmp_path):
    with pytest.raises(InvalidFolder):
        downloader.download_audio(make_video(), DETAILS, tmp_path / "root", "../outside")
    assert not (tmp_path / "outside").exists()


def test_progress_only_moves_forward_for_a_video():
    seen = []
    hook = downloader._progress_hook(seen.append)
    for filename, vcodec in [("picture", "avc1"), ("sound", "none")]:
        for done in (0, 50, 100):
            hook({
                "status": "downloading", "filename": filename, "total_bytes": 100,
                "downloaded_bytes": done, "info_dict": {"vcodec": vcodec},
            })
    assert seen == sorted(seen)
    assert seen[0] == 0 and seen[-1] == 1

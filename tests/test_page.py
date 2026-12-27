"""Drives the real page, server and queue in a browser. Only YouTube is fake."""
import re
import socket
import threading
from pathlib import Path

import pytest
import yt_dlp
from mutagen.mp4 import MP4
from playwright.sync_api import expect
from werkzeug.serving import make_server

from pullmedia.history import History
from pullmedia.jobs import DownloadQueue
from pullmedia.pace import Pacer
from pullmedia.server import create_app
from pullmedia.settings import Settings

ATTACK = "<img src=x onerror=window.hacked=1><script>window.hacked=1</script>"
PLAYLIST_LINK = "https://www.youtube.com/playlist?list=PL123"


def link(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


class FakeYoutube:
    def __init__(self, sample):
        self.sample = sample
        self.playlist_title = "Best of: 1995"
        self.playlist = ["playlist--1", "playlist--2"]
        self.titles = {
            "song------1": "Rammstein - Sonne (Official Video)",
            "playlist--1": "First song",
            "playlist--2": "Second song",
            "attack----1": ATTACK,
        }
        self.failing_downloads = set()
        self.lookups_until_block = None
        self.asked = []
        self.hold = threading.Event()
        self.hold.set()

    def info(self, video_id):
        self.asked.append(video_id)
        if self.lookups_until_block is not None:
            self.lookups_until_block -= 1
            if self.lookups_until_block < 0:
                raise yt_dlp.utils.DownloadError(
                    f"ERROR: [youtube] {video_id}: Sign in to confirm you\u2019re not a bot. Use --cookies"
                )
        if video_id not in self.titles:
            raise yt_dlp.utils.DownloadError(f"ERROR: [youtube] {video_id}: Video unavailable")
        channel = ATTACK if video_id.startswith("attack") else "Some Channel"
        return {"id": video_id, "title": self.titles[video_id], "channel": channel, "upload_date": "20240315"}

    def create(self, options):
        return FakeYoutubeDL(self, options)


class FakeYoutubeDL:
    def __init__(self, youtube, options):
        self.youtube, self.options = youtube, options

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    @staticmethod
    def sanitize_info(info, remove_private_keys):
        return info

    def extract_info(self, url, download):
        if "playlist?" in url:
            entries = [{"id": video_id} for video_id in self.youtube.playlist]
            return {"title": self.youtube.playlist_title, "entries": entries}
        info = self.youtube.info(url.split("v=")[1])
        return self.process_ie_result(info, download) if download else info

    def process_ie_result(self, info, download):
        if info["id"] in self.youtube.failing_downloads:
            raise yt_dlp.utils.DownloadError(f"ERROR: Connection lost {ATTACK}")
        while not self.youtube.hold.wait(0.01):
            self.options["progress_hooks"][0]({
                "status": "downloading", "filename": "x", "total_bytes": 100, "downloaded_bytes": 40,
            })
        extension = "mp4" if "merge_output_format" in self.options else "m4a"
        target = self.options["outtmpl"]["default"].replace("%(ext)s", extension)
        Path(target).write_bytes(self.youtube.sample.read_bytes())
        return info


@pytest.fixture
def youtube(monkeypatch, sample_audio):
    fake = FakeYoutube(sample_audio)
    monkeypatch.setattr(yt_dlp, "YoutubeDL", type("Fake", (), {
        "__new__": lambda cls, options: fake.create(options),
        "sanitize_info": staticmethod(FakeYoutubeDL.sanitize_info),
    }))
    return fake


@pytest.fixture
def history(tmp_path):
    return History(tmp_path / "history.json")


@pytest.fixture
def problems():
    return []


@pytest.fixture
def app_page(page, youtube, history, tmp_path, problems):
    roots = {"audio": tmp_path / "audio", "video": tmp_path / "video"}
    settings = Settings(tmp_path / "settings.json", roots)
    queue = DownloadQueue(history)
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    app = create_app(settings, history, queue, port, Pacer(seconds=0.05))
    server = make_server("127.0.0.1", port, app, threaded=True, fd=listener.fileno())
    threading.Thread(target=server.serve_forever, daemon=True).start()

    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda message: problems.append(message.text) if "Content Security" in message.text else None)
    page.goto(f"http://127.0.0.1:{port}/")
    yield page
    assert problems == []
    page.close()
    server.shutdown()
    queue.close(wait=True)
    listener.close()


def look_up(page, *links):
    page.get_by_label("Videos or playlists").fill("\n".join(links))
    page.get_by_role("button", name="Look up").click()


def row(page, text):
    return page.locator("#rows tr").filter(has_text=text)


def files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_from_links_to_finished_audio_files(app_page, tmp_path):
    look_up(app_page, link("song------1"), PLAYLIST_LINK)
    expect(app_page.get_by_role("button", name="Download 3")).to_be_enabled()

    song = row(app_page, "Sonne")
    expect(song.get_by_label("Artist")).to_have_value("Rammstein")
    song.get_by_label("Album").fill("Mutter")
    song.get_by_label("Download this").uncheck()
    app_page.get_by_label("Artist for ticked rows").fill("Jay-Z")
    app_page.get_by_role("button", name="Apply").click()
    expect(song.get_by_label("Artist")).to_have_value("Rammstein")
    song.get_by_label("Download this").check()

    app_page.get_by_label("Folder", exact=True).fill("Music/Fun")
    app_page.get_by_role("button", name="Download 3").click()
    expect(app_page.get_by_text("3 of 3 done")).to_be_visible()
    expect(app_page.locator("#review")).to_be_hidden()

    assert files(tmp_path / "audio") == [
        "Music/Fun/Best of 1995/Jay_Z-Single-First_Song.m4a",
        "Music/Fun/Best of 1995/Jay_Z-Single-Second_Song.m4a",
        "Music/Fun/Rammstein-Mutter-Sonne.m4a",
    ]
    assert MP4(tmp_path / "audio/Music/Fun/Rammstein-Mutter-Sonne.m4a")["\xa9alb"] == ["Mutter"]


def test_videos_from_a_playlist_without_a_subfolder(app_page, tmp_path):
    look_up(app_page, PLAYLIST_LINK)
    expect(app_page.get_by_role("button", name="Download 2")).to_be_enabled()
    app_page.get_by_label("Video", exact=True).check()
    expect(row(app_page, "First song").get_by_label("Artist")).to_be_hidden()
    expect(app_page.locator("#save-root")).to_have_text(f"Saved inside {tmp_path / 'video'}")
    app_page.get_by_label("own subfolder").uncheck()
    app_page.get_by_label("Folder", exact=True).fill("Talks")
    app_page.get_by_label("Folder", exact=True).press("Enter")
    expect(app_page.get_by_text("2 of 2 done")).to_be_visible()
    assert files(tmp_path / "video") == [
        "Talks/01 - 2024-03-15 - Some Channel - First song [playlist--1].mp4",
        "Talks/02 - 2024-03-15 - Some Channel - Second song [playlist--2].mp4",
    ]


def test_code_in_titles_is_shown_as_text(app_page, youtube, tmp_path):
    youtube.playlist = ["attack----1"]
    youtube.playlist_title = ATTACK
    youtube.failing_downloads = {"attack----1"}
    look_up(app_page, PLAYLIST_LINK, f"https://evil.example/{ATTACK.replace(' ', '')}")
    expect(app_page.locator("#rows a")).to_have_text(ATTACK)
    app_page.get_by_label("Folder", exact=True).fill("Fun")
    app_page.get_by_role("button", name="Download 1").click()
    expect(app_page.locator("#jobs .error")).to_have_text(f"Connection lost {ATTACK}")
    assert app_page.locator("main img, main script").count() == 0
    assert app_page.evaluate("window.hacked") is None


def test_browser_blocks_injected_code_as_a_second_line_of_defence(app_page, problems):
    blocked = app_page.evaluate("""(attack) => new Promise((resolve) => {
        document.addEventListener("securitypolicyviolation", (event) => resolve(event.violatedDirective));
        document.body.insertAdjacentHTML("beforeend", attack);
    })""", "<img src='/missing' onerror='window.hacked=1'>")
    assert blocked == "script-src-attr"
    assert app_page.evaluate("window.hacked") is None
    assert problems and all("inline event handler" in problem for problem in problems)
    problems.clear()


def test_bad_links_stay_in_the_box_with_a_reason(app_page):
    look_up(app_page, "https://example.com/x", link("song------1"))
    expect(row(app_page, "Sonne")).to_be_visible()
    expect(app_page.locator("#link-errors")).to_contain_text("Only https links to YouTube are accepted.")
    expect(app_page.get_by_label("Videos or playlists")).to_have_value("https://example.com/x")


def test_missing_video_does_not_block_the_others(app_page):
    look_up(app_page, link("missing---1"), link("song------1"))
    expect(row(app_page, "missing---1")).to_contain_text("Video unavailable")
    expect(app_page.get_by_role("button", name="Download 1")).to_be_enabled()


@pytest.mark.parametrize("how", ["retry button", "pasting the link again"])
def test_failed_lookup_can_be_repeated(app_page, youtube, how):
    title = youtube.titles.pop("song------1")
    look_up(app_page, link("song------1"))
    expect(row(app_page, "song------1")).to_contain_text("Video unavailable")
    youtube.titles["song------1"] = title
    if how == "retry button":
        row(app_page, "song------1").get_by_role("button", name="Retry").click()
    else:
        look_up(app_page, link("song------1"))
    expect(app_page.get_by_role("button", name="Download 1")).to_be_enabled()
    expect(row(app_page, "Sonne")).not_to_contain_text("Video unavailable")
    expect(app_page.get_by_role("button", name="Retry")).to_be_hidden()


def long_playlist(youtube, length):
    youtube.playlist = [f"long{number:07d}" for number in range(length)]
    youtube.titles |= {video_id: f"Song {video_id}" for video_id in youtube.playlist}


def test_block_pauses_all_lookups_until_continue(app_page, youtube):
    long_playlist(youtube, 12)
    youtube.lookups_until_block = 4
    look_up(app_page, PLAYLIST_LINK)
    notice = app_page.locator("#paused")
    expect(notice).to_contain_text("YouTube is limiting requests")
    expect(app_page.locator("#lookup-status")).to_have_text("Looked up 4 of 12")
    expect(app_page.get_by_role("button", name="Download 4")).to_be_enabled()
    expect(app_page.locator("#rows")).not_to_contain_text("cookies")
    app_page.wait_for_timeout(300)
    assert len(youtube.asked) <= 4 + 3

    app_page.get_by_role("button", name="Continue").click()
    expect(notice).to_be_visible()
    youtube.lookups_until_block = None
    app_page.get_by_role("button", name="Continue").click()
    expect(app_page.get_by_role("button", name="Download 12")).to_be_enabled()
    expect(notice).to_be_hidden()
    expect(app_page.locator("#lookup-status")).to_have_text("")
    expect(app_page.locator("#rows a")).to_have_text([f"Song {video_id}" for video_id in youtube.playlist])


def test_clearing_the_list_ends_the_pause(app_page, youtube):
    long_playlist(youtube, 6)
    youtube.lookups_until_block = 1
    look_up(app_page, PLAYLIST_LINK)
    expect(app_page.locator("#paused")).to_be_visible()
    app_page.get_by_role("button", name="Clear list").click()
    expect(app_page.locator("#paused")).to_be_hidden()
    expect(app_page.locator("#lookup-status")).to_have_text("")
    youtube.lookups_until_block = None
    look_up(app_page, link("song------1"))
    expect(app_page.get_by_role("button", name="Download 1")).to_be_enabled()


def test_long_list_says_why_it_is_slow(app_page, youtube):
    long_playlist(youtube, 45)
    look_up(app_page, PLAYLIST_LINK)
    expect(app_page.locator("#lookup-status")).to_contain_text("Long lists go slower")
    expect(app_page.get_by_role("button", name="Download 45")).to_be_enabled()


def test_song_pasted_alone_joins_its_playlist(app_page, tmp_path):
    look_up(app_page, link("playlist--2"))
    song = row(app_page, "Second song")
    song.get_by_label("Artist").fill("Edited")
    song.get_by_label("Download this").uncheck()
    look_up(app_page, PLAYLIST_LINK)
    expect(row(app_page, "First song").get_by_label("Download this")).to_be_enabled()
    expect(song.get_by_label("Artist")).to_have_value("Edited")
    expect(song.get_by_label("Download this")).not_to_be_checked()
    expect(app_page.locator("#rows a")).to_have_text(["First song", "Second song"])
    song.get_by_label("Download this").check()
    app_page.get_by_label("Folder", exact=True).fill("Fun")
    app_page.get_by_role("button", name="Download 2").click()
    expect(app_page.get_by_text("2 of 2 done")).to_be_visible()
    path = tmp_path / "audio/Fun/Best of 1995/Edited-Single-Second_Song.m4a"
    assert MP4(path)["trkn"] == [(2, 0)]


def test_failed_download_can_be_retried(app_page, youtube, tmp_path):
    youtube.failing_downloads = {"song------1"}
    look_up(app_page, link("song------1"))
    app_page.get_by_label("Folder", exact=True).fill("Fun")
    app_page.get_by_role("button", name="Download 1").click()
    expect(app_page.get_by_text("0 of 1 done, 1 failed")).to_be_visible()
    youtube.failing_downloads = set()
    app_page.get_by_role("button", name="Retry").click()
    expect(app_page.get_by_text("1 of 1 done")).to_be_visible()
    assert files(tmp_path / "audio") == ["Fun/Rammstein-Single-Sonne.m4a"]


def test_cancel_one_then_all_then_retry(app_page, youtube, tmp_path):
    youtube.hold.clear()
    look_up(app_page, link("song------1"), PLAYLIST_LINK)
    app_page.get_by_label("Folder", exact=True).fill("Fun")
    app_page.get_by_role("button", name="Download 3").click()
    song = app_page.locator("#jobs li").filter(has_text="Sonne")
    expect(song).to_contain_text("40%")
    song.get_by_role("button", name="Cancel").click()
    expect(song).to_contain_text("Cancelled")
    expect(app_page.get_by_role("button", name="Back to review")).to_be_hidden()
    app_page.get_by_role("button", name="Cancel all").click()
    expect(app_page.get_by_text("0 of 3 done, 3 cancelled")).to_be_visible()
    expect(app_page.get_by_role("button", name="Cancel all")).to_be_hidden()
    assert files(tmp_path / "audio") == []

    youtube.hold.set()
    song.get_by_role("button", name="Retry").click()
    expect(app_page.get_by_text("1 of 3 done, 2 cancelled")).to_be_visible()
    assert files(tmp_path / "audio") == ["Fun/Rammstein-Single-Sonne.m4a"]
    app_page.get_by_role("button", name="Back to review").click()
    expect(app_page.get_by_role("button", name="Download 2")).to_be_enabled()


def test_already_downloaded_starts_unticked(app_page, history):
    history.add("audio", "song------1", "x")
    look_up(app_page, link("song------1"))
    song = row(app_page, "Sonne")
    expect(song).to_contain_text("already downloaded as audio")
    expect(song.get_by_label("Download this")).not_to_be_checked()
    app_page.get_by_label("Video", exact=True).check()
    expect(song.get_by_label("Download this")).to_be_checked()


def test_back_to_review_keeps_the_edits(app_page, youtube, tmp_path):
    youtube.failing_downloads = {"playlist--2"}
    look_up(app_page, link("song------1"), PLAYLIST_LINK)
    expect(app_page.get_by_role("button", name="Download 3")).to_be_enabled()
    row(app_page, "Sonne").get_by_label("Album").fill("Mutter")
    app_page.get_by_label("Folder", exact=True).fill("Fun")
    app_page.get_by_role("button", name="Download 3").click()
    expect(app_page.get_by_text("2 of 3 done, 1 failed")).to_be_visible()

    app_page.get_by_role("button", name="Back to review").click()
    expect(app_page.get_by_role("button", name="Back to review")).to_be_hidden()
    song = row(app_page, "Sonne")
    expect(song.get_by_label("Album")).to_have_value("Mutter")
    expect(song).to_contain_text("already downloaded as audio")
    expect(song.get_by_label("Download this")).not_to_be_checked()
    expect(row(app_page, "Second song").get_by_label("Download this")).to_be_checked()

    app_page.get_by_label("Video", exact=True).check()
    app_page.get_by_label("own subfolder").uncheck()
    youtube.failing_downloads = set()
    app_page.get_by_role("button", name="Download 3").click()
    expect(app_page.get_by_text("5 of 6 done, 1 failed")).to_be_visible()
    assert len(files(tmp_path / "video")) == 3
    assert "Fun/Rammstein-Mutter-Sonne.m4a" in files(tmp_path / "audio")


def test_output_folder_can_be_changed(app_page, tmp_path):
    app_page.get_by_role("button", name="Settings").click()
    audio = app_page.get_by_label("Save audio in")
    expect(audio).to_have_value(str(tmp_path / "audio"))
    audio.fill(str(tmp_path / "missing" / "folder"))
    app_page.get_by_role("button", name="Save", exact=True).click()
    expect(app_page.locator("#settings-error")).to_contain_text("does not exist")
    audio.fill(str(tmp_path / "New place"))
    app_page.get_by_role("button", name="Save", exact=True).click()
    expect(app_page.get_by_role("dialog")).to_be_hidden()

    look_up(app_page, link("song------1"))
    expect(app_page.locator("#save-root")).to_have_text(f"Saved inside {tmp_path / 'New place'}")
    app_page.get_by_label("Folder", exact=True).fill("Fun")
    app_page.get_by_role("button", name="Download 1").click()
    expect(app_page.get_by_text("1 of 1 done")).to_be_visible()
    assert files(tmp_path / "New place") == ["Fun/Rammstein-Single-Sonne.m4a"]
    app_page.reload()
    app_page.get_by_role("button", name="Settings").click()
    expect(audio).to_have_value(str(tmp_path / "New place"))


def test_page_fits_a_phone(app_page):
    app_page.set_viewport_size({"width": 390, "height": 800})
    look_up(app_page, PLAYLIST_LINK)
    expect(row(app_page, "Second song")).to_be_visible()
    assert app_page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_folder_problems_are_explained(app_page, tmp_path):
    look_up(app_page, link("song------1"))
    app_page.get_by_role("button", name="Download 1").click()
    expect(app_page.locator("#download-error")).to_have_text("Choose a folder first.")
    app_page.get_by_label("Folder", exact=True).fill("../outside")
    app_page.get_by_role("button", name="Download 1").click()
    expect(app_page.locator("#download-error")).to_contain_text("cannot start with")
    expect(row(app_page, "Sonne")).to_be_visible()
    assert files(tmp_path / "audio") == []

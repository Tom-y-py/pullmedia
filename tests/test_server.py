import re

import pytest

from pullmedia import downloader
from pullmedia.downloader import DownloadFailed, Playlist, Video
from pullmedia.history import History
from pullmedia.naming import TrackDetails
from pullmedia.server import MAX_REQUEST_BYTES, TOKEN_HEADER, create_app
from pullmedia.settings import Settings

ID = "LrM_Y39Gmhk"
HOME = "http://127.0.0.1:8765"


class FakeQueue:
    def __init__(self):
        self.jobs = []

    def add(self, job):
        self.jobs.append(job)
        return job.id

    def retry(self, job_id):
        if job_id not in [job.id for job in self.jobs]:
            raise KeyError(job_id)

    cancel = retry

    def cancel_all(self):
        pass

    def snapshot(self):
        return []


@pytest.fixture
def queue():
    return FakeQueue()


@pytest.fixture
def client(tmp_path, queue, monkeypatch):
    def lookup_video(video_id):
        return Video(video_id, "Title", "Channel", None, 60, TrackDetails("A", "", "S"), {}, 0)

    monkeypatch.setattr(downloader, "lookup_video", lookup_video)
    monkeypatch.setattr(downloader, "lookup_playlist", lambda id: Playlist("../My/Mix", [ID]))
    roots = {"audio": tmp_path / "audio", "video": tmp_path / "video"}
    history = History(tmp_path / "history.json")
    history.add("audio", ID, "x")
    return create_app(Settings(tmp_path / "settings.json", roots), history, queue).test_client()


@pytest.fixture
def token(client):
    page = client.get("/", base_url=HOME).text
    return re.search(r'name="pullmedia-token" content="([^"]+)"', page).group(1)


@pytest.fixture
def post(client, token):
    def send(path, body, **headers):
        return client.post(path, json=body, base_url=HOME, headers={TOKEN_HEADER: token} | headers)

    return send


def item(**changes):
    return {
        "video_id": ID, "kind": "audio", "folder": "Music", "artist": "A", "album": "", "song": "S",
    } | changes


def test_full_flow(post, queue):
    assert post("/api/links", {"link": f"https://youtu.be/{ID}"}).json == {
        "playlist_folder": None, "video_ids": [ID],
    }
    video = post("/api/videos", {"video_id": ID}).json
    assert (video["artist"], video["song"], video["downloaded"]) == ("A", "S", ["audio"])
    reply = post("/api/jobs", {"items": [item(artist="Fixed", folder="Music/Fun")]})
    assert reply.json == {"ids": [queue.jobs[0].id]}
    assert queue.jobs[0].details.artist == "Fixed"
    for action in ["retry", "cancel"]:
        assert post(f"/api/jobs/{queue.jobs[0].id}/{action}", {}).status_code == 200
        assert post(f"/api/jobs/unknown/{action}", {}).status_code == 404
    assert post("/api/jobs/cancel", {}).status_code == 200


def test_playlist_name_from_youtube_is_made_safe(post):
    reply = post("/api/links", {"link": "https://www.youtube.com/playlist?list=PL123"})
    assert reply.json["playlist_folder"] == "My Mix"


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", "127.0.0.1:9999", "127.0.0.1.evil.example:8765"])
@pytest.mark.parametrize("path", ["/", "/api/jobs", "/static/app.js"])
def test_other_host_names_are_rejected(client, token, host, path):
    reply = client.get(path, base_url=f"http://{host}", headers={TOKEN_HEADER: token})
    assert reply.status_code == 403
    assert token not in reply.text


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "", "http://localhost:3000", "http://127.0.0.1:87650"])
def test_requests_from_other_sites_are_rejected(post, queue, origin):
    post("/api/videos", {"video_id": ID})
    assert post("/api/jobs", {"items": [item()]}, Origin=origin).status_code == 403
    assert queue.jobs == []
    assert post("/api/jobs", {"items": [item()]}, Origin=HOME).status_code == 200


@pytest.mark.parametrize("sent", [None, "", "wrong", "ÿ"])
def test_every_api_address_needs_the_token(client, sent):
    headers = {} if sent is None else {TOKEN_HEADER: sent}
    checked = 0
    for rule in client.application.url_map.iter_rules():
        if rule.rule.startswith("/api/"):
            method = "POST" if "POST" in rule.methods else "GET"
            path = rule.rule.replace("<job_id>", "x")
            reply = client.open(path, method=method, json={}, base_url=HOME, headers=headers)
            assert reply.status_code == 403, rule.rule
            checked += 1
    assert checked == 9


def test_token_is_new_at_each_start(tmp_path):
    pages = [
        create_app(Settings(tmp_path / "s.json", {}), History(tmp_path / "h.json"), FakeQueue()).test_client().get("/", base_url=HOME).text
        for _ in range(2)
    ]
    assert pages[0] != pages[1]


@pytest.mark.parametrize("folder", ["../x", "/etc", "a/../../x", ".ssh", "", "a\x00b"])
def test_folders_outside_are_rejected_and_nothing_is_queued(post, queue, folder):
    post("/api/videos", {"video_id": ID})
    reply = post("/api/jobs", {"items": [item(), item(folder=folder)]})
    assert reply.status_code == 400
    assert queue.jobs == []


@pytest.mark.parametrize("link", ["http://127.0.0.1:8765/", "https://evil.example/watch?v=" + ID, "file:///etc/passwd"])
def test_other_links_are_rejected(post, link):
    assert post("/api/links", {"link": link}).status_code == 400


@pytest.mark.parametrize("body", [
    [], "x", {}, {"items": []}, {"items": "x"}, {"items": ["x"]}, {"items": [{}]},
    {"items": [item(video_id="unknown")]}, {"items": [item(kind="exe")]}, {"items": [item(artist=None)]},
    {"items": [item(song="x" * 501)]}, {"items": [item(playlist_index="1")]},
    {"items": [item(playlist_index=True)]}, {"items": [item(playlist_index=-1)]},
    {"items": [item(playlist_index=65536)]},
])
def test_malformed_requests_are_rejected(post, queue, body):
    post("/api/videos", {"video_id": ID})
    reply = post("/api/jobs", body)
    assert reply.status_code == 400
    assert reply.json["error"]
    assert queue.jobs == []


@pytest.mark.parametrize("raw", ["null", "{half", ""])
def test_unusable_json_is_rejected(client, token, raw):
    headers = {TOKEN_HEADER: token}
    reply = client.post("/api/jobs", data=raw, content_type="application/json", base_url=HOME, headers=headers)
    assert reply.status_code == 400


def test_settings_change_where_new_downloads_go(post, queue, tmp_path):
    post("/api/videos", {"video_id": ID})
    post("/api/jobs", {"items": [item()]})
    folders = {"audio": str(tmp_path / "new"), "video": ""}
    assert post("/api/settings", folders).json["audio"] == str(tmp_path / "new")
    post("/api/jobs", {"items": [item()]})
    assert [job.root for job in queue.jobs] == [tmp_path / "audio", tmp_path / "new"]


@pytest.mark.parametrize("body", [{}, {"audio": "/tmp"}, {"audio": 1, "video": ""}, {"audio": "~/.ssh", "video": ""}])
def test_bad_settings_are_rejected(post, body):
    reply = post("/api/settings", body)
    assert reply.status_code == 400 and reply.json["error"]


def test_form_posts_and_huge_requests_are_rejected(client, token):
    headers = {TOKEN_HEADER: token}
    form = client.post("/api/jobs", data={"items": "x"}, base_url=HOME, headers=headers)
    assert form.status_code == 415
    huge = client.post("/api/links", json={"link": "x" * MAX_REQUEST_BYTES}, base_url=HOME, headers=headers)
    assert huge.status_code == 413


def test_every_reply_has_security_headers(client):
    for path in ["/", "/missing", "/api/jobs"]:
        headers = client.get(path, base_url=HOME).headers
        policy = headers["Content-Security-Policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy
        assert "frame-ancestors 'none'" in policy
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert "Access-Control-Allow-Origin" not in headers


def test_errors_are_readable_but_hide_internals(post, monkeypatch):
    def fail(error):
        def lookup(video_id):
            raise error
        monkeypatch.setattr(downloader, "lookup_video", lookup)
        return post("/api/videos", {"video_id": ID})

    reply = fail(DownloadFailed("Private video"))
    assert (reply.status_code, reply.json["error"]) == (502, "Private video")
    reply = fail(RuntimeError("secret internals"))
    assert reply.status_code == 500
    assert "secret" not in reply.text


def test_folder_list_hides_working_folders_and_files(client, token, tmp_path):
    for name in ["Music/Chill", ".pullmedia-partial/tmp"]:
        (tmp_path / "audio" / name).mkdir(parents=True)
    (tmp_path / "audio" / "song.m4a").touch()
    reply = client.get("/api/folders", base_url=HOME, headers={TOKEN_HEADER: token})
    assert reply.json == {"audio": ["Music", "Music/Chill"], "video": []}

import json

import pytest

from pullmedia.settings import InvalidSetting, Settings


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Music").mkdir(parents=True)
    (home / ".ssh").mkdir()
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def defaults(home):
    return {"audio": home / "Music" / "YouTube", "video": home / "Videos" / "YouTube"}


@pytest.fixture
def settings(tmp_path, defaults):
    return Settings(tmp_path / "settings.json", defaults)


def change(settings, audio, video="~/Videos/YouTube"):
    settings.update({"audio": audio, "video": video})


def test_change_survives_a_restart_and_empty_restores_the_default(settings, home, defaults, tmp_path):
    change(settings, " ~/Music/New ")
    assert settings.shown() == {"audio": "~/Music/New", "video": "~/Videos/YouTube"}
    reopened = Settings(tmp_path / "settings.json", defaults)
    assert reopened.roots()["audio"] == home / "Music" / "New"
    change(reopened, "")
    assert reopened.roots() == defaults


@pytest.mark.parametrize("folder", [
    "Music", "~root/x", "~/.ssh", "~/.config/autostart", "~/Music/../.ssh", "/tmp/../etc", "~/shortcut",
    "~/Music/a\nb", "~/a\x00b", "~/missing/folder", "~/file", "/proc/x", "~/readonly",
])
def test_unsafe_or_unusable_folders_are_refused(settings, home, defaults, folder):
    (home / "shortcut").symlink_to(home / ".ssh")
    (home / "file").touch()
    (home / "readonly").mkdir(mode=0o500)
    with pytest.raises(InvalidSetting):
        change(settings, folder)
    assert settings.roots() == defaults
    assert list((home / ".ssh").iterdir()) == []


def test_one_bad_folder_changes_neither(settings, defaults):
    with pytest.raises(InvalidSetting):
        change(settings, "~/Music/New", "~/.ssh")
    assert settings.roots() == defaults


def test_checking_leaves_nothing_behind(settings, home):
    change(settings, "~/Music/New")
    assert list((home / "Music" / "New").iterdir()) == []


def test_bad_values_in_the_file_fall_back_to_defaults(tmp_path, defaults):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"audio": "~/.ssh", "video": 5, "other": "/x"}))
    assert Settings(path, defaults).roots() == defaults

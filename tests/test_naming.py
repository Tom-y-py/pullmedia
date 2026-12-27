import pytest

from pullmedia.naming import (
    InvalidFolder,
    TrackDetails,
    audio_filename,
    guess_details,
    playlist_folder,
    resolve_folder,
    unique_path,
    video_filename,
)


@pytest.mark.parametrize(
    "artist, album, song, expected",
    [
        ("Rammstein", "Herzeleid", "Du riechst so gut", "Rammstein-Herzeleid-Du_Riechst_So_Gut.m4a"),
        ("Rammstein", "", "Du riechst so gut", "Rammstein-Single-Du_Riechst_So_Gut.m4a"),
        ("Rammstein", "  ", "Sonne", "Rammstein-Single-Sonne.m4a"),
        ("Jay-Z", "The Black Album", "99 Problems", "Jay_Z-The_Black_Album-99_Problems.m4a"),
        ("Die Ärzte", "Geräusch", "Für immer", "Die_Ärzte-Geräusch-Für_Immer.m4a"),
        ("AC/DC", "Back in Black", "Hells Bells", "AC_DC-Back_In_Black-Hells_Bells.m4a"),
        ("Nirvana", "", "Don't Stop?", "Nirvana-Single-Dont_Stop.m4a"),
        ("Rammstein", "Made In Germany 1995 – 2011", "Sonne", "Rammstein-Made_In_Germany_1995_2011-Sonne.m4a"),
        ("!!!", "÷", "../../etc/passwd", "Unknown-Unknown-Etc_Passwd.m4a"),
    ],
)
def test_audio_filename(artist, album, song, expected):
    assert audio_filename(TrackDetails(artist, album, song)) == expected


def test_decomposed_umlaut_gives_the_same_name():
    composed = audio_filename(TrackDetails("Bj\u00f6rk", "", "Joga"))
    decomposed = audio_filename(TrackDetails("Bjo\u0308rk", "", "Joga"))
    assert composed == decomposed


@pytest.mark.parametrize(
    "info, expected",
    [
        (
            {"artists": ["Rammstein"], "album": "Herzeleid", "track": "Du riechst so gut", "title": "x"},
            TrackDetails("Rammstein", "Herzeleid", "Du riechst so gut"),
        ),
        (
            {"title": "Rammstein - Du Riechst So Gut '95 (Official 4K Video)", "channel": "Rammstein Official"},
            TrackDetails("Rammstein", "", "Du Riechst So Gut '95"),
        ),
        (
            {"title": "Daft Punk - Around the World [Official Audio]", "channel": "Daft Punk"},
            TrackDetails("Daft Punk", "", "Around the World"),
        ),
        (
            {"title": "Artist - Song (Live Video)", "channel": "Artist"},
            TrackDetails("Artist", "", "Song (Live Video)"),
        ),
        (
            {"title": "Sonne", "channel": "Rammstein - Topic"},
            TrackDetails("Rammstein", "", "Sonne"),
        ),
        ({"title": "Sonne", "channel": "RammsteinVEVO"}, TrackDetails("Rammstein", "", "Sonne")),
        ({"title": None, "channel": None}, TrackDetails("", "", "")),
    ],
)
def test_guess_details(info, expected):
    assert guess_details(info) == expected


def test_video_filename():
    name = video_filename("20240315", "Some Channel", "How BGP works: part 1/2", "abc-DEF_123")
    assert name == "2024-03-15 - Some Channel - How BGP works part 1 2 [abc-DEF_123].mp4"


def test_video_filename_in_playlist_without_date():
    name = video_filename(None, "Channel", "Title", "abcdefghijk", playlist_index=1)
    assert name == "01 - unknown-date - Channel - Title [abcdefghijk].mp4"


@pytest.mark.parametrize("letter", ["a", "ř", "音", "😀"])
def test_long_names_fit_the_file_system(tmp_path, letter):
    text = letter * 400
    names = [
        audio_filename(TrackDetails(text, text, text)),
        video_filename("20240315", text, text, "abcdefghijk", playlist_index=1000),
    ]
    for name in names:
        path = tmp_path / name
        path.touch()
        unique_path(path).touch()


@pytest.mark.parametrize("title", ["../../etc", "/etc", "..", ".hidden", "a/../../b", "~root", "a\x00b"])
def test_playlist_title_becomes_one_safe_folder(tmp_path, title):
    folder = playlist_folder(title)
    assert resolve_folder(tmp_path, folder).parent == tmp_path.resolve()


def test_folder_can_be_nested_and_keeps_its_name(tmp_path):
    assert resolve_folder(tmp_path, "Music/Chill mix") == tmp_path.resolve() / "Music" / "Chill mix"


@pytest.mark.parametrize(
    "folder",
    ["", "  ", "/", "/etc", "..", "../x", "a/../../x", "a/..", "a//b", ".ssh", "~/x", "a\\..\\b", "a\x00b", "a\nb", "x" * 300],
)
def test_bad_folder_is_rejected(tmp_path, folder):
    with pytest.raises(InvalidFolder):
        resolve_folder(tmp_path, folder)


def test_symlink_leading_outside_is_rejected(tmp_path):
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside)
    with pytest.raises(InvalidFolder):
        resolve_folder(root, "link/music")


def test_duplicate_names_are_numbered(tmp_path):
    path = tmp_path / "A-Single-B.m4a"
    assert unique_path(path) == path
    path.touch()
    assert unique_path(path).name == "A-Single-B_2.m4a"
    (tmp_path / "A-Single-B_2.m4a").touch()
    assert unique_path(path).name == "A-Single-B_3.m4a"

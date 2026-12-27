from pullmedia.history import History


def test_history_survives_a_restart(tmp_path):
    path = tmp_path / "data" / "history.json"
    History(path).add("audio", "abc", "/music/Ä.m4a")
    reopened = History(path)
    assert reopened.contains("audio", "abc")
    assert not reopened.contains("video", "abc")


def test_broken_history_is_kept_aside_and_does_not_stop_the_app(tmp_path):
    for content in ["{half", "[]"]:
        path = tmp_path / "history.json"
        path.write_text(content)
        history = History(path)
        assert not history.contains("audio", "abc")
        assert (tmp_path / "history.broken").read_text() == content
        history.add("audio", "abc", "x")
        assert History(path).contains("audio", "abc")

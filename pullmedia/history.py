import os
import threading
from pathlib import Path

from pullmedia import storage


def default_path():
    data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(data_home) / "pullmedia" / "history.json"


class History:
    """Remembers which videos were downloaded, as audio, video or both."""

    def __init__(self, path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._files = storage.read_dict(self._path)

    def contains(self, kind, video_id):
        with self._lock:
            return _key(kind, video_id) in self._files

    def add(self, kind, video_id, file_path):
        with self._lock:
            self._files[_key(kind, video_id)] = str(file_path)
            storage.write_dict(self._path, self._files)


def _key(kind, video_id):
    return f"{kind}:{video_id}"

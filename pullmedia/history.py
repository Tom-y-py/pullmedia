import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)


def default_path():
    data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(data_home) / "pullmedia" / "history.json"


class History:
    """Remembers which videos were downloaded, as audio, video or both."""

    def __init__(self, path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._files = self._load()

    def contains(self, kind, video_id):
        with self._lock:
            return _key(kind, video_id) in self._files

    def add(self, kind, video_id, file_path):
        with self._lock:
            self._files[_key(kind, video_id)] = str(file_path)
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # Written beside the real file and swapped in, so a crash cannot
            # leave a half-written history.
            draft = self._path.with_suffix(".tmp")
            draft.write_text(json.dumps(self._files, indent=2, ensure_ascii=False), encoding="utf-8")
            draft.replace(self._path)

    def _load(self):
        try:
            files = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(files, dict):
                return files
        except FileNotFoundError:
            return {}
        except ValueError:
            pass
        broken = self._path.with_suffix(".broken")
        self._path.replace(broken)
        log.warning("The history file was unreadable. It was moved to %s", broken)
        return {}


def _key(kind, video_id):
    return f"{kind}:{video_id}"

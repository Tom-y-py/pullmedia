import os
import tempfile
import threading
import unicodedata
from pathlib import Path

from pullmedia import storage
from pullmedia.jobs import AUDIO, VIDEO


class InvalidSetting(ValueError):
    pass


def default_path():
    config_home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config_home) / "pullmedia" / "settings.json"


def default_roots():
    return {
        AUDIO: Path.home() / "Music" / "YouTube",
        VIDEO: Path.home() / "Videos" / "YouTube",
    }


class Settings:
    """The folder that audio and video are saved in."""

    def __init__(self, path, defaults):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._defaults = defaults
        self._roots = dict(defaults)
        for kind, text in storage.read_dict(self._path).items():
            if kind in defaults and isinstance(text, str):
                try:
                    self._roots[kind] = _parse_folder(text)
                except InvalidSetting:
                    pass

    def roots(self):
        with self._lock:
            return dict(self._roots)

    def shown(self):
        return {kind: _short(root) for kind, root in self.roots().items()}

    def update(self, folders):
        """Change the folders. An empty text brings back the default."""
        with self._lock:
            new = {}
            for kind, current in self._roots.items():
                text = folders[kind].strip()
                if not text:
                    new[kind] = self._defaults[kind]
                elif text == _short(current):
                    new[kind] = current
                else:
                    new[kind] = _parse_folder(text)
                    _check_usable(new[kind])
            storage.write_dict(self._path, {kind: str(root) for kind, root in new.items()})
            self._roots = new


def _parse_folder(text):
    if any(unicodedata.category(c).startswith("C") for c in text):
        raise InvalidSetting("The folder contains a character that is not allowed.")
    if text == "~" or text.startswith("~/"):
        path = Path.home() / text[2:]
    elif text.startswith("/"):
        path = Path(text)
    else:
        raise InvalidSetting("Type the full folder path, starting with / or ~/.")
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError):
        raise InvalidSetting(f"{text} cannot be used.") from None
    # Hidden folders hold settings and keys, such as ~/.ssh. Checked before
    # and after following shortcuts, so a shortcut cannot lead into one.
    if any(part.startswith(".") for part in path.parts + resolved.parts):
        raise InvalidSetting("Hidden folders and .. are not allowed.")
    return resolved


def _check_usable(folder):
    try:
        if not folder.exists() and not folder.parent.is_dir():
            raise InvalidSetting(f"{_short(folder.parent)} does not exist.")
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as error:
        raise InvalidSetting(f"Cannot save files in {_short(folder)}: {error.strerror}") from None


def _short(path):
    home = Path.home()
    if path != home and path.is_relative_to(home):
        return f"~/{path.relative_to(home)}"
    return str(path)

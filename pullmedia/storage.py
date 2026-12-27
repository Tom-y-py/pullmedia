import json
import logging

log = logging.getLogger(__name__)


def read_dict(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except FileNotFoundError:
        return {}
    except ValueError:
        pass
    broken = path.with_suffix(".broken")
    path.replace(broken)
    log.warning("%s was unreadable. It was moved to %s", path.name, broken)
    return {}


def write_dict(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the real file and swapped in, so a crash cannot leave a
    # half-written file.
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    draft.replace(path)

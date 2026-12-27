import os
import subprocess

import pytest

# Keeps Playwright's browser inside .venv instead of the home folder.
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")


@pytest.fixture(scope="session")
def sample_thumbnail(tmp_path_factory):
    path = tmp_path_factory.mktemp("sample") / "sample.webp"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:size=320x180", "-frames:v", "1", path],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def sample_audio(tmp_path_factory):
    path = tmp_path_factory.mktemp("sample") / "sample.m4a"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", path],
        check=True,
    )
    return path

import logging
import os
import shutil
import socket
import sys
import webbrowser

from werkzeug.serving import make_server

from pullmedia import history, settings
from pullmedia.downloader import PARTIAL_FOLDER
from pullmedia.jobs import DownloadQueue
from pullmedia.server import HOST, PORT, create_app


def main():
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    if not shutil.which("ffmpeg"):
        sys.exit("PullMedia needs ffmpeg. On Debian or Ubuntu: sudo apt install ffmpeg")

    # Only one copy can hold the port, so two copies never share these files.
    try:
        listener = socket.create_server((HOST, PORT))
    except OSError:
        sys.exit(f"Port {PORT} is in use. PullMedia may already be running: http://{HOST}:{PORT}")
    past = history.History(history.default_path())
    folders = settings.Settings(settings.default_path(), settings.default_roots())
    queue = DownloadQueue(past)
    server = make_server(
        HOST, PORT, create_app(folders, past, queue), threaded=True, fd=listener.fileno()
    )
    for root in folders.roots().values():
        shutil.rmtree(root / PARTIAL_FOLDER, ignore_errors=True)

    address = f"http://{HOST}:{PORT}"
    print(f"PullMedia is running at {address}\nPress Ctrl+C to stop.", flush=True)
    webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    try:
        print("\nFinishing running downloads. Press Ctrl+C again to stop now.", flush=True)
        queue.close(wait=True)
    except KeyboardInterrupt:
        os._exit(1)


if __name__ == "__main__":
    main()

# PullMedia

[![Tests](https://github.com/Tom-y-py/pullmedia/actions/workflows/tests.yml/badge.svg)](https://github.com/Tom-y-py/pullmedia/actions/workflows/tests.yml)

Download batches of YouTube audio and video into tidy folders, with file names that all follow the same pattern.

Downloading many videos at once usually leaves a pile of badly named files. PullMedia lets you check and correct the names first, then saves everything where you want it. It runs on your own computer and opens in your browser. The downloading itself is done by [yt-dlp](https://github.com/yt-dlp/yt-dlp).

![Demo: pasting four links, correcting the names and downloading the songs](docs/demo.gif)

![The finished downloads in dark mode](docs/downloads.png)

## What it does

- Takes any mix of video and playlist links.
- Saves audio as M4A in its original quality, or video up to 1080p as MP4.
- Fills in artist, album and song, and lets you correct them one by one or for many rows at once.
- Writes artist, album, title, playlist position and a square cover into the audio file, so music players show them.
- Downloads three files at a time. You can cancel any of them. If one fails, the rest continue and you can retry it.
- Remembers what you already have.

## File names

| Type | Example |
|---|---|
| Audio | `~/Music/YouTube/Game music/Kevin_MacLeod-Final_Battle-Corruption.m4a` |
| Video | `~/Videos/YouTube/Talks/2024-03-15 - Channel - Title [videoID].mp4` |

You can change both main folders under **Settings**. Songs without an album get `Single` in its place. Existing files are never overwritten.

## Install

You need Linux, Python 3.11 or newer, and ffmpeg. On Debian or Ubuntu:

```
sudo apt install git python3-venv ffmpeg
```

Then:

```
git clone https://github.com/Tom-y-py/pullmedia.git
cd pullmedia
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Use

```
.venv/bin/python -m pullmedia
```

The page opens at <http://127.0.0.1:8765>. Press Ctrl+C in the terminal to stop.

1. Paste links and click **Look up**.
2. Correct the names in the table.
3. Choose audio or video, type a folder and click **Download**.

A video link that also contains a playlist downloads only that video. For the whole playlist, use the playlist's own link.

## Long playlists

YouTube limits how many videos you can look up without an account, to roughly 300 an hour. PullMedia looks up the first 30 at full speed, then one every 15 seconds, so 200 songs take about 45 minutes. If YouTube still refuses, the lookups pause and you can continue later without losing anything, as long as the page stays open.

## If downloads stop working

YouTube changes often, and yt-dlp is updated to match. Update it with:

```
.venv/bin/pip install --upgrade "yt-dlp[default,deno]"
```

## Security

- The app listens only on `127.0.0.1`, so other devices cannot reach it.
- Requests from other websites are rejected, and every action needs a secret token that changes at each start.
- Only YouTube links are accepted, and files cannot be saved outside the folders in Settings. Hidden folders such as `~/.ssh` are refused there.
- Titles from YouTube are always shown as plain text.

It is made for a personal computer. There is no login, so other users or programs on the same computer could reach it. Do not put it on a server.

## Tests

```
.venv/bin/pip install -r requirements-dev.txt
PLAYWRIGHT_BROWSERS_PATH=0 .venv/bin/playwright install --only-shell chromium
.venv/bin/python -m pytest
```

These use a fake YouTube. To test against the real one, run `.venv/bin/python -m pytest -m live`.

## Legal

Downloading may break YouTube's terms of service, and copyright law still applies. Download only what you have the right to, such as your own videos or freely licensed work. PullMedia is not connected to YouTube or Google.

The songs in the pictures are by Kevin MacLeod ([incompetech.com](https://incompetech.com)).

## Licence

[MIT](LICENSE)

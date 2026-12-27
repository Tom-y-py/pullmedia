# PullMedia build plan

A local web app that downloads batches of YouTube audio and video into folders you choose, with consistent file names. It is built on `yt-dlp`. Audio is the main use, video is an option.

## How it is used

1. Start it with one command. It opens in the browser.
2. Paste links to single videos or playlists. Choose a folder and audio or video.
3. Check the review table and correct artist, album or song. Set artist or album for all rows at once if needed.
4. Click Download. Watch progress and retry anything that failed.

## Files on disk

| Type | Location and name |
|---|---|
| Audio | `~/Music/YouTube/<folder>/Rammstein-Herzeleid-Du_Riechst_So_Gut.m4a` |
| Video | `~/Videos/YouTube/<folder>/2024-03-15 - Channel - Title [videoID].mp4` |
| Playlist | Own subfolder inside `<folder>`, or straight into `<folder>` if the box is unticked. Playlist videos start with their number (`01 - `). |

Audio name rules:

- `-` separates artist, album and song. Spaces and hyphens inside a part become `_`.
- Each word starts with a capital letter. Accents and umlauts stay. Characters that are unsafe in file names are removed.
- No album: `Single`.
- Name already taken by a different video: add `_2`, `_3`. Never overwrite.
- Artist, album and title are also saved as tags inside the file.

Where the three parts come from, in order:

1. The artist, album and track supplied by YouTube.
2. The video title, if it looks like `Artist - Song`, with endings such as `(Official 4K Video)` removed.
3. The channel name as artist and the title as song.

## Behaviour

- **Quality:** original stereo M4A, not converted. Video up to 1080p as MP4, preferring H.264 because it plays on more devices than AV1.
- **Speed:** 10 MB request pieces, 3 downloads at once, and each lookup is reused for the download.
- **Long lists:** 30 lookups at full speed, then one every 15 seconds. If YouTube blocks, all lookups pause until the user continues.
- **Mixed links:** a video link that also contains a playlist downloads only that video. A playlist link downloads the playlist.
- **Repeats:** a small history file marks videos already downloaded. They start unticked in the review table.
- **Failures:** one failure does not stop the others. Each shows its reason and a retry button.
- **Unfinished files:** downloads go to a temporary folder and move to the final folder only when complete.
- **Cancelling:** a waiting download stops at once, a running one as soon as it can. Nothing unfinished is kept.
- **Audio files:** playlist position is saved as the track number, and the thumbnail as a square cover.
- **Output folders:** can be changed in Settings. The locations above are the defaults.
- **Closing the app:** the queue is not saved. Finished files and history are.

## Structure

| File | Job |
|---|---|
| `pullmedia/naming.py` | Turns video details into safe names and paths |
| `pullmedia/downloader.py` | The only code that talks to `yt-dlp` |
| `pullmedia/pace.py` | Spaces out lookups so YouTube does not block them |
| `pullmedia/jobs.py` | Queue, progress, retries |
| `pullmedia/history.py` | Remembers what was downloaded |
| `pullmedia/settings.py` | The output folders and their safety checks |
| `pullmedia/storage.py` | Reads and writes the history and settings files |
| `pullmedia/server.py` | Web server and security checks |
| `pullmedia/templates/`, `pullmedia/static/` | The page: plain HTML, CSS, JavaScript |
| `tests/` | Tests |

Dependencies: `yt-dlp` with Deno, mutagen (writes the tags) and Flask. For tests only: pytest and Playwright. `ffmpeg` must be installed on the system.

## Security

| Risk | Protection |
|---|---|
| Others on the network reach the app | Listens on `127.0.0.1` only |
| A website you visit sends commands to the app | Checks the Host and Origin headers, and requires a secret token created at each start |
| A folder name escapes the download folder | The final path is resolved and must be inside the download folder |
| The output folder is set to a sensitive place | Hidden folders are refused, also through shortcuts, and the folder must be writable |
| Links to other sites or internal addresses | Only HTTPS links to known YouTube addresses are accepted |
| A video title contains code | Titles are always shown as plain text, and the page blocks inline scripts |

## Steps

Each step ends with a commit and a stop for review.

- [x] **1. Prove the downloader.** One audio and one video file downloaded, speed measured.
- [x] **2. Naming.** Done when tests cover missing albums, hyphens, umlauts, duplicate names and `../` folder names.
- [x] **3. Lookup and download.** Done when one real song and one short playlist land in the right folders with the right names and tags.
- [x] **4. Queue.** Done when tests show 3 at once, a failure that does not stop the rest, a working retry, and history.
- [x] **5. Web server and security.** Done when tests show every attack in the security table is rejected.
- [x] **6. Web page.** Done when Playwright runs the full flow from pasting links to finished files.
- [x] **7. Publish preparation.** README, MIT licence, screenshots without copyrighted music, and a short legal note. Done when a fresh copy installs and runs from the README alone.

Automated tests use a fake downloader, so they are quick and do not break when YouTube changes. One separate test against real YouTube is run by hand.

## Not in the first version

Other sites, hosting it online, accounts, automatic album lookup from a music database, age-restricted and private videos, Windows and macOS testing.

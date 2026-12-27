"use strict";

// Titles come from strangers on YouTube. They are only ever inserted with
// textContent or value, never as HTML.

const PARALLEL_LOOKUPS = 3;
const POLL_MS = 500;
const ACTIVE = ["queued", "downloading", "cancelling"];
const TOKEN = document.querySelector('meta[name="pullmedia-token"]').content;

const $ = (id) => document.getElementById(id);
const rows = new Map();
const jobItems = new Map();
const finished = new Set();
let lastBatch = [];
let folders = { audio: [], video: [] };
let polling = false;
let lookupsTotal = 0;
let lookupsDone = 0;

async function api(path, body) {
  const options = { headers: { "X-PullMedia-Token": TOKEN } };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let reply;
  try {
    reply = await fetch(path, options);
  } catch {
    showConnectionProblem("PullMedia is not running. Start it again, then reload this page.");
    throw new Error("PullMedia is not running.");
  }
  const data = await reply.json();
  if (!reply.ok) {
    if (reply.status === 403) showConnectionProblem(data.error);
    throw new Error(data.error);
  }
  $("connection").hidden = true;
  return data;
}

function showConnectionProblem(message) {
  $("connection").textContent = message;
  $("connection").hidden = false;
}

function element(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

const selectedKind = () => document.querySelector('input[name="kind"]:checked').value;
const readyRows = () => [...rows.values()].filter((row) => row.video && row.tick.checked);

/* Looking up links */

async function lookUpLinks() {
  const links = [...new Set($("links").value.split(/\s+/).filter(Boolean))];
  if (!links.length) return;
  $("look-up").disabled = true;
  $("link-errors").replaceChildren();
  $("lookup-status").textContent = "Reading links…";

  const failed = [];
  const found = [];
  for (const link of links) {
    try {
      const { playlist_folder, video_ids } = await api("/api/links", { link });
      video_ids.forEach((id, position) => {
        const playlist = playlist_folder && { folder: playlist_folder, index: position + 1 };
        const known = rows.get(id);
        if (!known) {
          found.push(addRow(id, playlist));
          return;
        }
        if (playlist && !known.playlist) joinPlaylist(known, playlist);
        if (known.failed) found.push(known);
      });
    } catch (error) {
      failed.push(link);
      $("link-errors").append(element("li", { textContent: `${link}: ${error.message}` }));
    }
  }
  $("links").value = failed.join("\n");
  $("look-up").disabled = false;
  lookupsTotal += found.length;
  updateReview();
  showLookupStatus();

  const next = async () => {
    for (let row = found.shift(); row; row = found.shift()) {
      if (rows.get(row.id) === row) await lookUpRow(row);
      lookupsDone += 1;
      showLookupStatus();
    }
  };
  await Promise.all(Array.from({ length: PARALLEL_LOOKUPS }, next));
}

function showLookupStatus() {
  if (lookupsDone === lookupsTotal) lookupsDone = lookupsTotal = 0;
  $("lookup-status").textContent = lookupsTotal ? `Looked up ${lookupsDone} of ${lookupsTotal}` : "";
}

/* Review table */

function addRow(id, playlist) {
  const field = (label) => element("input", { ariaLabel: label, maxLength: 500, disabled: true });
  const cell = (className, ...children) => element("td", { className }, ...children);
  const row = {
    id,
    playlist,
    video: null,
    tick: element("input", { type: "checkbox", disabled: true, ariaLabel: "Download this" }),
    link: element("a", {
      href: `https://www.youtube.com/watch?v=${id}`, target: "_blank", rel: "noreferrer", textContent: id,
    }),
    detail: element("span", { className: "detail", textContent: "Looking up…" }),
    retry: element("button", { type: "button", textContent: "Retry", hidden: true }),
    failed: false,
    artist: field("Artist"),
    album: field("Album"),
    song: field("Song"),
  };
  row.album.placeholder = "Single";
  const remove = element("button", { type: "button", className: "remove", textContent: "×", ariaLabel: "Remove from list" });
  remove.addEventListener("click", () => removeRows([row]));
  row.retry.addEventListener("click", () => lookUpRow(row));
  row.tick.addEventListener("change", updateReview);
  row.node = element("tr", {},
    cell("", row.tick), cell("source", row.link, row.detail, row.retry),
    cell("audio-only", row.artist), cell("audio-only", row.album), cell("audio-only song", row.song),
    cell("", remove));
  rows.set(id, row);
  $("rows").append(row.node);
  return row;
}

function joinPlaylist(row, playlist) {
  row.playlist = playlist;
  $("rows").append(row.node);
  if (row.video) showDetail(row);
}

async function lookUpRow(row) {
  row.failed = false;
  row.retry.hidden = true;
  row.detail.textContent = "Looking up…";
  row.detail.classList.remove("error");
  try {
    row.video = await api("/api/videos", { video_id: row.id });
  } catch (error) {
    row.detail.textContent = error.message;
    row.detail.classList.add("error");
    row.failed = true;
    row.retry.hidden = false;
    return;
  }
  row.link.textContent = row.video.title || row.id;
  for (const name of ["artist", "album", "song"]) {
    row[name].value = row.video[name].slice(0, 500);
    row[name].disabled = false;
  }
  row.tick.disabled = false;
  tickIfNew(row);
  updateReview();
}

function tickIfNew(row) {
  row.tick.checked = !isRepeat(row);
  showDetail(row);
}

function isRepeat(row) {
  const kind = selectedKind();
  return row.video.downloaded.includes(kind) || finished.has(`${kind}:${row.id}`);
}

function showDetail(row) {
  const notes = [row.video.channel];
  if (row.playlist) notes.push(`${row.playlist.folder}, no. ${row.playlist.index}`);
  if (isRepeat(row)) notes.push(`already downloaded as ${selectedKind()}`);
  row.detail.textContent = notes.filter(Boolean).join(" · ");
}

function removeRows(gone) {
  for (const row of gone) {
    row.node.remove();
    rows.delete(row.id);
  }
  updateReview();
}

function updateReview() {
  const all = [...rows.values()];
  const looked = all.filter((row) => row.video);
  const count = readyRows().length;
  for (const row of looked) row.node.classList.toggle("unticked", !row.tick.checked);
  $("review").hidden = !all.length;
  $("review").classList.toggle("is-video", selectedKind() === "video");
  $("subfolder-choice").hidden = !all.some((row) => row.playlist);
  $("tick-all").checked = looked.length > 0 && count === looked.length;
  $("tick-all").indeterminate = count > 0 && count < looked.length;
  $("download").disabled = !count;
  $("download").textContent = count ? `Download ${count}` : "Download";
}

function fillTickedRows() {
  for (const name of ["artist", "album"]) {
    const value = $(`bulk-${name}`).value.trim();
    if (value) for (const row of readyRows()) row[name].value = value;
  }
}

function changeKind() {
  for (const row of rows.values()) if (row.video) tickIfNew(row);
  showFolders();
  updateReview();
}

/* Downloads */

async function download() {
  const folder = $("folder").value.trim();
  $("download-error").textContent = "";
  if (!folder) {
    $("download-error").textContent = "Choose a folder first.";
    $("folder").focus();
    return;
  }
  const chosen = readyRows();
  const items = chosen.map((row) => ({
    video_id: row.id,
    kind: selectedKind(),
    folder: row.playlist && $("subfolder").checked ? `${folder}/${row.playlist.folder}` : folder,
    playlist_index: row.playlist ? row.playlist.index : null,
    artist: row.artist.value,
    album: row.album.value,
    song: row.song.value,
  }));
  $("download").disabled = true;
  try {
    await api("/api/jobs", { items });
    removeRows(chosen);
    lastBatch = chosen;
    $("back").hidden = true;
    pollJobs();
  } catch (error) {
    $("download-error").textContent = error.message;
  }
  updateReview();
}

function backToReview() {
  for (const row of lastBatch) {
    if (rows.has(row.id)) continue;
    rows.set(row.id, row);
    $("rows").append(row.node);
    tickIfNew(row);
  }
  lastBatch = [];
  $("back").hidden = true;
  updateReview();
  $("review").scrollIntoView();
}

async function pollJobs() {
  if (polling) return;
  polling = true;
  try {
    let active = true;
    while (active) {
      const { jobs } = await api("/api/jobs");
      jobs.forEach(showJob);
      const waiting = jobs.filter((job) => ACTIVE.includes(job.status));
      showSummary(jobs, waiting.length);
      active = waiting.length > 0;
      if (active) await new Promise((resolve) => setTimeout(resolve, POLL_MS));
    }
  } catch {
    // The reason is already shown at the top of the page.
  } finally {
    polling = false;
  }
  loadFolders();
}

function showSummary(jobs, waiting) {
  const count = (status) => jobs.filter((job) => job.status === status).length;
  const parts = [`${count("done")} of ${jobs.length} done`];
  for (const status of ["failed", "cancelled"]) {
    if (count(status)) parts.push(`${count(status)} ${status}`);
  }
  $("download-status").textContent = parts.join(", ");
  $("downloads").hidden = !jobs.length;
  $("cancel-all").hidden = !jobs.some((job) => job.status === "queued" || job.status === "downloading");
  $("back").hidden = waiting > 0 || !lastBatch.length;
  document.title = waiting ? `(${waiting}) PullMedia` : "PullMedia";
}

function showJob(job) {
  let item = jobItems.get(job.id);
  if (!item) {
    item = {
      name: element("span"),
      detail: element("span", { className: "detail" }),
      bar: element("progress", { max: 1, ariaLabel: "Progress" }),
      state: element("span"),
      retry: element("button", { type: "button", textContent: "Retry" }),
    };
    item.cancel = element("button", { type: "button", textContent: "Cancel" });
    item.retry.addEventListener("click", () => act(`/api/jobs/${job.id}/retry`, item.retry));
    item.cancel.addEventListener("click", () => act(`/api/jobs/${job.id}/cancel`, item.cancel));
    item.node = element("li", {},
      element("div", { className: "name" }, item.name, item.detail),
      item.bar,
      element("div", { className: "state" }, item.state),
      element("div", { className: "action" }, item.retry, item.cancel));
    jobItems.set(job.id, item);
    $("jobs").append(item.node);
  }
  const failed = job.status === "failed";
  if (job.status === "done") finished.add(`${job.kind}:${job.video_id}`);
  item.node.className = job.status;
  item.name.textContent = job.file || job.title || job.video_id;
  item.detail.textContent = failed ? job.error : job.folder;
  item.detail.classList.toggle("error", failed);
  item.bar.value = job.progress;
  item.state.textContent = {
    queued: "Waiting",
    downloading: job.progress ? `${Math.floor(job.progress * 100)}%` : "Starting",
    done: "Done",
    failed: "Failed",
    cancelling: "Cancelling",
    cancelled: "Cancelled",
  }[job.status];
  item.retry.hidden = !failed && job.status !== "cancelled";
  item.cancel.hidden = job.status !== "queued" && job.status !== "downloading";
}

async function act(path, button) {
  button.disabled = true;
  try {
    await api(path, {});
    pollJobs();
  } catch {
    // The reason is already shown at the top of the page.
  } finally {
    button.disabled = false;
  }
}

async function loadFolders() {
  try {
    folders = await api("/api/folders");
    showFolders();
  } catch {
    // Suggestions are optional.
  }
}

function openSettings() {
  for (const kind of ["audio", "video"]) $(`${kind}-root`).value = $("save-root").dataset[kind];
  $("settings-error").textContent = "";
  $("settings").showModal();
}

async function saveSettings() {
  $("settings-error").textContent = "";
  $("save-settings").disabled = true;
  try {
    const shown = await api("/api/settings", { audio: $("audio-root").value, video: $("video-root").value });
    Object.assign($("save-root").dataset, shown);
    $("settings").close();
    showFolders();
    loadFolders();
  } catch (error) {
    $("settings-error").textContent = error.message;
  } finally {
    $("save-settings").disabled = false;
  }
}

function showFolders() {
  $("save-root").textContent = `Saved inside ${$("save-root").dataset[selectedKind()]}`;
  $("folders").replaceChildren(...folders[selectedKind()].map((value) => element("option", { value })));
}

$("look-up").addEventListener("click", lookUpLinks);
$("clear").addEventListener("click", () => removeRows([...rows.values()]));
$("bulk-apply").addEventListener("click", fillTickedRows);
$("download").addEventListener("click", download);
$("open-settings").addEventListener("click", openSettings);
$("close-settings").addEventListener("click", () => $("settings").close());
$("save-settings").addEventListener("click", saveSettings);
$("cancel-all").addEventListener("click", () => act("/api/jobs/cancel", $("cancel-all")));
$("back").addEventListener("click", backToReview);
$("folder").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !$("download").disabled) download();
});
$("tick-all").addEventListener("change", (event) => {
  for (const row of rows.values()) if (row.video) row.tick.checked = event.target.checked;
  updateReview();
});
for (const radio of document.querySelectorAll('input[name="kind"]')) radio.addEventListener("change", changeKind);

showFolders();
pollJobs();

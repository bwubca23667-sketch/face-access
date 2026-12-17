"use strict";
const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let stream = null;
let tab = "access";
let busy = false;        // a verify request is in flight
let enrolling = false;   // capturing enrolment photos: pause live verification
let portalOpen = false;  // demo portal on screen: pause live verification
let portalTimer = null;  // pending "open portal" after the green verdict
let needAbsence = false; // after sign-out, wait until the person steps away
let absenceSince = 0;
const grab = document.createElement("canvas");

// ---------------------------------------------------------------- camera
async function startCamera() {
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: "user" },
      audio: false,
    });
    $("cam-access").srcObject = stream;
    $("cam-users").srcObject = stream;
  } catch (e) {
    chip("Camera unavailable");
    notice("Camera is blocked or in use",
      "Allow camera access in the browser (click the camera icon in the address bar), close other apps using the camera, then reload this page. " + String(e.message || e),
      "Reload", () => location.reload(), true);
  }
}

function frameBlob(video, maxW = 640) {
  const w = video.videoWidth, h = video.videoHeight;
  if (!w || !h) return Promise.resolve(null);
  const s = Math.min(1, maxW / w);
  grab.width = Math.round(w * s);
  grab.height = Math.round(h * s);
  grab.getContext("2d").drawImage(video, 0, 0, grab.width, grab.height);
  return new Promise((res) => grab.toBlob(res, "image/jpeg", 0.85));
}

// ------------------------------------------------------------------ tabs
document.querySelectorAll("nav button").forEach((b) =>
  b.addEventListener("click", () => {
    tab = b.dataset.tab;
    document.body.dataset.tab = tab;
    document.querySelectorAll("nav button").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + tab));
    if (tab === "users") loadUsers();
    if (tab === "log") loadLog();
  })
);

// ---------------------------------------------------------- verdict display
function chip(text) { $("chip").textContent = text; }

function setStage(kind, name, text) {
  // kind: idle | ok | bad
  $("stage").className = "stage glass " + kind;
  if (kind !== "idle") {
    $("veil-name").textContent = name;
    $("veil-text").textContent = text;
  }
}

const IDLE_MESSAGES = {
  loading: "Loading face model… (first run downloads it)",
  scanning: "Scanning…",
  no_face: "Looking for a face",
  too_small: "Move closer",
  no_users: "No users yet. Add someone in Users.",
};

function notice(title, body, btnLabel, btnFn, isErr) {
  if (!title) { $("notice").hidden = true; return; }
  $("notice").hidden = false;
  $("notice").className = "notice" + (isErr ? " err" : "");
  $("notice-title").textContent = title;
  $("notice-body").textContent = body || "";
  const btn = $("notice-btn");
  btn.hidden = !btnLabel;
  if (btnLabel) { btn.textContent = btnLabel; btn.onclick = btnFn; }
}

function gotoUsers() { document.querySelector("nav button[data-tab=users]").click(); }

function openPortal(name) {
  portalTimer = null;
  portalOpen = true;
  $("portal-name").textContent = name;
  $("portal-date").textContent = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  $("portal").hidden = false;
  $("portal").scrollTop = 0;
}

$("signout").addEventListener("click", () => {
  $("portal").hidden = true;
  portalOpen = false;
  needAbsence = true;
  absenceSince = Date.now();
  setStage("idle");
  chip("Signed out. Step away, then look again.");
});

async function verifyLoop() {
  while (true) {
    await sleep(450);
    if (tab !== "access" && !portalTimer) continue;
    if (enrolling || busy || portalOpen || document.hidden || !stream) continue;
    busy = true;
    try {
      const blob = await frameBlob($("cam-access"));
      if (!blob) continue;
      const r = await fetch("/api/verify", { method: "POST", body: blob, headers: { "Content-Type": "image/jpeg" } });
      const d = await r.json();
      if (portalOpen) continue; // user state changed while the request was in flight

      if (needAbsence) {
        if (d.status === "no_face" || Date.now() - absenceSince > 20000) needAbsence = false;
        else { setStage("idle"); chip("Step away, then look again"); continue; }
      }

      if (d.status === "loading") {
        notice("Getting ready", "Loading the face model. The first run downloads it, so it needs internet and can take a minute. Watch the black console window for progress.");
      } else if (d.status === "error") {
        notice("The face model could not start", (d.message || "") + "  See the black console window for details; close it and run start_access.bat again.", null, null, true);
      } else if (d.status === "no_users") {
        notice("Nobody is enrolled yet", "Add yourself first (5 quick photos), then come back to this tab.", "Add yourself", gotoUsers);
      } else {
        notice(null);
      }

      if (d.status === "granted") {
        setStage("ok", d.person, "Access granted");
        $("sub").textContent = "";
        if (!portalTimer) {
          const who = d.person;
          portalTimer = setTimeout(() => openPortal(who), 2000);
        }
      } else if (d.status === "denied") {
        setStage("bad", "Not recognised", "Access denied");
        $("sub").textContent = "";
      } else {
        if (portalTimer && d.status !== "scanning") { clearTimeout(portalTimer); portalTimer = null; }
        setStage("idle");
        chip(IDLE_MESSAGES[d.status] || d.message || "Server error");
        $("sub").textContent = d.status === "error" ? d.message || "" : "";
        if (d.status === "loading") await sleep(1000);
      }
    } catch (e) {
      setStage("idle");
      chip("Cannot reach the server");
      $("sub").textContent = "Is the console window still open?";
      await sleep(1500);
    } finally {
      busy = false;
    }
  }
}

// ------------------------------------------------------------------ status
async function pollStatus() {
  const pill = $("pill");
  try {
    const s = await (await fetch("/api/status")).json();
    if (s.error) { pill.textContent = "model error"; pill.className = "pill err"; $("sub").textContent = s.error; }
    else if (!s.ready) { pill.textContent = "loading model…"; pill.className = "pill"; }
    else { pill.textContent = s.users + (s.users === 1 ? " person" : " people") + " · ready"; pill.className = "pill ok"; }
  } catch (e) {
    pill.textContent = "offline"; pill.className = "pill err";
  }
}

// ------------------------------------------------------------------- users
function renderUsers(users) {
  const ul = $("user-list");
  ul.textContent = "";
  if (!users.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = "Nobody yet.";
    ul.appendChild(li);
    return;
  }
  for (const u of users) {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = u.name;
    const n = document.createElement("small");
    n.textContent = u.photos + (u.photos === 1 ? " photo" : " photos");
    const del = document.createElement("button");
    del.textContent = "Remove";
    del.addEventListener("click", async () => {
      if (!confirm("Remove " + u.name + " and their photos?")) return;
      const r = await fetch("/api/users/" + encodeURIComponent(u.name), { method: "DELETE" });
      const d = await r.json();
      if (d.users) renderUsers(d.users);
      pollStatus();
    });
    li.append(name, n, del);
    ul.appendChild(li);
  }
}

async function loadUsers() {
  try { renderUsers((await (await fetch("/api/users")).json()).users); } catch (e) { /* offline */ }
}

$("enroll").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if (!stream) { $("enroll-msg").textContent = "Camera is not available."; return; }
  const name = $("name").value.trim();
  const btn = $("capture"), msg = $("enroll-msg");
  const shots = $("shots");
  const N = 5;
  enrolling = true;
  btn.disabled = true;
  shots.textContent = "";
  for (let i = 0; i < N; i++) shots.appendChild(document.createElement("i"));
  const form = new FormData();
  form.append("name", name);
  try {
    for (let i = 0; i < N; i++) {
      msg.textContent = "Hold still… " + (i + 1) + " of " + N;
      await sleep(700);
      const blob = await frameBlob($("cam-users"), 1024);
      if (blob) form.append("photos", blob, (i + 1) + ".jpg");
      shots.children[i].classList.add("done");
    }
    msg.textContent = "Checking photos…";
    const r = await fetch("/api/enroll", { method: "POST", body: form });
    const d = await r.json();
    if (!r.ok) {
      msg.textContent = d.message || d.error || "Failed.";
    } else {
      msg.textContent = "Saved " + d.saved + " of " + N + " photos." + (d.rejected.length ? " Skipped: " + d.rejected.join("; ") + "." : "");
      renderUsers(d.users);
      if (d.saved) $("name").value = "";
    }
  } catch (e) {
    msg.textContent = "Upload failed: " + e.message;
  } finally {
    enrolling = false;
    btn.disabled = false;
    setTimeout(() => { shots.textContent = ""; }, 1500);
    pollStatus();
  }
});

$("rescan").addEventListener("click", async () => {
  const r = await fetch("/api/reload", { method: "POST" });
  const d = await r.json();
  if (d.users) renderUsers(d.users);
  $("enroll-msg").textContent = d.skipped && d.skipped.length
    ? "No usable face in: " + d.skipped.join(", ")
    : d.message || "Rescanned.";
  pollStatus();
});

// --------------------------------------------------------------------- log
let logRows = [];
const selected = new Set();

function renderLog() {
  const body = $("log-body");
  body.textContent = "";
  const present = new Set(logRows.map((r) => r.id));
  for (const id of [...selected]) if (!present.has(id)) selected.delete(id);
  $("log-empty").hidden = logRows.length > 0;
  for (const row of logRows) {
    const tr = document.createElement("tr");
    if (selected.has(row.id)) tr.className = "sel";

    const c = document.createElement("td"); c.className = "w";
    const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = selected.has(row.id);
    cb.addEventListener("change", () => {
      cb.checked ? selected.add(row.id) : selected.delete(row.id);
      tr.className = cb.checked ? "sel" : "";
      syncLogControls();
    });
    c.appendChild(cb);

    const t = document.createElement("td"); t.textContent = row.timestamp;
    const s = document.createElement("td"); s.textContent = row.status; s.className = row.status;
    const p = document.createElement("td"); p.textContent = row.identity;

    const x = document.createElement("td"); x.className = "w";
    const xb = document.createElement("button"); xb.className = "x"; xb.textContent = "×"; xb.title = "Delete this entry";
    xb.addEventListener("click", () => deleteRows([row.id]));
    x.appendChild(xb);

    tr.append(c, t, s, p, x);
    body.appendChild(tr);
  }
  syncLogControls();
}

function syncLogControls() {
  $("log-del").disabled = selected.size === 0;
  $("log-del").textContent = selected.size ? "Delete selected (" + selected.size + ")" : "Delete selected";
  $("log-clear").disabled = logRows.length === 0;
  $("log-all").checked = logRows.length > 0 && selected.size === logRows.length;
}

async function loadLog() {
  try {
    logRows = (await (await fetch("/api/log")).json()).rows;
    renderLog();
  } catch (e) { /* offline */ }
}

async function deleteRows(ids) {
  const r = await fetch("/api/log/delete", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ids }),
  });
  const d = await r.json();
  selected.clear();
  if (d.rows) { logRows = d.rows; renderLog(); }
}

$("log-all").addEventListener("change", (e) => {
  selected.clear();
  if (e.target.checked) logRows.forEach((r) => selected.add(r.id));
  renderLog();
});
$("log-del").addEventListener("click", () => {
  if (selected.size && confirm("Delete " + selected.size + " log entr" + (selected.size === 1 ? "y" : "ies") + "?")) deleteRows([...selected]);
});
$("log-clear").addEventListener("click", async () => {
  if (!confirm("Delete the entire log? This cannot be undone.")) return;
  await fetch("/api/log/clear", { method: "POST" });
  selected.clear();
  logRows = [];
  renderLog();
});
setInterval(() => { if (tab === "log" && !document.hidden) loadLog(); }, 4000);

// -------------------------------------------------------------------- boot
chip("Starting camera…");
startCamera();
pollStatus();
setInterval(pollStatus, 4000);
verifyLoop();

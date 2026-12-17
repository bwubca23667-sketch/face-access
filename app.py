"""Face Access Control - local web app.

Run with start_access.bat (Windows) or `python app.py`.
The server listens on 127.0.0.1 only; the browser supplies the camera.
"""
import csv
import os
import sys
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from flask import Flask, jsonify, request, send_from_directory

import engine as eng

BASE_DIR = Path(__file__).resolve().parent
KNOWN_DIR = BASE_DIR / "known"
LOG_FILE = BASE_DIR / "access_log.csv"
CACHE_FILE = BASE_DIR / ".cache" / "embeddings.json"
HOST = "127.0.0.1"
PORT = int(os.environ.get("FACE_PORT", "8765"))
STREAK_NEEDED = 2  # consecutive agreeing frames before a decision is shown/logged
FACE_GONE_SECONDS = 5  # after this long without a face, the next sighting is logged again
MAX_FRAMES_PER_ENROLL = 10

app = Flask(__name__, static_folder=str(BASE_DIR / "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

engine = eng.Engine(KNOWN_DIR, CACHE_FILE)

_state_lock = threading.Lock()
_state = {"key": None, "count": 0, "last_logged": None, "last_face_t": 0.0}


# ------------------------------------------------------------------ security
@app.before_request
def local_only():
    """Block DNS-rebinding / cross-site calls: only accept our own host and origin."""
    allowed_hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
    if request.host not in allowed_hosts:
        return jsonify(error="forbidden host"), 403
    origin = request.headers.get("Origin")
    if origin and origin.split("://", 1)[-1] not in allowed_hosts:
        return jsonify(error="forbidden origin"), 403


@app.after_request
def no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------------- logging
_log_lock = threading.Lock()
LOG_HEADER = ["timestamp", "status", "identity"]


def log_event(status, identity):
    with _log_lock:
        new = not LOG_FILE.is_file() or LOG_FILE.stat().st_size == 0
        with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(LOG_HEADER)
            w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), status, identity])


def _read_all_rows():
    if not LOG_FILE.is_file():
        return []
    with open(LOG_FILE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write_all_rows(rows):
    with open(LOG_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(LOG_HEADER)
        for r in rows:
            w.writerow([r.get(k, "") for k in LOG_HEADER])


def read_log(limit=500):
    """Newest first. `id` is the row's position in the file, used for deletion."""
    with _log_lock:
        rows = _read_all_rows()
    out = [dict(r, id=i) for i, r in enumerate(rows)]
    return out[-limit:][::-1]


# -------------------------------------------------------------------- helpers
def decode_image(data):
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not a valid image")
    return img


def not_ready():
    if engine.error:
        return jsonify(status="error", message=engine.error), 503
    if not engine.ready:
        return jsonify(status="loading", message="Loading face model..."), 503
    return None


# ----------------------------------------------------------------------- pages
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ------------------------------------------------------------------------ API
@app.get("/api/status")
def api_status():
    return jsonify(
        ready=engine.ready,
        error=engine.error,
        users=len(engine.db),
        threshold=eng.THRESHOLD,
        model=eng.MODEL_NAME,
        detector=eng.DETECTOR,
    )


@app.post("/api/verify")
def api_verify():
    blocked = not_ready()
    if blocked:
        return blocked
    try:
        frame = decode_image(request.get_data())
    except ValueError as exc:
        return jsonify(status="error", message=str(exc)), 400

    res = engine.identify(frame)
    now = time.time()
    with _state_lock:
        if res["state"] == "no_face":
            _state.update(key=None, count=0)
            return jsonify(status="no_face")

        if now - _state["last_face_t"] > FACE_GONE_SECONDS:
            _state["last_logged"] = None
        _state["last_face_t"] = now

        if res["state"] == "too_small":
            _state.update(key=None, count=0)
            return jsonify(status="too_small")
        if res["state"] == "empty_db":
            return jsonify(status="no_users")

        key = ("granted", res["person"]) if res["state"] == "match" else ("denied", "Unknown")
        if key == _state["key"]:
            _state["count"] += 1
        else:
            _state.update(key=key, count=1)

        if _state["count"] < STREAK_NEEDED:
            return jsonify(status="scanning")

        if _state["last_logged"] != key:
            log_event(key[0].upper(), key[1])
            _state["last_logged"] = key
        return jsonify(status=key[0], person=res["person"], distance=res["distance"])


@app.get("/api/users")
def api_users():
    return jsonify(users=engine.users())


@app.post("/api/enroll")
def api_enroll():
    blocked = not_ready()
    if blocked:
        return blocked
    name = (request.form.get("name") or "").strip()
    files = request.files.getlist("photos")
    if not eng.valid_name(name):
        return jsonify(error="Name: 1-40 letters, digits, spaces, '-' or '_'."), 400
    if not files:
        return jsonify(error="No photos received."), 400
    if len(files) > MAX_FRAMES_PER_ENROLL:
        return jsonify(error=f"At most {MAX_FRAMES_PER_ENROLL} photos at a time."), 400
    try:
        frames = [decode_image(f.read()) for f in files]
    except ValueError:
        return jsonify(error="One of the photos is not a valid image."), 400
    saved, rejected = engine.enroll(name, frames)
    with _state_lock:  # a changed database invalidates any running streak
        _state.update(key=None, count=0, last_logged=None)
    return jsonify(saved=saved, rejected=rejected, users=engine.users())


@app.delete("/api/users/<name>")
def api_delete(name):
    try:
        engine.delete(name)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    with _state_lock:
        _state.update(key=None, count=0, last_logged=None)
    return jsonify(users=engine.users())


@app.post("/api/reload")
def api_reload():
    blocked = not_ready()
    if blocked:
        return blocked
    skipped = engine.reindex()
    return jsonify(users=engine.users(), skipped=skipped)


@app.get("/api/log")
def api_log():
    return jsonify(rows=read_log())


@app.post("/api/log/delete")
def api_log_delete():
    ids = (request.get_json(silent=True) or {}).get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, int) and i >= 0 for i in ids):
        return jsonify(error="ids must be a list of row ids"), 400
    drop = set(ids)
    with _log_lock:
        rows = _read_all_rows()
        kept = [r for i, r in enumerate(rows) if i not in drop]
        _write_all_rows(kept)
    return jsonify(deleted=len(rows) - len(kept), rows=read_log())


@app.post("/api/log/clear")
def api_log_clear():
    with _log_lock:
        _write_all_rows([])
    with _state_lock:  # so the person standing there is logged again
        _state["last_logged"] = None
    return jsonify(rows=[])


# ------------------------------------------------------------------------ main
def main():
    KNOWN_DIR.mkdir(exist_ok=True)
    threading.Thread(target=engine.load, daemon=True).start()
    url = f"http://127.0.0.1:{PORT}"  # not "localhost": on Windows that can resolve to IPv6 and miss the server
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"Face Access Control running at {url}  (Ctrl+C or close this window to stop)")
    try:
        from waitress import serve

        serve(app, host=HOST, port=PORT, threads=4, ident="face-access")
    except ImportError:
        app.run(host=HOST, port=PORT, threaded=True)


if __name__ == "__main__":
    main()

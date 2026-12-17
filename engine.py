"""Face engine: preprocessing, embeddings, enrolment database and matching.

Embeddings of the photos in known/<person>/ are computed once and cached, so each
live frame costs a single detection + embedding plus a tiny matrix product
(instead of re-scanning the whole known/ folder for every frame).
"""
import json
import os
import re
import shutil
import threading
from pathlib import Path

import cv2
import numpy as np

MODEL_NAME = os.environ.get("FACE_MODEL", "SFace")
DETECTOR = os.environ.get("FACE_DETECTOR", "opencv")  # "yunet" is more robust if you want to try it
# Cosine distance; lower = more similar. SFace's published threshold is 0.593.
# 0.50 is deliberately stricter, which suits access control (fewer false accepts).
THRESHOLD = float(os.environ.get("FACE_THRESHOLD", "0.50"))
MIN_FACE_PX = int(os.environ.get("FACE_MIN_PX", "80"))  # ignore faces smaller than this (too far away)

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}$")


def imread_any(path):
    """cv2.imread that also works when the path has non-ASCII characters (Windows)."""
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except OSError:
        return None


def imwrite_jpg(path, img, quality=92):
    """cv2.imwrite that also works with non-ASCII paths. Returns True on success."""
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        return False
    try:
        Path(path).write_bytes(buf.tobytes())
        return True
    except OSError:
        return False


def valid_name(name):
    return bool(name) and bool(NAME_RE.match(name)) and name == name.strip()


def preprocess(frame):
    """CLAHE lighting correction + edge-preserving noise removal."""
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    out = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
    return cv2.bilateralFilter(out, d=7, sigmaColor=50, sigmaSpace=50)


class Engine:
    def __init__(self, known_dir, cache_file):
        self.known_dir = Path(known_dir)
        self.cache_file = Path(cache_file)
        self.known_dir.mkdir(parents=True, exist_ok=True)
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()  # TensorFlow inference + db are guarded by one lock
        self.db = {}  # person -> (n, d) float32 array of L2-normalised embeddings
        self.ready = False
        self.error = None
        self._embed_fn = None

    # ------------------------------------------------------------------ model
    def load(self):
        """Load the model (downloads weights on first run) and index known/."""
        try:
            os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
            print("[1/3] Loading TensorFlow and DeepFace (can take ~30 s)...", flush=True)
            from deepface import DeepFace

            def embed(img):
                return DeepFace.represent(
                    img_path=img,
                    model_name=MODEL_NAME,
                    detector_backend=DETECTOR,
                    enforce_detection=True,
                    align=True,
                )

            self._embed_fn = embed
            # warm-up so the first real frame is fast (and weights are fetched now)
            print("[2/3] Loading face model (first run downloads ~40 MB, needs internet)...", flush=True)
            DeepFace.represent(
                img_path=np.full((240, 320, 3), 128, np.uint8),
                model_name=MODEL_NAME,
                detector_backend=DETECTOR,
                enforce_detection=False,
            )
            print("[3/3] Indexing enrolled photos...", flush=True)
            self.reindex()
            self.ready = True
            print(f"READY. {len(self.db)} enrolled person(s). Use the browser window.", flush=True)
        except Exception as exc:  # surfaced in the UI and the console
            self.error = f"{type(exc).__name__}: {exc}"
            print("ERROR while starting the face model:", self.error, flush=True)

    def set_embedder(self, fn):
        """Inject an embedding function (used by tests)."""
        self._embed_fn = fn

    # -------------------------------------------------------------- embedding
    def embed(self, img_bgr):
        """Return (embedding | None, n_faces, face_width_px) for the largest face."""
        try:
            with self._lock:
                faces = self._embed_fn(img_bgr)
        except ValueError:  # DeepFace: no face detected
            return None, 0, 0
        if not faces:
            return None, 0, 0
        faces = sorted(
            faces,
            key=lambda f: f["facial_area"]["w"] * f["facial_area"]["h"],
            reverse=True,
        )
        best = faces[0]
        vec = np.asarray(best["embedding"], dtype=np.float32)
        vec /= np.linalg.norm(vec) + 1e-9
        return vec, len(faces), int(best["facial_area"]["w"])

    # --------------------------------------------------------------- database
    def _load_cache(self):
        try:
            return json.loads(self.cache_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def reindex(self):
        """Rebuild the in-memory database from known/, re-embedding only new/changed files."""
        cache = self._load_cache()
        if cache.get("_model") != [MODEL_NAME, DETECTOR]:
            cache = {"_model": [MODEL_NAME, DETECTOR]}
        fresh = {"_model": [MODEL_NAME, DETECTOR]}
        db, skipped = {}, []
        for person_dir in sorted(p for p in self.known_dir.iterdir() if p.is_dir()):
            if not valid_name(person_dir.name):
                continue
            vecs = []
            for img_path in sorted(person_dir.iterdir()):
                if img_path.suffix.lower() not in IMAGE_EXT:
                    continue
                key = f"{person_dir.name}/{img_path.name}"
                st = img_path.stat()
                sig = [st.st_mtime_ns, st.st_size]
                hit = cache.get(key)
                if hit and hit["sig"] == sig and hit["emb"]:
                    emb = np.asarray(hit["emb"], dtype=np.float32)
                else:
                    img = imread_any(img_path)
                    emb = None
                    if img is not None:
                        emb, _, _ = self.embed(preprocess(img))
                    fresh_emb = emb.tolist() if emb is not None else None
                    fresh[key] = {"sig": sig, "emb": fresh_emb}
                    if emb is None:
                        skipped.append(key)
                        continue
                    vecs.append(emb)
                    continue
                fresh[key] = {"sig": sig, "emb": emb.tolist()}
                vecs.append(emb)
            if vecs:
                db[person_dir.name] = np.vstack(vecs)
        with self._lock:
            self.db = db
        try:
            self.cache_file.write_text(json.dumps(fresh), encoding="utf-8")
        except OSError:
            pass
        return skipped

    def users(self):
        out = []
        for name, arr in sorted(self.db.items(), key=lambda kv: kv[0].lower()):
            out.append({"name": name, "photos": int(arr.shape[0])})
        return out

    # --------------------------------------------------------------- matching
    def identify(self, frame_bgr):
        """Classify one camera frame.

        Returns dict(state, person, distance) where state is one of:
        no_face, too_small, match, unknown, empty_db.
        """
        vec, n, width = self.embed(preprocess(frame_bgr))
        if vec is None:
            return {"state": "no_face", "person": None, "distance": None, "faces": 0}
        if width < MIN_FACE_PX:
            return {"state": "too_small", "person": None, "distance": None, "faces": n}
        db = self.db
        if not db:
            return {"state": "empty_db", "person": None, "distance": None, "faces": n}
        best_name, best_dist = None, 9.0
        for name, arr in db.items():
            dist = float(1.0 - np.max(arr @ vec))
            if dist < best_dist:
                best_name, best_dist = name, dist
        if best_dist <= THRESHOLD:
            return {"state": "match", "person": best_name, "distance": round(best_dist, 3), "faces": n}
        return {"state": "unknown", "person": None, "distance": round(best_dist, 3), "faces": n}

    # -------------------------------------------------------------- enrolment
    def person_dir(self, name):
        if not valid_name(name):
            raise ValueError("Use 1-40 letters, digits, spaces, '-' or '_'.")
        path = (self.known_dir / name).resolve()
        if self.known_dir.resolve() not in path.parents:
            raise ValueError("Invalid name.")
        return path

    def enroll(self, name, frames):
        """Validate frames (exactly one usable face each) and save them. Returns (saved, rejected)."""
        folder = self.person_dir(name)
        folder.mkdir(exist_ok=True)
        existing = [p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXT]
        idx = len(existing) + 1
        saved, rejected = 0, []
        for i, frame in enumerate(frames, 1):
            vec, n, width = self.embed(preprocess(frame))
            if vec is None:
                rejected.append(f"photo {i}: no face found")
            elif n > 1:
                rejected.append(f"photo {i}: more than one face")
            elif width < MIN_FACE_PX:
                rejected.append(f"photo {i}: face too small, move closer")
            else:
                while (folder / f"{idx}.jpg").exists():
                    idx += 1
                if imwrite_jpg(folder / f"{idx}.jpg", frame):
                    saved += 1
                else:
                    rejected.append(f"photo {i}: could not write the file (check folder permissions)")
                idx += 1
        if saved == 0 and not existing:
            shutil.rmtree(folder, ignore_errors=True)
        if saved:
            self.reindex()
        return saved, rejected

    def delete(self, name):
        folder = self.person_dir(name)
        if folder.is_dir():
            shutil.rmtree(folder)
        self.reindex()

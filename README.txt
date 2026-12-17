FACE ACCESS CONTROL  -  local web app
=====================================

START:  double-click start_access.bat
        (first run: creates .venv, installs dependencies, downloads the face model;
         needs internet and a few minutes. Later runs start in seconds.)
        Your browser opens http://localhost:8765. Close the black window to stop.

FIRST USE
  1. Open the "Users" tab, type a name, click "Capture 5 photos".
  2. Open the "Access" tab. You should see ACCESS GRANTED - <name>.
  3. Test with someone else (or a photo of a stranger held to the camera): ACCESS DENIED.
  4. After a granted result the screen turns translucent green with a tick, the name and
     "Access granted", then a demo "BRAINWARE UNIVERSITY - Student Portal" screen opens.
     "Sign out" returns to the camera (step away and look again to open it a second time).
     Denied shows translucent red with a cross and "Access denied".
  5. The "Log" tab (and access_log.csv) records each granted/denied event. Tick rows and use
     "Delete selected", click x on a row, or "Clear all".

FOLDERS
  known/<name>/*.jpg   enrolled photos (the Users tab manages these; you may also drop photos in
                       by hand and press "Rescan known/ folder")
  test_data/           put LFW / CelebA / FaceScrub images here for testing ONLY
  static/              web interface (index.html, style.css, app.js)
  app.py, engine.py    server and face-matching code
  requirements.txt     pinned dependency ranges (installed into .venv)

DO
  - Use clear, front-facing, well-lit photos; 3-5 per person.
  - Test false accepts/rejects in your own lighting before relying on it.
DO NOT
  - Put LFW / CelebA / FaceScrub folders inside known/ (strangers would be granted access).
  - Connect a physical door-lock relay before that testing. A face match on a webcam can be
    fooled by a photo or video of a person: this is a convenience system, not a security lock.
  - Also install "opencv-python" in .venv; DeepFace brings its own OpenCV build and two copies conflict.

TUNING (optional environment variables, set before launching)
  FACE_THRESHOLD   cosine distance, default 0.50. Lower = stricter (fewer false accepts).
  FACE_DETECTOR    default "opencv". "yunet" is more robust to angle/lighting if you want to try it.
  FACE_MIN_PX      minimum face width in pixels, default 80 (ask people to move closer if smaller).
  FACE_PORT        default 8765.

RESET
  Delete the .venv folder to force a clean reinstall of all dependencies.

IF NOTHING HAPPENS
  The black console window prints progress: [1/3] [2/3] [3/3] then READY. Wait for READY on the first run.
  - Window closes at once / "Python not found": install Python 3.12 from python.org (tick "Add to PATH").
  - Stuck on "Getting ready": the first run downloads the face model (~40 MB) from GitHub; needs internet.
  - "DLL load failed": install the Microsoft Visual C++ Redistributable (x64), https://aka.ms/vs/17/release/vc_redist.x64.exe
  - "Nobody is enrolled yet": open Users, type your name, click "Capture 5 photos".
  - "Camera is blocked": click the camera icon in the address bar and Allow; close Zoom/Teams/other camera apps.
  - "Move closer": the face must be at least ~80 px wide in the picture; sit about an arm's length away.
  - Always "Looking for a face": face the camera straight on with light in front of you, not behind.
  If it still fails, copy the last lines of the console window and send them to me.

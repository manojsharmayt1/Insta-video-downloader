import os, re, tempfile, shutil, threading, time, logging
from pathlib import Path
from flask import Flask, jsonify, request, send_file, after_this_request
import yt_dlp

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
logging.basicConfig(level=logging.INFO)
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
URL_RE = re.compile(r"^https?://(www\\.)?instagram\\.com/(reel|reels|p|tv)/[A-Za-z0-9_-]+/?(?:\\?.*)?$", re.I)

@app.after_request
def cors(response):
    response.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response

@app.route("/api/<path:path>", methods=["OPTIONS"])
def options(path):
    return "", 204

def url_from_request():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    return url if URL_RE.match(url) else None

def ydl_opts(template, skip=False):
    opts = {"quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "best[ext=mp4]/best", "outtmpl": template,
            "retries": 2, "fragment_retries": 2, "socket_timeout": 30}
    if skip: opts["skip_download"] = True
    return opts

@app.get("/health")
def health():
    return jsonify(status="ok")

@app.post("/api/info")
def info():
    url = url_from_request()
    if not url: return jsonify(error="Valid public Instagram URL required."), 400
    try:
        with yt_dlp.YoutubeDL(ydl_opts(str(Path(tempfile.gettempdir()) / "info_%(id)s.%(ext)s"), True)) as ydl:
            data = ydl.extract_info(url, download=False)
        return jsonify(title=data.get("title") or "Instagram video", thumbnail=data.get("thumbnail"), duration=data.get("duration"))
    except Exception:
        app.logger.exception("Instagram info extraction failed")
        return jsonify(error="Could not read this post. It may be private, restricted, or temporarily blocked by Instagram."), 422

@app.post("/api/download")
def download():
    url = url_from_request()
    if not url: return jsonify(error="Valid public Instagram URL required."), 400
    folder = tempfile.mkdtemp(prefix="instasave-")
    try:
        with yt_dlp.YoutubeDL(ydl_opts(str(Path(folder) / "%(id)s.%(ext)s"))) as ydl:
            info = ydl.extract_info(url, download=True)
            prepared = Path(ydl.prepare_filename(info))
        candidates = [p for p in Path(folder).iterdir() if p.is_file()]
        if not candidates: raise FileNotFoundError("yt-dlp produced no output")
        path = prepared if prepared.exists() else max(candidates, key=lambda p: p.stat().st_size)

        @after_this_request
        def cleanup(response):
            def remove_later():
                time.sleep(90)
                shutil.rmtree(folder, ignore_errors=True)
            threading.Thread(target=remove_later, daemon=True).start()
            return response

        return send_file(str(path), as_attachment=True,
                         download_name="instagram-video" + path.suffix)
    except Exception:
        app.logger.exception("Instagram video download failed")
        shutil.rmtree(folder, ignore_errors=True)
        return jsonify(error="Download failed while preparing the file. Check Render logs for details."), 422

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))

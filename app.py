import os, re, tempfile, shutil, threading, time
from pathlib import Path
from flask import Flask, jsonify, request, send_file, make_response
import yt_dlp

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
URL_RE = re.compile(r"^https?://(www\.)?instagram\.com/(reel|reels|p|tv)/[A-Za-z0-9_-]+/?(?:\?.*)?$", re.I)

@app.after_request
def cors(response):
    response.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response

@app.route("/api/<path:path>", methods=["OPTIONS"])
def options(path):
    return make_response("", 204)

def opts(template, skip=False):
    o = {"quiet": True, "no_warnings": True, "noplaylist": True,
         "format": "bestvideo*+bestaudio/best", "merge_output_format": "mp4",
         "outtmpl": template, "retries": 2, "fragment_retries": 2, "socket_timeout": 25}
    if skip: o["skip_download"] = True
    return o

def get_url():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not URL_RE.match(url): return None
    return url

@app.get("/health")
def health():
    return jsonify(status="ok")

@app.post("/api/info")
def info():
    url = get_url()
    if not url: return jsonify(error="Valid public Instagram Reel or post URL required."), 400
    try:
        with yt_dlp.YoutubeDL(opts(str(Path(tempfile.gettempdir()) / "info_%(id)s.%(ext)s"), True)) as ydl:
            data = ydl.extract_info(url, download=False)
        return jsonify(title=data.get("title") or "Instagram video", thumbnail=data.get("thumbnail"), duration=data.get("duration"))
    except Exception:
        return jsonify(error="Could not read this post. It may be private, restricted, or blocked by Instagram."), 422

@app.post("/api/download")
def download():
    url = get_url()
    if not url: return jsonify(error="Valid public Instagram URL required."), 400
    folder = tempfile.mkdtemp(prefix="instasave-")
    try:
        with yt_dlp.YoutubeDL(opts(str(Path(folder) / "%(id)s.%(ext)s"))) as ydl:
            data = ydl.extract_info(url, download=True)
            candidate = Path(ydl.prepare_filename(data))
        mp4 = candidate.with_suffix(".mp4")
        path = mp4 if mp4.exists() else candidate
        if not path.exists():
            found = list(Path(folder).glob("*"))
            if not found: raise RuntimeError("Output missing")
            path = found[0]
        @app.after_request
        def cleanup(response):
            def later():
                time.sleep(60); shutil.rmtree(folder, ignore_errors=True)
            threading.Thread(target=later, daemon=True).start()
            return response
        return send_file(str(path), as_attachment=True, download_name="instagram-video.mp4", mimetype="video/mp4")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        return jsonify(error="Download failed. Public posts are not guaranteed to be extractable."), 422

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))

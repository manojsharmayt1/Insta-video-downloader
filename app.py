import os, re, tempfile, shutil, logging, threading, time
from pathlib import Path
from urllib.parse import urlparse
from flask import Flask, jsonify, request, send_file, redirect, after_this_request
import yt_dlp

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
logging.basicConfig(level=logging.INFO)
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*").rstrip("/")
ALLOWED_HOSTS = {
    "instagram.com", "youtube.com", "youtu.be", "youtube-nocookie.com", "tiktok.com",
    "x.com", "twitter.com", "snapchat.com", "facebook.com", "fb.watch", "pinterest.com",
    "pin.it", "reddit.com", "redd.it", "vimeo.com", "threads.net"
}

def valid_url(value):
    try:
        p = urlparse(value)
        host = (p.hostname or "").lower().removeprefix("www.")
        return p.scheme in ("http", "https") and any(host == d or host.endswith("." + d) for d in ALLOWED_HOSTS)
    except Exception:
        return False

@app.after_request
def cors(response):
    response.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN or "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Vary"] = "Origin"
    return response

@app.route("/api/<path:path>", methods=["OPTIONS"])
def options(path): return "", 204

@app.get("/health")
def health(): return jsonify(status="ok")

@app.get("/")
def home(): return jsonify(service="VIDO video extraction API", status="ok")

def request_url():
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or request.args.get("url") or "").strip()
    return url if valid_url(url) else None

def ydl_options():
    return {"quiet": True, "no_warnings": True, "noplaylist": True,
            "format": "best[ext=mp4]/best", "retries": 1,
            "fragment_retries": 1, "socket_timeout": 25,
            "extractor_retries": 1, "ignoreerrors": False}

def extract(url):
    with yt_dlp.YoutubeDL(ydl_options()) as ydl:
        return ydl.extract_info(url, download=False)

@app.post("/api/info")
def info():
    url = request_url()
    if not url: return jsonify(error="A valid public URL from a supported platform is required."), 400
    try:
        data = extract(url)
        if not data: raise RuntimeError("No media information returned")
        return jsonify(title=data.get("title") or "Video", thumbnail=data.get("thumbnail"),
                       duration=data.get("duration"), preview_url=data.get("url"))
    except Exception as exc:
        app.logger.exception("Video info extraction failed")
        return jsonify(error="Could not read this post. It may be private, restricted, unavailable, or temporarily blocked by the platform."), 422

@app.get("/api/preview")
def preview():
    url = request_url()
    if not url: return jsonify(error="A valid public video URL is required."), 400
    try:
        data = extract(url)
        media_url = data.get("url")
        if not media_url:
            formats = [f for f in (data.get("formats") or []) if f.get("url") and f.get("vcodec") != "none"]
            if not formats: return jsonify(error="Preview stream is not available for this video."), 422
            media_url = max(formats, key=lambda f: f.get("height") or 0)["url"]
        return redirect(media_url, code=302)
    except Exception:
        app.logger.exception("Preview extraction failed")
        return jsonify(error="Preview is not available for this post."), 422

@app.post("/api/download")
def download():
    url = request_url()
    if not url: return jsonify(error="A valid public URL from a supported platform is required."), 400
    folder = tempfile.mkdtemp(prefix="vido-")
    try:
        opts = ydl_options(); opts["outtmpl"] = str(Path(folder) / "%(title).80s-%(id)s.%(ext)s"); opts["format"] = "best[ext=mp4]/best"
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=True)
            prepared = Path(ydl.prepare_filename(data))
        candidates = [p for p in Path(folder).iterdir() if p.is_file()]
        if not candidates: raise FileNotFoundError("No output file produced")
        path = prepared if prepared.exists() else max(candidates, key=lambda p:p.stat().st_size)
        @after_this_request
        def cleanup(response):
            def later(): time.sleep(120); shutil.rmtree(folder, ignore_errors=True)
            threading.Thread(target=later, daemon=True).start()
            return response
        return send_file(str(path), as_attachment=True, download_name="vido-video" + path.suffix)
    except Exception:
        app.logger.exception("Video download failed")
        shutil.rmtree(folder, ignore_errors=True)
        return jsonify(error="Download failed. The platform may block extraction or the post may not be downloadable."), 422

if __name__ == "__main__": app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))

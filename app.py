import os
import re
import tempfile
import shutil
import threading
import time
import logging
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_file, after_this_request, redirect
import yt_dlp


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024
logging.basicConfig(level=logging.INFO)
app.logger.setLevel(logging.INFO)

ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")
INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com"}
POST_PATH_RE = re.compile(
    r"^/(?:reel|reels|p|tv)/[A-Za-z0-9_-]+/?$",
    re.IGNORECASE,
)


@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Range"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Expose-Headers"] = "Content-Length, Content-Range, Accept-Ranges"
    response.headers["Vary"] = "Origin"
    return response


@app.route("/api/<path:unused_path>", methods=["OPTIONS"])
def api_preflight(unused_path):
    return "", 204


def is_valid_instagram_url(value):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        parsed = urlparse(value.strip())
        hostname = (parsed.hostname or "").lower()
        return (
            parsed.scheme in ("http", "https")
            and hostname in INSTAGRAM_HOSTS
            and bool(POST_PATH_RE.fullmatch(parsed.path))
        )
    except (ValueError, TypeError):
        return False


def get_instagram_url():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None
    url = payload.get("url")
    return url.strip() if is_valid_instagram_url(url) else None


def make_ydl_options(output_template=None, skip_download=False):
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "best[ext=mp4]/best",
        "retries": 2,
        "fragment_retries": 2,
        "socket_timeout": 30,
    }
    if output_template:
        options["outtmpl"] = output_template
    if skip_download:
        options["skip_download"] = True
    return options


def extract_media_url(info):
    # yt-dlp may return a direct URL, or a list of available formats.
    direct = info.get("url")
    if direct:
        return direct

    formats = info.get("requested_formats") or info.get("formats") or []
    usable = [
        item for item in formats
        if item.get("url") and item.get("vcodec") != "none"
    ]
    if not usable:
        return None

    mp4 = [item for item in usable if item.get("ext") == "mp4"]
    chosen = max(mp4 or usable, key=lambda item: item.get("height") or 0)
    return chosen.get("url")


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.post("/api/info")
def video_info():
    url = get_instagram_url()
    if not url:
        return jsonify(error="Valid Instagram Reel, post, or video URL required."), 400

    try:
        with yt_dlp.YoutubeDL(make_ydl_options(skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)

        return jsonify(
            title=info.get("title") or "Instagram video",
            thumbnail=info.get("thumbnail"),
            duration=info.get("duration"),
        )
    except Exception:
        app.logger.exception("Instagram information extraction failed")
        return jsonify(
            error="Instagram could not provide this post. It may be private, restricted, unavailable, or temporarily rate-limited."
        ), 422


@app.get("/api/preview")
def preview_video():
    url = request.args.get("url", "").strip()
    if not is_valid_instagram_url(url):
        return jsonify(error="Valid Instagram URL required."), 400

    try:
        with yt_dlp.YoutubeDL(make_ydl_options(skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)

        media_url = extract_media_url(info)
        if not media_url:
            return jsonify(error="A playable video stream was not found."), 422

        # Redirect the browser video player to Instagram's temporary media URL.
        return redirect(media_url, code=302)

    except Exception:
        app.logger.exception("Instagram preview extraction failed")
        return jsonify(
            error="Preview is unavailable. Instagram may be blocking this post or the media link may have expired."
        ), 422


@app.post("/api/download")
def download_video():
    url = get_instagram_url()
    if not url:
        return jsonify(error="Valid Instagram Reel, post, or video URL required."), 400

    work_dir = tempfile.mkdtemp(prefix="reelx-")
    try:
        output_template = str(Path(work_dir) / "instagram_%(id)s.%(ext)s")
        with yt_dlp.YoutubeDL(make_ydl_options(output_template)) as ydl:
            info = ydl.extract_info(url, download=True)
            prepared_path = Path(ydl.prepare_filename(info))

        candidates = [p for p in Path(work_dir).iterdir() if p.is_file()]
        if not candidates:
            raise FileNotFoundError("yt-dlp produced no output file")

        file_path = prepared_path if prepared_path.exists() else max(
            candidates, key=lambda p: p.stat().st_size
        )

        @after_this_request
        def schedule_cleanup(response):
            def cleanup_later():
                time.sleep(120)
                shutil.rmtree(work_dir, ignore_errors=True)
            threading.Thread(target=cleanup_later, daemon=True).start()
            return response

        extension = file_path.suffix or ".mp4"
        return send_file(
            str(file_path),
            as_attachment=True,
            download_name=f"reelx-video{extension}",
            mimetype="video/mp4" if extension.lower() == ".mp4" else "application/octet-stream",
        )

    except Exception:
        app.logger.exception("Instagram video download failed")
        shutil.rmtree(work_dir, ignore_errors=True)
        return jsonify(
            error="Download failed while preparing the video. Please check Render application logs."
        ), 422


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))

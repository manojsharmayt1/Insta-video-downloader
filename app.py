import os
import re
import tempfile
import shutil
import threading
import time
import logging
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_file, after_this_request
import yt_dlp


# ---------------------------------------------------------
# InstaSave - Flask backend for Render
# ---------------------------------------------------------

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

logging.basicConfig(level=logging.INFO)
app.logger.setLevel(logging.INFO)

# For production, set this to your exact frontend origin.
# Example: https://your-website.example
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*")

INSTAGRAM_HOSTS = {"instagram.com", "www.instagram.com"}
POST_PATH_RE = re.compile(
    r"^/(?:reel|reels|p|tv)/[A-Za-z0-9_-]+/?$",
    re.IGNORECASE,
)


# ---------------------------------------------------------
# CORS
# ---------------------------------------------------------

@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = ALLOWED_ORIGIN
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Vary"] = "Origin"
    return response


@app.route("/api/<path:unused_path>", methods=["OPTIONS"])
def api_preflight(unused_path):
    return "", 204


# ---------------------------------------------------------
# URL validation
# ---------------------------------------------------------

def is_valid_instagram_url(value):
    if not isinstance(value, str):
        return False

    value = value.strip()
    if not value:
        return False

    try:
        parsed = urlparse(value)
        hostname = (parsed.hostname or "").lower()

        if parsed.scheme not in ("http", "https"):
            return False

        if hostname not in INSTAGRAM_HOSTS:
            return False

        if not POST_PATH_RE.fullmatch(parsed.path):
            return False

        return True

    except (ValueError, TypeError):
        return False


def get_instagram_url():
    payload = request.get_json(silent=True)

    if not isinstance(payload, dict):
        return None

    url = payload.get("url")
    return url.strip() if is_valid_instagram_url(url) else None


# ---------------------------------------------------------
# yt-dlp options
# ---------------------------------------------------------

def make_ydl_options(output_template, skip_download=False):
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        # Prefer a single MP4 file. This avoids requiring FFmpeg
        # to merge separate video and audio streams on Render.
        "format": "best[ext=mp4]/best",
        "outtmpl": output_template,
        "retries": 2,
        "fragment_retries": 2,
        "socket_timeout": 30,
    }

    if skip_download:
        options["skip_download"] = True

    return options


# ---------------------------------------------------------
# Health check
# ---------------------------------------------------------

@app.get("/health")
def health():
    return jsonify(status="ok")


# ---------------------------------------------------------
# Get video information
# ---------------------------------------------------------

@app.post("/api/info")
def video_info():
    url = get_instagram_url()

    if not url:
        return jsonify(
            error="Valid Instagram Reel, post, or video URL required."
        ), 400

    try:
        info_template = str(
            Path(tempfile.gettempdir()) / "instasave_info_%(id)s.%(ext)s"
        )

        with yt_dlp.YoutubeDL(
            make_ydl_options(info_template, skip_download=True)
        ) as ydl:
            info = ydl.extract_info(url, download=False)

        return jsonify(
            title=info.get("title") or "Instagram video",
            thumbnail=info.get("thumbnail"),
            duration=info.get("duration"),
        )

    except Exception:
        app.logger.exception("Instagram information extraction failed")
        return jsonify(
            error=(
                "Instagram could not provide this post. It may be private, "
                "restricted, unavailable, or temporarily rate-limited."
            )
        ), 422


# ---------------------------------------------------------
# Download video
# ---------------------------------------------------------

@app.post("/api/download")
def download_video():
    url = get_instagram_url()

    if not url:
        return jsonify(
            error="Valid Instagram Reel, post, or video URL required."
        ), 400

    work_dir = tempfile.mkdtemp(prefix="instasave-")

    try:
        output_template = str(
            Path(work_dir) / "instagram_%(id)s.%(ext)s"
        )

        with yt_dlp.YoutubeDL(
            make_ydl_options(output_template)
        ) as ydl:
            info = ydl.extract_info(url, download=True)
            prepared_path = Path(ydl.prepare_filename(info))

        # Locate the actual downloaded file. The final extension can
        # differ from the initially prepared filename.
        candidates = [
            path for path in Path(work_dir).iterdir()
            if path.is_file()
        ]

        if not candidates:
            raise FileNotFoundError(
                "yt-dlp completed without creating an output file."
            )

        if prepared_path.exists():
            file_path = prepared_path
        else:
            file_path = max(
                candidates,
                key=lambda path: path.stat().st_size
            )

        # Remove temporary files after the response has had time to
        # finish streaming the download to the user.
        @after_this_request
        def schedule_cleanup(response):
            def cleanup_later():
                time.sleep(120)
                shutil.rmtree(work_dir, ignore_errors=True)

            threading.Thread(
                target=cleanup_later,
                daemon=True
            ).start()

            return response

        extension = file_path.suffix or ".mp4"

        return send_file(
            str(file_path),
            as_attachment=True,
            download_name=f"instagram-video{extension}",
            mimetype=(
                "video/mp4"
                if extension.lower() == ".mp4"
                else "application/octet-stream"
            ),
        )

    except Exception:
        app.logger.exception("Instagram video download failed")
        shutil.rmtree(work_dir, ignore_errors=True)

        return jsonify(
            error=(
                "Download failed while preparing the video. "
                "Please check the Render application logs."
            )
        ), 422


# ---------------------------------------------------------
# Local development entry point
# ---------------------------------------------------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)

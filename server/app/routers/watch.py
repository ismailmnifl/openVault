from __future__ import annotations

import functools
import json
import re
import subprocess
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.database import db
from app.scanner import get_short_path


router = APIRouter(prefix="/api/watch", tags=["watch"])


class ProfileCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    avatar_color: str = "#6366f1"


class WatchProgressUpdate(BaseModel):
    profile_id: int = 1
    item_id: int
    position_sec: float = Field(ge=0.0)
    duration_sec: float = Field(ge=0.0)
    completed: bool = False


@functools.lru_cache(maxsize=1)
def _detect_video_encoder() -> str:
    ffmpeg = settings.ffmpeg_path
    if not ffmpeg:
        return "libx264"
    try:
        res = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=10)
        out = res.stdout or ""
        for hw in ("h264_nvenc", "h264_qsv", "h264_amf"):
            if hw in out:
                return hw
    except Exception:
        pass
    return "libx264"


@router.get("/profiles")
def list_profiles():
    rows = db.fetch_all("SELECT * FROM profiles ORDER BY id ASC")
    return {"profiles": rows}


@router.post("/profiles")
def create_profile(payload: ProfileCreate):
    existing = db.fetch_one("SELECT id FROM profiles WHERE name = ?", (payload.name.strip(),))
    if existing:
        raise HTTPException(status_code=409, detail="Profile name already exists.")
    pid = db.execute(
        "INSERT INTO profiles (name, avatar_color) VALUES (?, ?)",
        (payload.name.strip(), payload.avatar_color),
    )
    return {"id": pid}


@router.get("/catalog")
def watch_catalog(media_type: str | None = Query(default=None, pattern="^(movie|series|anime|video)$")):
    if media_type:
        rows = db.fetch_all(
            """
            SELECT id, filename, media_type, title, release_year, season, episode, duration_sec, size_bytes, metadata_json
            FROM media_items
            WHERE media_type = ? AND is_vaulted = 0 AND is_trashed = 0
            ORDER BY COALESCE(title, filename) ASC, season ASC, episode ASC
            """,
            (media_type,),
        )
    else:
        rows = db.fetch_all(
            """
            SELECT id, filename, media_type, title, release_year, season, episode, duration_sec, size_bytes, metadata_json
            FROM media_items
            WHERE media_type IN ('movie', 'series', 'anime') AND is_vaulted = 0 AND is_trashed = 0
            ORDER BY COALESCE(title, filename) ASC, season ASC, episode ASC
            """
        )
    return {"items": rows, "encoder": _detect_video_encoder()}


@router.get("/continue")
def continue_watching(profile_id: int = 1):
    rows = db.fetch_all(
        """
        SELECT m.id, m.filename, m.media_type, m.title, m.season, m.episode,
               wp.position_sec, wp.duration_sec, wp.completed, wp.updated_at
        FROM watch_progress wp
        JOIN media_items m ON m.id = wp.item_id
        WHERE wp.profile_id = ? AND wp.completed = 0 AND wp.position_sec > 5 AND m.is_trashed = 0
        ORDER BY wp.updated_at DESC
        LIMIT 30
        """,
        (profile_id,),
    )
    return {"items": rows}


@router.post("/progress")
def update_progress(payload: WatchProgressUpdate):
    completed = 1 if (payload.completed or (payload.duration_sec > 0 and payload.position_sec / payload.duration_sec >= 0.92)) else 0
    db.execute(
        """
        INSERT INTO watch_progress (profile_id, item_id, position_sec, duration_sec, completed, updated_at)
        VALUES (?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(profile_id, item_id) DO UPDATE SET
            position_sec = excluded.position_sec,
            duration_sec = excluded.duration_sec,
            completed = excluded.completed,
            updated_at = datetime('now')
        """,
        (payload.profile_id, payload.item_id, payload.position_sec, payload.duration_sec, completed),
    )
    return {"ok": True, "completed": bool(completed)}


@router.post("/{item_id}/fetch-metadata")
def fetch_free_metadata(item_id: int):
    item = db.fetch_one("SELECT * FROM media_items WHERE id = ? AND is_vaulted = 0", (item_id,))
    if not item:
        raise HTTPException(status_code=404, detail="Item not found.")

    query = item["title"] or Path(item["filename"]).stem
    meta = json.loads(item["metadata_json"] or "{}")

    try:
        resp = httpx.get("https://api.tvmaze.com/singlesearch/shows", params={"q": query}, timeout=8.0)
        if resp.status_code == 200:
            data = resp.json()
            meta["poster_url"] = (data.get("image") or {}).get("medium")
            meta["summary"] = re.sub(r"<[^>]+>", "", data.get("summary") or "")
            meta["genres"] = data.get("genres") or []
            db.execute(
                "UPDATE media_items SET metadata_json = ?, updated_at = datetime('now') WHERE id = ?",
                (json.dumps(meta), item_id),
            )
            return {"updated": True, "metadata": meta}
    except Exception:
        pass

    return {"updated": False, "metadata": meta}


@router.get("/{item_id}/subtitles")
def get_subtitles_vtt(item_id: int):
    item = db.fetch_one("SELECT path FROM media_items WHERE id = ? AND is_vaulted = 0", (item_id,))
    if not item:
        raise HTTPException(status_code=404, detail="Item not found.")

    video_path = Path(item["path"])
    for ext in (".vtt", ".srt"):
        sub_path = video_path.with_suffix(ext)
        if sub_path.exists():
            raw = sub_path.read_text(encoding="utf-8", errors="ignore")
            if ext == ".vtt":
                return PlainTextResponse(raw, media_type="text/vtt")
            # Convert SRT timestamps (00:00:01,500 -> 00:00:01.500) to WebVTT
            vtt_body = re.sub(r"(\d{2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", raw)
            return PlainTextResponse(f"WEBVTT\n\n{vtt_body}", media_type="text/vtt")

    raise HTTPException(status_code=404, detail="No sidecar subtitle (.srt/.vtt) found.")


@router.get("/{item_id}/transcode")
def transcode_stream(item_id: int, start_sec: float = Query(default=0.0, ge=0.0)):
    ffmpeg = settings.ffmpeg_path
    if not ffmpeg:
        raise HTTPException(status_code=501, detail="FFmpeg not installed on server.")

    item = db.fetch_one("SELECT path FROM media_items WHERE id = ? AND is_vaulted = 0", (item_id,))
    if not item:
        raise HTTPException(status_code=404, detail="Item not found.")

    src = Path(item["path"])
    if not src.exists():
        raise HTTPException(status_code=404, detail="Source file missing on disk.")

    encoder = _detect_video_encoder()
    cmd = [
        ffmpeg,
        "-ss", str(start_sec),
        "-i", get_short_path(src),
        "-c:v", encoder,
        "-preset", "fast",
        "-c:a", "aac",
        "-ac", "2",
        "-f", "mp4",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "pipe:1",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _iter_proc():
        assert proc.stdout is not None
        try:
            while chunk := proc.stdout.read(256 * 1024):
                yield chunk
        finally:
            proc.kill()
            proc.wait()

    return StreamingResponse(_iter_proc(), media_type="video/mp4")
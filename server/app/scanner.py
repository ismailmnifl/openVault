from __future__ import annotations

import ctypes
import json
import logging
import mimetypes
import os
import re
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import exifread
import imagehash
import mutagen
import xxhash
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from pypdf import PdfReader
from docx import Document as DocxDocument

from app.config import settings
from app.database import db

register_heif_opener()
logger = logging.getLogger("openvault.scanner")

IGNORED_DIRS = {
    "$recycle.bin",
    "system volume information",
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "@eadir",
    ".trash",
}

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".gif", ".bmp", ".tiff", ".tif"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".flv", ".wmv"}
AUDIO_EXTS = {".mp3", ".flac", ".aac", ".m4a", ".ogg", ".opus", ".wav", ".wma"}
DOC_EXTS = {".pdf", ".docx", ".txt", ".md", ".csv", ".json", ".xlsx", ".pptx", ".epub"}

_stop_events: dict[int, threading.Event] = {}
_scan_lock = threading.Lock()


def get_short_path(path: Path) -> str:
    """Windows short-path fallback for libraries that mishandle non-ASCII paths."""
    raw = str(path)
    if os.name != "nt":
        return raw
    try:
        raw.encode("ascii")
        return raw
    except UnicodeEncodeError:
        buf = ctypes.create_unicode_buffer(512)
        res = ctypes.windll.kernel32.GetShortPathNameW(raw, buf, 512)
        return buf.value if res > 0 else raw


def request_scan_stop(job_id: int) -> bool:
    ev = _stop_events.get(job_id)
    if ev:
        ev.set()
        return True
    row = db.fetch_one("SELECT status FROM jobs WHERE id = ?", (job_id,))
    if row and row["status"] in ("pending", "running"):
        db.execute(
            "UPDATE jobs SET status = 'cancelled', message = 'Cancelled by user', updated_at = datetime('now') WHERE id = ?",
            (job_id,),
        )
        return True
    return False


def _compute_xxhash(path: Path) -> str:
    h = xxhash.xxh64()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _dms_to_decimal(dms: Any, ref: str) -> float | None:
    try:
        values = dms.values
        deg = float(values[0].num) / float(values[0].den)
        minute = float(values[1].num) / float(values[1].den)
        sec = float(values[2].num) / float(values[2].den)
        dec = deg + minute / 60.0 + sec / 3600.0
        if ref in ("S", "W"):
            dec = -dec
        return round(dec, 6)
    except Exception:
        return None


def _extract_image_meta(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    safe_p = get_short_path(path)
    try:
        with Image.open(safe_p) as img:
            img = ImageOps.exif_transpose(img)
            meta["width"], meta["height"] = img.size
            meta["perceptual_hash"] = str(imagehash.phash(img))
    except Exception as exc:
        logger.debug("Image meta failed for %s: %s", path, exc)

    try:
        with open(path, "rb") as f:
            tags = exifread.process_file(f, details=False)
        if "EXIF DateTimeOriginal" in tags:
            dt_str = str(tags["EXIF DateTimeOriginal"]).replace(":", "-", 2)
            meta["taken_at"] = dt_str
        if "Image Make" in tags:
            meta["camera_make"] = str(tags["Image Make"]).strip()
        if "Image Model" in tags:
            meta["camera_model"] = str(tags["Image Model"]).strip()
        if "GPS GPSLatitude" in tags and "GPS GPSLatitudeRef" in tags:
            meta["gps_lat"] = _dms_to_decimal(tags["GPS GPSLatitude"], str(tags["GPS GPSLatitudeRef"]))
        if "GPS GPSLongitude" in tags and "GPS GPSLongitudeRef" in tags:
            meta["gps_lon"] = _dms_to_decimal(tags["GPS GPSLongitude"], str(tags["GPS GPSLongitudeRef"]))
    except Exception:
        pass
    return meta


def _extract_video_meta(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    ffprobe = settings.ffprobe_path
    if not ffprobe:
        return meta
    try:
        cmd = [
            ffprobe,
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            get_short_path(path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode == 0 and res.stdout:
            data = json.loads(res.stdout)
            fmt = data.get("format", {})
            if "duration" in fmt:
                meta["duration_sec"] = round(float(fmt["duration"]), 2)
            for stream in data.get("streams", []):
                if stream.get("codec_type") == "video":
                    meta["width"] = stream.get("width")
                    meta["height"] = stream.get("height")
                    break
    except Exception as exc:
        logger.debug("ffprobe failed for %s: %s", path, exc)
    return meta


def _parse_video_title(filename: str) -> dict[str, Any]:
    stem = Path(filename).stem
    clean = re.sub(r"[._]+", " ", stem).strip()
    meta: dict[str, Any] = {}

    se_match = re.search(r"(?i)\bS(\d{1,2})E(\d{1,3})\b", clean)
    if not se_match:
        se_match = re.search(r"(?i)\b(\d{1,2})x(\d{1,3})\b", clean)
    if se_match:
        meta["season"] = int(se_match.group(1))
        meta["episode"] = int(se_match.group(2))
        meta["title"] = clean[: se_match.start()].strip(" -")
        return meta

    anime_match = re.match(r"^(?:\[[^\]]+\]\s*)?(.+?)\s+-\s+(\d{1,3})(?:\s|\[|$)", clean)
    if anime_match:
        meta["title"] = anime_match.group(1).strip()
        meta["season"] = 1
        meta["episode"] = int(anime_match.group(2))
        return meta

    year_match = re.search(r"\b(19\d{2}|20\d{2})\b", clean)
    if year_match:
        meta["release_year"] = int(year_match.group(1))
        meta["title"] = clean[: year_match.start()].strip(" (-")
    else:
        meta["title"] = clean
    return meta


def _extract_audio_meta(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {}
    try:
        audio = mutagen.File(get_short_path(path), easy=True)
        if audio:
            if getattr(audio, "info", None) and getattr(audio.info, "length", None):
                meta["duration_sec"] = round(float(audio.info.length), 2)
            tags = {k: v[0] for k, v in audio.items() if v}
            meta["title"] = tags.get("title") or path.stem
            meta["metadata_json"] = json.dumps({
                "artist": tags.get("artist", "Unknown Artist"),
                "album": tags.get("album", "Unknown Album"),
                "genre": tags.get("genre", ""),
            })
    except Exception:
        meta["title"] = path.stem
    return meta


def _extract_doc_meta(path: Path) -> dict[str, Any]:
    ext = path.suffix.lower()
    text_parts: list[str] = []
    try:
        if ext == ".pdf":
            reader = PdfReader(str(path))
            for page in reader.pages[:10]:
                t = page.extract_text() or ""
                if t:
                    text_parts.append(t)
        elif ext == ".docx":
            doc = DocxDocument(str(path))
            for p in doc.paragraphs[:100]:
                if p.text.strip():
                    text_parts.append(p.text)
        elif ext in {".txt", ".md", ".csv", ".json"}:
            text_parts.append(path.read_text(encoding="utf-8", errors="ignore")[:8000])
    except Exception as exc:
        logger.debug("Document extraction failed for %s: %s", path, exc)

    ocr_text = "\n".join(text_parts)[:12000].strip() or None
    return {"ocr_text": ocr_text, "title": path.stem}


def generate_thumbnail(item_id: int, path: Path, media_type: str) -> Path | None:
    thumb_path = settings.thumbs_dir / f"{item_id}.jpg"
    if thumb_path.exists():
        return thumb_path
    try:
        if media_type in ("photo", "live_photo"):
            with Image.open(get_short_path(path)) as img:
                img = ImageOps.exif_transpose(img).convert("RGB")
                img.thumbnail((480, 480))
                img.save(thumb_path, "JPEG", quality=82)
            return thumb_path
        elif media_type in ("video", "movie", "series", "anime") and settings.ffmpeg_path:
            cmd = [
                settings.ffmpeg_path,
                "-y",
                "-ss", "00:00:02",
                "-i", get_short_path(path),
                "-frames:v", "1",
                "-vf", "scale=480:-1",
                str(thumb_path),
            ]
            subprocess.run(cmd, capture_output=True, timeout=15)
            if thumb_path.exists():
                return thumb_path
    except Exception as exc:
        logger.debug("Thumbnail failed for %s: %s", path, exc)
    return None


def _classify_media_type(ext: str, folder_category: str, parsed_video: dict[str, Any]) -> str:
    if ext in IMAGE_EXTS:
        return "photo"
    if ext in AUDIO_EXTS:
        return "music"
    if ext in DOC_EXTS:
        return "document"
    if ext in VIDEO_EXTS:
        if folder_category == "movies":
            if "season" in parsed_video and "episode" in parsed_video:
                return "series"
            return "movie"
        return "video"
    return "document"


def scan_folders(folder_id: int | None = None, job_id: int | None = None) -> dict[str, Any]:
    if job_id is None:
        job_id = db.execute(
            "INSERT INTO jobs (job_type, status, message) VALUES ('scan', 'running', 'Starting scan...')"
        )
    stop_event = threading.Event()
    _stop_events[job_id] = stop_event

    try:
        if folder_id is not None:
            folders = db.fetch_all("SELECT * FROM watched_folders WHERE id = ?", (folder_id,))
        else:
            folders = db.fetch_all("SELECT * FROM watched_folders")

        if not folders:
            db.execute(
                "UPDATE jobs SET status='completed', message='No watched folders configured', updated_at=datetime('now') WHERE id=?",
                (job_id,),
            )
            return {"job_id": job_id, "scanned": 0, "skipped": 0}

        all_files: list[tuple[dict[str, Any], Path]] = []
        for folder in folders:
            root = Path(folder["path"])
            if not root.exists():
                continue
            excluded = {p.lower() for p in json.loads(folder.get("excluded_patterns") or "[]")}
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [
                    d for d in dirnames
                    if d.lower() not in IGNORED_DIRS and d.lower() not in excluded and not d.startswith(".")
                ]
                for fname in filenames:
                    if fname.lower() in {"thumbs.db", "desktop.ini", ".ds_store"}:
                        continue
                    fpath = Path(dirpath) / fname
                    ext = fpath.suffix.lower()
                    if ext in IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS | DOC_EXTS:
                        all_files.append((folder, fpath))

        total = len(all_files)
        db.execute(
            "UPDATE jobs SET status='running', total=?, progress=0, message='Indexing files...', updated_at=datetime('now') WHERE id=?",
            (total, job_id),
        )

        existing_rows = db.fetch_all("SELECT path, mtime_ns, size_bytes FROM media_items")
        existing_map = {r["path"]: (r["mtime_ns"], r["size_bytes"]) for r in existing_rows}

        video_stems: set[tuple[str, str]] = {
            (str(p.parent), p.stem.lower())
            for _, p in all_files
            if p.suffix.lower() in VIDEO_EXTS
        }

        batch_params: list[tuple[Any, ...]] = []
        scanned = 0
        skipped = 0

        for idx, (folder, fpath) in enumerate(all_files, start=1):
            if stop_event.is_set():
                db.execute(
                    "UPDATE jobs SET status='cancelled', progress=?, message='Scan stopped by user', updated_at=datetime('now') WHERE id=?",
                    (idx - 1, job_id),
                )
                return {"job_id": job_id, "scanned": scanned, "skipped": skipped, "cancelled": True}

            try:
                stat = fpath.stat()
            except OSError:
                continue

            path_str = str(fpath.resolve())
            prev = existing_map.get(path_str)
            if prev and prev[0] == stat.st_mtime_ns and prev[1] == stat.st_size:
                skipped += 1
                if idx % 50 == 0:
                    db.execute("UPDATE jobs SET progress=?, updated_at=datetime('now') WHERE id=?", (idx, job_id))
                continue

            ext = fpath.suffix.lower()
            mime_type, _ = mimetypes.guess_type(path_str)
            file_hash = _compute_xxhash(fpath)
            parsed_video = _parse_video_title(fpath.name) if ext in VIDEO_EXTS else {}
            media_type = _classify_media_type(ext, folder["category"], parsed_video)

            companion_path: str | None = None
            if media_type == "photo" and (str(fpath.parent), fpath.stem.lower()) in video_stems:
                for vext in (".mov", ".mp4", ".MOV", ".MP4"):
                    cand = fpath.with_suffix(vext)
                    if cand.exists():
                        media_type = "live_photo"
                        companion_path = str(cand.resolve())
                        break

            meta: dict[str, Any] = {}
            if media_type in ("photo", "live_photo"):
                meta = _extract_image_meta(fpath)
            elif media_type in ("video", "movie", "series", "anime"):
                meta = {**_extract_video_meta(fpath), **parsed_video}
            elif media_type == "music":
                meta = _extract_audio_meta(fpath)
            elif media_type == "document":
                meta = _extract_doc_meta(fpath)

            taken_at = meta.get("taken_at") or datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
            is_vaulted = 1 if folder["is_private"] else 0

            batch_params.append((
                folder["id"],
                path_str,
                fpath.name,
                media_type,
                mime_type,
                file_hash,
                meta.get("perceptual_hash"),
                stat.st_size,
                stat.st_mtime_ns,
                meta.get("width"),
                meta.get("height"),
                meta.get("duration_sec"),
                taken_at,
                meta.get("camera_make"),
                meta.get("camera_model"),
                meta.get("gps_lat"),
                meta.get("gps_lon"),
                companion_path,
                is_vaulted,
                meta.get("ocr_text"),
                meta.get("title"),
                meta.get("release_year"),
                meta.get("season"),
                meta.get("episode"),
                meta.get("metadata_json", "{}"),
            ))
            scanned += 1

            if len(batch_params) >= 25:
                _flush_batch(batch_params)
                batch_params.clear()
                db.execute("UPDATE jobs SET progress=?, updated_at=datetime('now') WHERE id=?", (idx, job_id))

        if batch_params:
            _flush_batch(batch_params)

        for folder in folders:
            db.execute("UPDATE watched_folders SET last_scanned_at=datetime('now') WHERE id=?", (folder["id"],))

        db.execute(
            "UPDATE jobs SET status='completed', progress=?, message=?, updated_at=datetime('now') WHERE id=?",
            (total, f"Done: {scanned} indexed, {skipped} unchanged", job_id),
        )
        return {"job_id": job_id, "scanned": scanned, "skipped": skipped}
    except Exception as exc:
        logger.exception("Scan job %s failed", job_id)
        db.execute(
            "UPDATE jobs SET status='failed', message=?, updated_at=datetime('now') WHERE id=?",
            (str(exc), job_id),
        )
        raise
    finally:
        _stop_events.pop(job_id, None)


def _flush_batch(rows: list[tuple[Any, ...]]) -> None:
    sql = """
    INSERT INTO media_items (
        folder_id, path, filename, media_type, mime_type, file_hash, perceptual_hash,
        size_bytes, mtime_ns, width, height, duration_sec, taken_at, camera_make, camera_model,
        gps_lat, gps_lon, companion_path, is_vaulted, ocr_text, title, release_year,
        season, episode, metadata_json, updated_at
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
    ON CONFLICT(path) DO UPDATE SET
        file_hash=excluded.file_hash,
        perceptual_hash=excluded.perceptual_hash,
        size_bytes=excluded.size_bytes,
        mtime_ns=excluded.mtime_ns,
        width=excluded.width,
        height=excluded.height,
        duration_sec=excluded.duration_sec,
        taken_at=excluded.taken_at,
        companion_path=excluded.companion_path,
        ocr_text=excluded.ocr_text,
        title=excluded.title,
        release_year=excluded.release_year,
        season=excluded.season,
        episode=excluded.episode,
        metadata_json=excluded.metadata_json,
        updated_at=datetime('now')
    """
    db.executemany(sql, rows)
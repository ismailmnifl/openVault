from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.database import db
from app.scanner import generate_thumbnail, request_scan_stop, scan_folders
from app.security import sanitize_path, set_windows_hidden


router = APIRouter(prefix="/api/library", tags=["library"])


class FolderCreate(BaseModel):
    path: str
    label: str
    category: str = Field(default="media", pattern="^(media|movies|private|documents|music)$")
    is_private: bool = False
    hide_on_disk: bool = False
    excluded_patterns: list[str] = Field(default_factory=list)


class FolderUpdate(BaseModel):
    label: str | None = None
    category: str | None = Field(default=None, pattern="^(media|movies|private|documents|music)$")
    is_private: bool | None = None
    hide_on_disk: bool | None = None
    excluded_patterns: list[str] | None = None


class ScanRequest(BaseModel):
    folder_id: int | None = None


@router.get("/folders")
def list_folders():
    rows = db.fetch_all(
        """
        SELECT f.*,
               COUNT(m.id) AS item_count,
               COALESCE(SUM(m.size_bytes), 0) AS total_bytes
        FROM watched_folders f
        LEFT JOIN media_items m ON m.folder_id = f.id AND m.is_trashed = 0
        GROUP BY f.id
        ORDER BY f.created_at DESC
        """
    )
    return {"folders": rows}


@router.post("/folders")
def add_folder(payload: FolderCreate):
    resolved = sanitize_path(payload.path)
    if not resolved.exists() or not resolved.is_dir():
        raise HTTPException(status_code=400, detail="Folder path does not exist or is not a directory.")

    existing = db.fetch_one("SELECT id FROM watched_folders WHERE path = ?", (str(resolved),))
    if existing:
        raise HTTPException(status_code=409, detail="Folder is already watched.")

    folder_id = db.execute(
        """
        INSERT INTO watched_folders (path, label, category, is_private, hide_on_disk, excluded_patterns)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            str(resolved),
            payload.label.strip() or resolved.name,
            payload.category,
            1 if payload.is_private else 0,
            1 if payload.hide_on_disk else 0,
            json.dumps(payload.excluded_patterns),
        ),
    )
    if payload.hide_on_disk:
        set_windows_hidden(resolved, hidden=True)

    return {"id": folder_id, "path": str(resolved)}


@router.patch("/folders/{folder_id}")
def update_folder(folder_id: int, payload: FolderUpdate):
    folder = db.fetch_one("SELECT * FROM watched_folders WHERE id = ?", (folder_id,))
    if not folder:
        raise HTTPException(status_code=404, detail="Watched folder not found.")

    label = payload.label if payload.label is not None else folder["label"]
    category = payload.category if payload.category is not None else folder["category"]
    is_private = (1 if payload.is_private else 0) if payload.is_private is not None else folder["is_private"]
    hide_on_disk = (1 if payload.hide_on_disk else 0) if payload.hide_on_disk is not None else folder["hide_on_disk"]
    excluded = (
        json.dumps(payload.excluded_patterns)
        if payload.excluded_patterns is not None
        else folder["excluded_patterns"]
    )

    db.execute(
        """
        UPDATE watched_folders
        SET label = ?, category = ?, is_private = ?, hide_on_disk = ?, excluded_patterns = ?
        WHERE id = ?
        """,
        (label, category, is_private, hide_on_disk, excluded, folder_id),
    )

    if payload.is_private is not None:
        db.execute("UPDATE media_items SET is_vaulted = ? WHERE folder_id = ?", (is_private, folder_id))
    if payload.hide_on_disk is not None:
        set_windows_hidden(Path(folder["path"]), hidden=payload.hide_on_disk)

    return {"updated": True}


@router.delete("/folders/{folder_id}")
def delete_folder(folder_id: int):
    folder = db.fetch_one("SELECT * FROM watched_folders WHERE id = ?", (folder_id,))
    if not folder:
        raise HTTPException(status_code=404, detail="Watched folder not found.")
    db.execute("DELETE FROM watched_folders WHERE id = ?", (folder_id,))
    return {"deleted": True}


@router.post("/scan")
def start_scan(payload: ScanRequest):
    if payload.folder_id is not None:
        folder = db.fetch_one("SELECT id FROM watched_folders WHERE id = ?", (payload.folder_id,))
        if not folder:
            raise HTTPException(status_code=404, detail="Watched folder not found.")

    job_id = db.execute(
        "INSERT INTO jobs (job_type, status, message, payload_json) VALUES ('scan', 'pending', 'Queued', ?)",
        (json.dumps({"folder_id": payload.folder_id}),),
    )
    t = threading.Thread(target=scan_folders, args=(payload.folder_id, job_id), daemon=True)
    t.start()
    return {"job_id": job_id, "status": "pending"}


@router.post("/scan/{job_id}/stop")
def stop_scan(job_id: int):
    stopped = request_scan_stop(job_id)
    if not stopped:
        raise HTTPException(status_code=404, detail="Active scan job not found.")
    return {"job_id": job_id, "stopping": True}


@router.get("/jobs")
def list_jobs(limit: int = Query(default=30, ge=1, le=200)):
    rows = db.fetch_all("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))
    return {"jobs": rows}


@router.get("/jobs/{job_id}")
def get_job(job_id: int):
    row = db.fetch_one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Job not found.")
    return row


@router.get("/items")
def list_items(
    media_type: str | None = None,
    folder_id: int | None = None,
    search: str | None = None,
    favorite: bool | None = None,
    archived: bool = False,
    trashed: bool = False,
    limit: int = Query(default=60, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
):
    clauses = ["is_vaulted = 0", "is_trashed = ?", "is_archived = ?"]
    params: list[object] = [1 if trashed else 0, 1 if archived else 0]

    if media_type:
        clauses.append("media_type = ?")
        params.append(media_type)
    if folder_id is not None:
        clauses.append("folder_id = ?")
        params.append(folder_id)
    if favorite is not None:
        clauses.append("is_favorite = ?")
        params.append(1 if favorite else 0)
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(filename LIKE ? OR title LIKE ? OR ocr_text LIKE ? OR caption LIKE ?)")
        params.extend([like, like, like, like])

    where_sql = " AND ".join(clauses)
    total_row = db.fetch_one(f"SELECT COUNT(*) AS cnt FROM media_items WHERE {where_sql}", tuple(params))
    rows = db.fetch_all(
        f"""
        SELECT id, folder_id, filename, media_type, mime_type, size_bytes, width, height,
               duration_sec, taken_at, gps_lat, gps_lon, companion_path,
               is_favorite, is_archived, is_trashed, safety_status, title, release_year, season, episode
        FROM media_items
        WHERE {where_sql}
        ORDER BY COALESCE(taken_at, created_at) DESC, id DESC
        LIMIT ? OFFSET ?
        """,
        tuple([*params, limit, offset]),
    )
    return {"total": total_row["cnt"] if total_row else 0, "items": rows}


@router.get("/items/{item_id}")
def get_item(item_id: int):
    row = db.fetch_one("SELECT * FROM media_items WHERE id = ? AND is_vaulted = 0", (item_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Item not found.")
    return row


@router.get("/items/{item_id}/thumb")
def get_item_thumb(item_id: int):
    row = db.fetch_one("SELECT id, path, media_type FROM media_items WHERE id = ? AND is_vaulted = 0", (item_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Item not found.")
    thumb = generate_thumbnail(row["id"], Path(row["path"]), row["media_type"])
    if not thumb or not thumb.exists():
        raise HTTPException(status_code=404, detail="Thumbnail unavailable.")
    return FileResponse(thumb, media_type="image/jpeg")


def _iter_file_range(path: Path, start: int, end: int, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    with open(path, "rb") as f:
        f.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = f.read(min(chunk_size, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.get("/items/{item_id}/stream")
def stream_item(item_id: int, request: Request):
    row = db.fetch_one("SELECT path, mime_type FROM media_items WHERE id = ? AND is_vaulted = 0", (item_id,))
    if not row:
        raise HTTPException(status_code=404, detail="Item not found.")
    file_path = Path(row["path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Source file missing on disk.")

    file_size = os.path.getsize(file_path)
    media_type = row["mime_type"] or "application/octet-stream"
    range_header = request.headers.get("range")

    if not range_header:
        return StreamingResponse(
            _iter_file_range(file_path, 0, file_size - 1),
            media_type=media_type,
            headers={"Accept-Ranges": "bytes", "Content-Length": str(file_size)},
        )

    try:
        unit, byte_range = range_header.split("=", 1)
        if unit.strip().lower() != "bytes":
            raise ValueError("Unsupported range unit")
        start_str, end_str = byte_range.split("-", 1)
        start = int(start_str) if start_str else 0
        end = int(end_str) if end_str else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start < 0:
            raise HTTPException(status_code=416, detail="Requested range not satisfiable.")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid Range header.") from exc

    content_length = end - start + 1
    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
    }
    return StreamingResponse(
        _iter_file_range(file_path, start, end),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )
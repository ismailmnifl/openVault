from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.database import db


router = APIRouter(prefix="/api/organize", tags=["organize"])


class BulkActionRequest(BaseModel):
    item_ids: list[int] = Field(min_length=1)
    action: Literal["favorite", "unfavorite", "archive", "unarchive", "trash", "restore", "delete_forever"]


class AlbumCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = None
    smart_rule: dict | None = None
    is_protected: bool = False


class AlbumItemsRequest(BaseModel):
    item_ids: list[int] = Field(min_length=1)


class TagItemsRequest(BaseModel):
    item_ids: list[int] = Field(min_length=1)
    tag: str = Field(min_length=1, max_length=60)


@router.post("/bulk")
def bulk_action(payload: BulkActionRequest):
    placeholders = ",".join("?" for _ in payload.item_ids)
    ids = tuple(payload.item_ids)

    if payload.action == "favorite":
        db.execute(f"UPDATE media_items SET is_favorite = 1 WHERE id IN ({placeholders})", ids)
    elif payload.action == "unfavorite":
        db.execute(f"UPDATE media_items SET is_favorite = 0 WHERE id IN ({placeholders})", ids)
    elif payload.action == "archive":
        db.execute(f"UPDATE media_items SET is_archived = 1 WHERE id IN ({placeholders})", ids)
    elif payload.action == "unarchive":
        db.execute(f"UPDATE media_items SET is_archived = 0 WHERE id IN ({placeholders})", ids)
    elif payload.action == "trash":
        db.execute(
            f"UPDATE media_items SET is_trashed = 1, trashed_at = datetime('now') WHERE id IN ({placeholders})",
            ids,
        )
    elif payload.action == "restore":
        db.execute(
            f"UPDATE media_items SET is_trashed = 0, trashed_at = NULL WHERE id IN ({placeholders})",
            ids,
        )
    elif payload.action == "delete_forever":
        rows = db.fetch_all(f"SELECT id, path FROM media_items WHERE id IN ({placeholders})", ids)
        for row in rows:
            p = Path(row["path"])
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        db.execute(f"DELETE FROM media_items WHERE id IN ({placeholders})", ids)

    return {"ok": True, "count": len(payload.item_ids), "action": payload.action}


@router.get("/albums")
def list_albums():
    rows = db.fetch_all(
        """
        SELECT a.*, COUNT(ai.item_id) AS item_count
        FROM albums a
        LEFT JOIN album_items ai ON ai.album_id = a.id
        GROUP BY a.id
        ORDER BY a.created_at DESC
        """
    )
    return {"albums": rows}


@router.post("/albums")
def create_album(payload: AlbumCreateRequest):
    album_id = db.execute(
        "INSERT INTO albums (name, description, smart_rule_json, is_protected) VALUES (?, ?, ?, ?)",
        (
            payload.name.strip(),
            payload.description,
            json.dumps(payload.smart_rule) if payload.smart_rule else None,
            1 if payload.is_protected else 0,
        ),
    )
    return {"id": album_id}


@router.post("/albums/{album_id}/items")
def add_album_items(album_id: int, payload: AlbumItemsRequest):
    album = db.fetch_one("SELECT id FROM albums WHERE id = ?", (album_id,))
    if not album:
        raise HTTPException(status_code=404, detail="Album not found.")
    db.executemany(
        "INSERT OR IGNORE INTO album_items (album_id, item_id) VALUES (?, ?)",
        [(album_id, item_id) for item_id in payload.item_ids],
    )
    return {"added": len(payload.item_ids)}


@router.get("/albums/{album_id}/items")
def get_album_items(album_id: int):
    album = db.fetch_one("SELECT * FROM albums WHERE id = ?", (album_id,))
    if not album:
        raise HTTPException(status_code=404, detail="Album not found.")
    items = db.fetch_all(
        """
        SELECT m.*
        FROM media_items m
        JOIN album_items ai ON ai.item_id = m.id
        WHERE ai.album_id = ? AND m.is_vaulted = 0 AND m.is_trashed = 0
        ORDER BY COALESCE(m.taken_at, m.created_at) DESC
        """,
        (album_id,),
    )
    return {"album": album, "items": items}


@router.post("/tags")
def tag_items(payload: TagItemsRequest):
    tag_name = payload.tag.strip().lower()
    row = db.fetch_one("SELECT id FROM tags WHERE name = ?", (tag_name,))
    tag_id = row["id"] if row else db.execute("INSERT INTO tags (name) VALUES (?)", (tag_name,))
    db.executemany(
        "INSERT OR IGNORE INTO media_tags (item_id, tag_id) VALUES (?, ?)",
        [(item_id, tag_id) for item_id in payload.item_ids],
    )
    return {"tag": tag_name, "tagged": len(payload.item_ids)}


@router.get("/tags")
def list_tags():
    rows = db.fetch_all(
        """
        SELECT t.id, t.name, COUNT(mt.item_id) AS item_count
        FROM tags t
        LEFT JOIN media_tags mt ON mt.tag_id = t.id
        GROUP BY t.id
        ORDER BY item_count DESC, t.name ASC
        """
    )
    return {"tags": rows}


@router.get("/duplicates")
def find_duplicates():
    exact_groups = db.fetch_all(
        """
        SELECT file_hash, COUNT(*) AS cnt, SUM(size_bytes) AS total_bytes
        FROM media_items
        WHERE file_hash IS NOT NULL AND is_trashed = 0 AND is_vaulted = 0
        GROUP BY file_hash
        HAVING cnt > 1
        ORDER BY total_bytes DESC
        LIMIT 100
        """
    )
    exact_results = []
    for grp in exact_groups:
        items = db.fetch_all(
            "SELECT id, filename, path, size_bytes, taken_at FROM media_items WHERE file_hash = ? AND is_trashed = 0",
            (grp["file_hash"],),
        )
        exact_results.append({"file_hash": grp["file_hash"], "items": items})

    perceptual_groups = db.fetch_all(
        """
        SELECT perceptual_hash, COUNT(*) AS cnt
        FROM media_items
        WHERE perceptual_hash IS NOT NULL AND is_trashed = 0 AND is_vaulted = 0
        GROUP BY perceptual_hash
        HAVING cnt > 1
        LIMIT 100
        """
    )
    perceptual_results = []
    for grp in perceptual_groups:
        items = db.fetch_all(
            "SELECT id, filename, path, size_bytes, width, height FROM media_items WHERE perceptual_hash = ? AND is_trashed = 0",
            (grp["perceptual_hash"],),
        )
        perceptual_results.append({"perceptual_hash": grp["perceptual_hash"], "items": items})

    return {"exact_duplicates": exact_results, "similar_images": perceptual_results}


@router.get("/cleanup")
def cleanup_categories():
    screenshots = db.fetch_all(
        """
        SELECT id, filename, size_bytes, width, height, taken_at
        FROM media_items
        WHERE is_trashed = 0 AND is_vaulted = 0 AND media_type = 'photo'
          AND (LOWER(filename) LIKE '%screenshot%' OR LOWER(filename) LIKE '%screen_shot%')
        ORDER BY taken_at DESC LIMIT 200
        """
    )
    low_res = db.fetch_all(
        """
        SELECT id, filename, size_bytes, width, height, taken_at
        FROM media_items
        WHERE is_trashed = 0 AND is_vaulted = 0 AND media_type = 'photo'
          AND width IS NOT NULL AND height IS NOT NULL AND (width < 640 OR height < 480)
        ORDER BY size_bytes ASC LIMIT 200
        """
    )
    large_videos = db.fetch_all(
        """
        SELECT id, filename, size_bytes, duration_sec, taken_at
        FROM media_items
        WHERE is_trashed = 0 AND is_vaulted = 0 AND media_type IN ('video', 'movie', 'series', 'anime')
          AND size_bytes > 262144000
        ORDER BY size_bytes DESC LIMIT 100
        """
    )
    quarantine = db.fetch_all(
        """
        SELECT id, filename, safety_score, safety_status, taken_at
        FROM media_items
        WHERE is_trashed = 0 AND safety_status = 'quarantine'
        ORDER BY safety_score DESC LIMIT 200
        """
    )
    return {
        "screenshots": screenshots,
        "low_res": low_res,
        "large_videos": large_videos,
        "quarantine": quarantine,
    }


@router.get("/places")
def places_map():
    rows = db.fetch_all(
        """
        SELECT id, filename, media_type, gps_lat, gps_lon, taken_at
        FROM media_items
        WHERE gps_lat IS NOT NULL AND gps_lon IS NOT NULL AND is_trashed = 0 AND is_vaulted = 0
        ORDER BY taken_at DESC
        """
    )
    return {"places": rows}


@router.get("/memories")
def memories_on_this_day(month_day: str | None = Query(default=None, pattern=r"^\d{2}-\d{2}$")):
    md = month_day or datetime.now().strftime("%m-%d")
    rows = db.fetch_all(
        """
        SELECT id, filename, media_type, taken_at
        FROM media_items
        WHERE substr(taken_at, 6, 5) = ? AND is_trashed = 0 AND is_vaulted = 0
        ORDER BY taken_at DESC
        """,
        (md,),
    )
    timeline = db.fetch_all(
        """
        SELECT substr(COALESCE(taken_at, created_at), 1, 7) AS ym, COUNT(*) AS count
        FROM media_items
        WHERE is_trashed = 0 AND is_vaulted = 0
        GROUP BY ym
        ORDER BY ym DESC
        """
    )
    return {"month_day": md, "on_this_day": rows, "timeline": timeline}
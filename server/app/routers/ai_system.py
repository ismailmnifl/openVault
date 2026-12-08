from __future__ import annotations

import json
import threading

import psutil
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.ai_pipeline import request_ai_stop, run_ai_pipeline, semantic_search
from app.config import settings
from app.database import db


router = APIRouter(tags=["ai_and_system"])


class AIRunRequest(BaseModel):
    stages: list[int] = Field(default=[1, 2, 3])


class ClusterRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class ClusterMergeRequest(BaseModel):
    source_cluster_id: int
    target_cluster_id: int


class AutomationCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    trigger_type: str
    condition: dict = Field(default_factory=dict)
    action: dict = Field(default_factory=dict)
    enabled: bool = True


class DocumentsConfigRequest(BaseModel):
    destination_dir: str
    subfolder_template: str = "{category}/{year}"


@router.post("/api/ai/run")
def start_ai(payload: AIRunRequest):
    job_id = db.execute(
        "INSERT INTO jobs (job_type, status, message, payload_json) VALUES ('ai', 'pending', 'Queued', ?)",
        (json.dumps({"stages": payload.stages}),),
    )
    t = threading.Thread(target=run_ai_pipeline, args=(job_id, payload.stages), daemon=True)
    t.start()
    return {"job_id": job_id, "status": "pending"}


@router.post("/api/ai/stop/{job_id}")
def stop_ai(job_id: int):
    if not request_ai_stop(job_id):
        raise HTTPException(status_code=404, detail="Active AI job not found.")
    return {"job_id": job_id, "stopping": True}


@router.get("/api/ai/search")
def ai_search(q: str = Query(min_length=1), limit: int = Query(default=50, ge=1, le=200)):
    return {"query": q, "results": semantic_search(q, limit=limit)}


@router.get("/api/ai/people")
def list_people():
    rows = db.fetch_all(
        """
        SELECT fc.id, fc.name, COUNT(f.id) AS face_count, MIN(f.item_id) AS sample_item_id
        FROM face_clusters fc
        LEFT JOIN faces f ON f.cluster_id = fc.id
        GROUP BY fc.id
        HAVING face_count > 0
        ORDER BY face_count DESC
        """
    )
    return {"people": rows}


@router.patch("/api/ai/people/{cluster_id}")
def rename_person(cluster_id: int, payload: ClusterRenameRequest):
    db.execute("UPDATE face_clusters SET name = ? WHERE id = ?", (payload.name.strip(), cluster_id))
    return {"updated": True}


@router.post("/api/ai/people/merge")
def merge_people(payload: ClusterMergeRequest):
    if payload.source_cluster_id == payload.target_cluster_id:
        raise HTTPException(status_code=400, detail="Source and target clusters must differ.")
    db.execute(
        "UPDATE faces SET cluster_id = ? WHERE cluster_id = ?",
        (payload.target_cluster_id, payload.source_cluster_id),
    )
    db.execute("DELETE FROM face_clusters WHERE id = ?", (payload.source_cluster_id,))
    return {"merged": True}


@router.delete("/api/ai/people/{cluster_id}")
def delete_person(cluster_id: int):
    db.execute("UPDATE faces SET cluster_id = NULL WHERE cluster_id = ?", (cluster_id,))
    db.execute("DELETE FROM face_clusters WHERE id = ?", (cluster_id,))
    return {"deleted": True}


@router.get("/api/system/observability")
def observability():
    counts = db.fetch_all(
        """
        SELECT media_type, COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS total_bytes
        FROM media_items
        WHERE is_trashed = 0 AND is_vaulted = 0
        GROUP BY media_type
        """
    )
    vaulted = db.fetch_one("SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS total_bytes FROM media_items WHERE is_vaulted = 1")
    trashed = db.fetch_one("SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS total_bytes FROM media_items WHERE is_trashed = 1")
    jobs = db.fetch_all("SELECT * FROM jobs ORDER BY id DESC LIMIT 15")
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(settings.data_dir))
    return {
        "counts": counts,
        "vaulted": vaulted,
        "trashed": trashed,
        "jobs": jobs,
        "system": {
            "cpu_percent": psutil.cpu_percent(interval=0.1),
            "memory_percent": mem.percent,
            "disk_free_gb": round(disk.free / (1024**3), 2),
        },
    }


@router.get("/api/system/automation")
def list_automations():
    return {"rules": db.fetch_all("SELECT * FROM automation_rules ORDER BY id DESC")}


@router.post("/api/system/automation")
def create_automation(payload: AutomationCreateRequest):
    rid = db.execute(
        """
        INSERT INTO automation_rules (name, trigger_type, condition_json, action_json, enabled)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            payload.name.strip(),
            payload.trigger_type,
            json.dumps(payload.condition),
            json.dumps(payload.action),
            1 if payload.enabled else 0,
        ),
    )
    return {"id": rid}


@router.delete("/api/system/automation/{rule_id}")
def delete_automation(rule_id: int):
    db.execute("DELETE FROM automation_rules WHERE id = ?", (rule_id,))
    return {"deleted": True}


@router.get("/api/system/documents-config")
def get_documents_config():
    row = db.fetch_one("SELECT * FROM documents_config WHERE id = 1")
    return row or {"destination_dir": str(settings.data_dir / "documents"), "subfolder_template": "{category}/{year}"}


@router.post("/api/system/documents-config")
def set_documents_config(payload: DocumentsConfigRequest):
    db.execute(
        """
        INSERT INTO documents_config (id, destination_dir, subfolder_template, updated_at)
        VALUES (1, ?, ?, datetime('now'))
        ON CONFLICT(id) DO UPDATE SET
            destination_dir = excluded.destination_dir,
            subfolder_template = excluded.subfolder_template,
            updated_at = datetime('now')
        """,
        (payload.destination_dir, payload.subfolder_template),
    )
    return {"saved": True}


@router.get("/api/system/export")
def export_library_metadata():
    folders = db.fetch_all("SELECT * FROM watched_folders")
    items = db.fetch_all("SELECT id, folder_id, filename, media_type, file_hash, size_bytes, taken_at, title FROM media_items WHERE is_vaulted = 0")
    albums = db.fetch_all("SELECT * FROM albums")
    return {"folders": folders, "items": items, "albums": albums}
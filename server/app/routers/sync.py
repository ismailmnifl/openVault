from __future__ import annotations

import base64
import io
import json
import secrets
import shutil
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import qrcode
import xxhash
from fastapi import APIRouter, HTTPException, Header, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.database import db
from app.security import check_rate_limit, hash_secret, safe_filename, verify_secret


router = APIRouter(tags=["sync"])


class PairDeviceRequest(BaseModel):
    device_name: str = Field(min_length=1, max_length=100)
    folder_label: str = Field(default="Camera Roll", max_length=100)
    pairing_key: str = Field(min_length=8)


class UploadInitRequest(BaseModel):
    device_id: int | None = None
    filename: str
    target_folder: str = "Camera Roll"
    total_bytes: int = Field(gt=0)
    expected_hash: str | None = None
    companion_filename: str | None = None


class VerifyBackedUpRequest(BaseModel):
    hashes: list[str] = Field(min_length=1, max_length=1000)


class ShareCreateRequest(BaseModel):
    item_id: int | None = None
    album_id: int | None = None
    password: str | None = None
    expires_hours: int | None = Field(default=72, ge=1, le=8760)
    allow_upload: bool = False


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _get_tailscale_url() -> str | None:
    if not shutil.which("tailscale"):
        return None
    try:
        res = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5)
        if res.returncode == 0 and res.stdout:
            data = json.loads(res.stdout)
            dns = (data.get("Self") or {}).get("DNSName", "").rstrip(".")
            if dns:
                return f"https://{dns}"
    except Exception:
        pass
    return None


@router.get("/api/sync/pairing-qr")
def get_pairing_qr():
    lan_url = f"http://{_get_lan_ip()}:{settings.port}"
    ts_url = _get_tailscale_url()
    pairing_key = secrets.token_urlsafe(16)
    payload = {
        "app": "openVault",
        "url": ts_url or lan_url,
        "lan_url": lan_url,
        "api_key": settings.api_key,
        "folder": "Camera Roll",
        "pairing_key": pairing_key,
    }
    qr = qrcode.make(json.dumps(payload))
    buf = io.BytesIO()
    qr.save(buf, format="PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return {"pairing": payload, "qr_png_base64": f"data:image/png;base64,{qr_b64}"}


@router.post("/api/sync/pair")
def pair_device(payload: PairDeviceRequest):
    device_id = db.execute(
        """
        INSERT INTO paired_devices (device_name, folder_label, pairing_key_hash, last_seen_at)
        VALUES (?, ?, ?, datetime('now'))
        """,
        (payload.device_name.strip(), payload.folder_label.strip(), hash_secret(payload.pairing_key)),
    )
    return {"device_id": device_id, "paired": True}


@router.get("/api/sync/devices")
def list_devices():
    rows = db.fetch_all("SELECT id, device_name, folder_label, last_seen_at, created_at FROM paired_devices")
    return {"devices": rows}


@router.post("/api/sync/upload/init")
def init_upload(payload: UploadInitRequest):
    session_id = secrets.token_urlsafe(24)
    clean_name = safe_filename(payload.filename)
    temp_path = settings.uploads_tmp_dir / f"{session_id}_{clean_name}.part"
    temp_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path.touch()

    db.execute(
        """
        INSERT INTO upload_sessions (id, device_id, filename, target_folder, total_bytes, expected_hash, companion_filename, temp_path)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            payload.device_id,
            clean_name,
            safe_filename(payload.target_folder),
            payload.total_bytes,
            payload.expected_hash,
            payload.companion_filename,
            str(temp_path),
        ),
    )
    return {"session_id": session_id, "uploaded_bytes": 0}


@router.put("/api/sync/upload/{session_id}/chunk")
async def upload_chunk(session_id: str, request: Request, offset: int = 0):
    session = db.fetch_one("SELECT * FROM upload_sessions WHERE id = ?", (session_id,))
    if not session or session["status"] != "active":
        raise HTTPException(status_code=404, detail="Active upload session not found.")

    body = await request.body()
    temp_path = Path(session["temp_path"])
    with open(temp_path, "r+b") as f:
        f.seek(offset)
        f.write(body)

    new_uploaded = max(session["uploaded_bytes"], offset + len(body))
    db.execute(
        "UPDATE upload_sessions SET uploaded_bytes = ?, updated_at = datetime('now') WHERE id = ?",
        (new_uploaded, session_id),
    )
    return {"session_id": session_id, "uploaded_bytes": new_uploaded}


@router.post("/api/sync/upload/{session_id}/complete")
def complete_upload(session_id: str):
    session = db.fetch_one("SELECT * FROM upload_sessions WHERE id = ?", (session_id,))
    if not session:
        raise HTTPException(status_code=404, detail="Upload session not found.")

    temp_path = Path(session["temp_path"])
    if not temp_path.exists():
        raise HTTPException(status_code=404, detail="Upload temp file missing.")

    h = xxhash.xxh64()
    with open(temp_path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    actual_hash = h.hexdigest()

    if session["expected_hash"] and actual_hash != session["expected_hash"]:
        raise HTTPException(status_code=409, detail="Hash mismatch on uploaded file.")

    dest_dir = settings.data_dir / "uploads" / session["target_folder"]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / session["filename"]
    if dest_path.exists():
        dest_path = dest_dir / f"{actual_hash[:8]}_{session['filename']}"
    shutil.move(str(temp_path), str(dest_path))

    db.execute("UPDATE upload_sessions SET status = 'completed', updated_at = datetime('now') WHERE id = ?", (session_id,))
    db.execute(
        "INSERT INTO synced_names_history (device_id, original_name, current_name, file_hash) VALUES (?, ?, ?, ?)",
        (session["device_id"], session["filename"], dest_path.name, actual_hash),
    )
    return {"completed": True, "path": str(dest_path), "file_hash": actual_hash}


@router.post("/api/sync/verify-backed-up")
def verify_backed_up(payload: VerifyBackedUpRequest):
    placeholders = ",".join("?" for _ in payload.hashes)
    rows = db.fetch_all(
        f"SELECT file_hash, path FROM media_items WHERE file_hash IN ({placeholders}) AND is_trashed = 0",
        tuple(payload.hashes),
    )
    verified = [r["file_hash"] for r in rows if Path(r["path"]).exists()]
    return {"verified_hashes": list(set(verified))}


@router.post("/api/sync/share")
def create_share_link(payload: ShareCreateRequest):
    if not payload.item_id and not payload.album_id and not payload.allow_upload:
        raise HTTPException(status_code=400, detail="Specify item_id, album_id, or allow_upload.")
    token = secrets.token_urlsafe(18)
    exp = (datetime.now(timezone.utc) + timedelta(hours=payload.expires_hours)).isoformat() if payload.expires_hours else None
    pw_hash = hash_secret(payload.password) if payload.password else None
    db.execute(
        """
        INSERT INTO share_links (token, item_id, album_id, password_hash, expires_at, allow_upload)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (token, payload.item_id, payload.album_id, pw_hash, exp, 1 if payload.allow_upload else 0),
    )
    return {"token": token, "expires_at": exp}


@router.get("/api/sync/share")
def list_share_links():
    rows = db.fetch_all("SELECT token, item_id, album_id, expires_at, allow_upload, created_at FROM share_links ORDER BY created_at DESC")
    return {"links": rows}


@router.delete("/api/sync/share/{token}")
def revoke_share_link(token: str):
    db.execute("DELETE FROM share_links WHERE token = ?", (token,))
    return {"revoked": True}


@router.get("/api/share/public/{token}")
def public_share_view(token: str, request: Request, password: str | None = None):
    client_ip = request.client.host if request.client else "local"
    check_rate_limit(f"share:{client_ip}", max_requests=20, window_sec=60)

    link = db.fetch_one("SELECT * FROM share_links WHERE token = ?", (token,))
    if not link:
        raise HTTPException(status_code=404, detail="Share link not found.")
    if link["expires_at"] and datetime.now(timezone.utc) >= datetime.fromisoformat(link["expires_at"]):
        raise HTTPException(status_code=410, detail="Share link has expired.")
    if link["password_hash"]:
        if not password or not verify_secret(link["password_hash"], password):
            raise HTTPException(status_code=401, detail="Password required or incorrect.")

    item = None
    if link["item_id"]:
        item = db.fetch_one("SELECT id, filename, media_type, size_bytes FROM media_items WHERE id = ?", (link["item_id"],))
    return {"token": token, "item": item, "allow_upload": bool(link["allow_upload"])}


@router.get("/api/share/public/{token}/download")
def public_share_download(token: str, password: str | None = None):
    link = db.fetch_one("SELECT * FROM share_links WHERE token = ?", (token,))
    if not link or not link["item_id"]:
        raise HTTPException(status_code=404, detail="Shared item not found.")
    if link["expires_at"] and datetime.now(timezone.utc) >= datetime.fromisoformat(link["expires_at"]):
        raise HTTPException(status_code=410, detail="Share link expired.")
    if link["password_hash"] and (not password or not verify_secret(link["password_hash"], password)):
        raise HTTPException(status_code=401, detail="Invalid password.")

    item = db.fetch_one("SELECT path, filename, mime_type FROM media_items WHERE id = ?", (link["item_id"],))
    if not item or not Path(item["path"]).exists():
        raise HTTPException(status_code=404, detail="File missing.")
    return FileResponse(item["path"], filename=item["filename"], media_type=item["mime_type"] or "application/octet-stream")
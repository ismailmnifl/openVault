from __future__ import annotations

import io
import mimetypes
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.database import db
from app.security import (
    check_rate_limit,
    decrypt_file_bytes,
    decrypt_file_in_place,
    derive_fernet_key,
    encrypt_file_in_place,
    generate_salt,
    hash_secret,
    set_windows_hidden,
    verify_secret,
)


router = APIRouter(prefix="/api/vault", tags=["vault"])

# Ephemeral in-memory key cache keyed by active vault session token
_session_keys: dict[str, bytes] = {}


class VaultSetupRequest(BaseModel):
    pin: str = Field(min_length=4, max_length=8, pattern=r"^\d{4,8}$")
    decoy_pin: str | None = Field(default=None, min_length=4, max_length=8, pattern=r"^\d{4,8}$")
    encryption_enabled: bool = False


class VaultUnlockRequest(BaseModel):
    pin: str = Field(min_length=4, max_length=8, pattern=r"^\d{4,8}$")


class VaultRecoverRequest(BaseModel):
    recovery_key: str
    new_pin: str = Field(min_length=4, max_length=8, pattern=r"^\d{4,8}$")


class VaultItemsRequest(BaseModel):
    item_ids: list[int] = Field(min_length=1)


def _require_vault_session(vault_token: str | None) -> dict:
    if not vault_token:
        raise HTTPException(status_code=401, detail="Vault session token required.")
    session = db.fetch_one("SELECT * FROM vault_sessions WHERE token = ?", (vault_token,))
    if not session:
        _session_keys.pop(vault_token, None)
        raise HTTPException(status_code=401, detail="Invalid vault session.")

    now = datetime.now(timezone.utc)
    expires_at = datetime.fromisoformat(session["expires_at"])
    if now >= expires_at:
        db.execute("DELETE FROM vault_sessions WHERE token = ?", (vault_token,))
        _session_keys.pop(vault_token, None)
        raise HTTPException(status_code=401, detail="Vault session expired.")

    # Sliding expiry renewal
    new_exp = (now + timedelta(seconds=settings.vault_session_ttl_sec)).isoformat()
    db.execute("UPDATE vault_sessions SET expires_at = ? WHERE token = ?", (new_exp, vault_token))
    return session


@router.get("/status")
def vault_status():
    cfg = db.fetch_one("SELECT id, encryption_enabled, updated_at FROM vault_config WHERE id = 1")
    return {
        "configured": cfg is not None,
        "encryption_enabled": bool(cfg["encryption_enabled"]) if cfg else False,
    }


@router.post("/setup")
def setup_vault(payload: VaultSetupRequest):
    existing = db.fetch_one("SELECT id FROM vault_config WHERE id = 1")
    if existing:
        raise HTTPException(status_code=409, detail="Vault is already configured.")
    if payload.decoy_pin and payload.decoy_pin == payload.pin:
        raise HTTPException(status_code=400, detail="Decoy PIN must differ from primary PIN.")

    recovery_key = f"OV-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
    salt = generate_salt()

    db.execute(
        """
        INSERT INTO vault_config (id, pin_hash, decoy_pin_hash, recovery_key_hash, encryption_enabled, salt)
        VALUES (1, ?, ?, ?, ?, ?)
        """,
        (
            hash_secret(payload.pin),
            hash_secret(payload.decoy_pin) if payload.decoy_pin else None,
            hash_secret(recovery_key),
            1 if payload.encryption_enabled else 0,
            salt,
        ),
    )
    return {
        "configured": True,
        "recovery_key": recovery_key,
        "message": "Save this recovery key securely. It will not be shown again.",
    }


@router.post("/unlock")
def unlock_vault(payload: VaultUnlockRequest, request: Request):
    client_ip = request.client.host if request.client else "local"
    check_rate_limit(f"vault_unlock:{client_ip}", max_requests=10, window_sec=60)

    cfg = db.fetch_one("SELECT * FROM vault_config WHERE id = 1")
    if not cfg:
        raise HTTPException(status_code=400, detail="Vault is not configured yet.")

    is_decoy = False
    if verify_secret(cfg["pin_hash"], payload.pin):
        is_decoy = False
    elif cfg["decoy_pin_hash"] and verify_secret(cfg["decoy_pin_hash"], payload.pin):
        is_decoy = True
    else:
        raise HTTPException(status_code=401, detail="Incorrect PIN.")

    token = secrets.token_urlsafe(32)
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=settings.vault_session_ttl_sec)).isoformat()
    db.execute(
        "INSERT INTO vault_sessions (token, is_decoy, expires_at) VALUES (?, ?, ?)",
        (token, 1 if is_decoy else 0, expires_at),
    )

    if not is_decoy and cfg["encryption_enabled"]:
        _session_keys[token] = derive_fernet_key(payload.pin, cfg["salt"])

    return {"vault_token": token, "is_decoy": is_decoy, "expires_at": expires_at}


@router.post("/lock")
def lock_vault(x_vault_token: str | None = Header(default=None)):
    if x_vault_token:
        db.execute("DELETE FROM vault_sessions WHERE token = ?", (x_vault_token,))
        _session_keys.pop(x_vault_token, None)
    return {"locked": True}


@router.post("/recover")
def recover_vault(payload: VaultRecoverRequest, request: Request):
    client_ip = request.client.host if request.client else "local"
    check_rate_limit(f"vault_recover:{client_ip}", max_requests=5, window_sec=300)

    cfg = db.fetch_one("SELECT * FROM vault_config WHERE id = 1")
    if not cfg:
        raise HTTPException(status_code=400, detail="Vault is not configured.")
    if not verify_secret(cfg["recovery_key_hash"], payload.recovery_key.strip()):
        raise HTTPException(status_code=401, detail="Invalid recovery key.")

    db.execute(
        "UPDATE vault_config SET pin_hash = ?, updated_at = datetime('now') WHERE id = 1",
        (hash_secret(payload.new_pin),),
    )
    db.execute("DELETE FROM vault_sessions")
    _session_keys.clear()
    return {"recovered": True}


@router.get("/items")
def list_vault_items(x_vault_token: str | None = Header(default=None)):
    session = _require_vault_session(x_vault_token)
    if session["is_decoy"]:
        return {"items": [], "is_decoy": True}

    rows = db.fetch_all(
        """
        SELECT id, filename, media_type, mime_type, size_bytes, width, height,
               duration_sec, taken_at, vault_encrypted, safety_status
        FROM media_items
        WHERE is_vaulted = 1 AND is_trashed = 0
        ORDER BY COALESCE(taken_at, created_at) DESC
        """
    )
    return {"items": rows, "is_decoy": False}


@router.post("/hide")
def hide_items(payload: VaultItemsRequest, x_vault_token: str | None = Header(default=None)):
    session = _require_vault_session(x_vault_token)
    if session["is_decoy"]:
        raise HTTPException(status_code=403, detail="Action not allowed in decoy mode.")

    cfg = db.fetch_one("SELECT encryption_enabled FROM vault_config WHERE id = 1")
    should_encrypt = bool(cfg and cfg["encryption_enabled"])
    fernet_key = _session_keys.get(x_vault_token or "")
    if should_encrypt and not fernet_key:
        raise HTTPException(status_code=401, detail="Encryption key unavailable; unlock vault again.")

    hidden_count = 0
    for item_id in payload.item_ids:
        item = db.fetch_one("SELECT * FROM media_items WHERE id = ?", (item_id,))
        if not item or item["is_vaulted"]:
            continue

        src = Path(item["path"])
        if not src.exists():
            continue

        dest = settings.vault_store_dir / f"{item_id}_{src.name}"
        shutil.move(str(src), str(dest))
        set_windows_hidden(dest, hidden=True)

        encrypted_flag = 0
        if should_encrypt and fernet_key:
            encrypt_file_in_place(dest, fernet_key)
            encrypted_flag = 1

        db.execute(
            """
            UPDATE media_items
            SET is_vaulted = 1, original_path = ?, path = ?, vault_encrypted = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (str(src), str(dest), encrypted_flag, item_id),
        )
        hidden_count += 1

    return {"hidden": hidden_count}


@router.post("/reveal")
def reveal_items(payload: VaultItemsRequest, x_vault_token: str | None = Header(default=None)):
    session = _require_vault_session(x_vault_token)
    if session["is_decoy"]:
        raise HTTPException(status_code=403, detail="Action not allowed in decoy mode.")

    fernet_key = _session_keys.get(x_vault_token or "")
    revealed_count = 0

    for item_id in payload.item_ids:
        item = db.fetch_one("SELECT * FROM media_items WHERE id = ? AND is_vaulted = 1", (item_id,))
        if not item:
            continue

        src = Path(item["path"])
        if not src.exists():
            continue

        if item["vault_encrypted"]:
            if not fernet_key:
                raise HTTPException(status_code=401, detail="Vault decryption key required.")
            decrypt_file_in_place(src, fernet_key)
        else:
            set_windows_hidden(src, hidden=False)

        dest = Path(item["original_path"]) if item["original_path"] else (settings.data_dir / item["filename"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))

        db.execute(
            """
            UPDATE media_items
            SET is_vaulted = 0, path = ?, original_path = NULL, vault_encrypted = 0, updated_at = datetime('now')
            WHERE id = ?
            """,
            (str(dest), item_id),
        )
        revealed_count += 1

    return {"revealed": revealed_count}


@router.get("/items/{item_id}/stream")
def stream_vault_item(item_id: int, x_vault_token: str | None = Header(default=None)):
    session = _require_vault_session(x_vault_token)
    if session["is_decoy"]:
        raise HTTPException(status_code=404, detail="Item not found.")

    item = db.fetch_one("SELECT * FROM media_items WHERE id = ? AND is_vaulted = 1", (item_id,))
    if not item:
        raise HTTPException(status_code=404, detail="Vault item not found.")

    file_path = Path(item["path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Vault file missing.")

    mime = item["mime_type"] or mimetypes.guess_type(item["filename"])[0] or "application/octet-stream"
    if item["vault_encrypted"]:
        fernet_key = _session_keys.get(x_vault_token or "")
        if not fernet_key:
            raise HTTPException(status_code=401, detail="Vault decryption key unavailable.")
        raw_bytes = decrypt_file_bytes(file_path, fernet_key)
        return StreamingResponse(
            io.BytesIO(raw_bytes),
            media_type=mime,
            headers={"Cache-Control": "private, no-store"},
        )

    return FileResponse(file_path, media_type=mime, headers={"Cache-Control": "private, no-store"})
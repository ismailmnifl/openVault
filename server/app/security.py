from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import re
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Iterable

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from fastapi import HTTPException, Request, status

from app.config import settings


_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
FILE_ATTRIBUTE_HIDDEN = 0x02
FILE_ATTRIBUTE_SYSTEM = 0x04
FILE_ATTRIBUTE_NORMAL = 0x80


def is_loopback(request: Request) -> bool:
    client = request.client
    if not client:
        return False
    return client.host in LOOPBACK_HOSTS


def extract_api_key(request: Request) -> str | None:
    header_key = request.headers.get("X-API-Key")
    if header_key:
        return header_key.strip()
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    query_key = request.query_params.get("api_key")
    if query_key:
        return query_key.strip()
    return None


def verify_api_key(request: Request) -> None:
    if is_loopback(request):
        return
    provided = extract_api_key(request)
    if not provided or not secrets.compare_digest(provided, settings.api_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key for remote request.",
        )


def check_rate_limit(key: str, max_requests: int | None = None, window_sec: int | None = None) -> None:
    limit = max_requests or settings.rate_limit_max_requests
    window = window_sec or settings.rate_limit_window_sec
    now = time.monotonic()
    bucket = _rate_buckets[key]
    while bucket and (now - bucket[0]) > window:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait and try again.",
        )
    bucket.append(now)


def hash_secret(secret: str) -> str:
    return _ph.hash(secret)


def verify_secret(secret_hash: str, candidate: str) -> bool:
    try:
        return _ph.verify(secret_hash, candidate)
    except VerifyMismatchError:
        return False


def generate_salt() -> str:
    return base64.urlsafe_b64encode(os.urandom(16)).decode("ascii")


def derive_fernet_key(pin: str, salt_b64: str) -> bytes:
    salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=310_000,
    )
    return base64.urlsafe_b64encode(kdf.derive(pin.encode("utf-8")))


def set_windows_hidden(path: Path, hidden: bool = True) -> None:
    if os.name != "nt" or not path.exists():
        return
    kernel32 = ctypes.windll.kernel32
    path_str = str(path)
    attrs = kernel32.GetFileAttributesW(path_str)
    if attrs == -1:
        return
    if hidden:
        new_attrs = attrs | FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
    else:
        new_attrs = (attrs & ~(FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM)) or FILE_ATTRIBUTE_NORMAL
    kernel32.SetFileAttributesW(path_str, new_attrs)


def encrypt_file_in_place(path: Path, fernet_key: bytes) -> None:
    set_windows_hidden(path, hidden=False)
    f = Fernet(fernet_key)
    data = path.read_bytes()
    encrypted = f.encrypt(data)
    path.write_bytes(encrypted)
    set_windows_hidden(path, hidden=True)


def decrypt_file_bytes(path: Path, fernet_key: bytes) -> bytes:
    f = Fernet(fernet_key)
    return f.decrypt(path.read_bytes())


def decrypt_file_in_place(path: Path, fernet_key: bytes) -> None:
    set_windows_hidden(path, hidden=False)
    decrypted = decrypt_file_bytes(path, fernet_key)
    path.write_bytes(decrypted)


def sanitize_path(raw_path: str, allowed_roots: Iterable[Path] | None = None) -> Path:
    if not raw_path or "\x00" in raw_path:
        raise HTTPException(status_code=400, detail="Invalid path.")
    try:
        resolved = Path(raw_path).expanduser().resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid path: {exc}") from exc

    if allowed_roots is not None:
        roots = [r.resolve() for r in allowed_roots]
        if not any(resolved == root or root in resolved.parents for root in roots):
            raise HTTPException(status_code=403, detail="Access to path is outside allowed roots.")
    return resolved


def safe_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip()
    if not cleaned or cleaned in {".", ".."}:
        return f"file_{hashlib.sha256(name.encode('utf-8')).hexdigest()[:8]}"
    return cleaned
from __future__ import annotations

import secrets
import shutil
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent.parent
SERVER_DIR = BASE_DIR / "server"


def _load_or_create_api_key(data_dir: Path) -> str:
    data_dir.mkdir(parents=True, exist_ok=True)
    key_file = data_dir / ".api_key"
    if key_file.exists():
        existing = key_file.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    new_key = secrets.token_urlsafe(32)
    key_file.write_text(new_key, encoding="utf-8")
    return new_key


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OPENVAULT_",
        env_file=str(BASE_DIR / ".env"),
        extra="ignore",
    )

    app_name: str = "openVault"
    version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8420

    data_dir: Path = BASE_DIR / "data"
    logs_dir: Path = BASE_DIR / "logs"
    static_dir: Path = SERVER_DIR / "static"

    vault_session_ttl_sec: int = 1800
    rate_limit_window_sec: int = 60
    rate_limit_max_requests: int = 30
    upload_chunk_size_bytes: int = 4 * 1024 * 1024  # 4 MB

    api_key: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "openvault.db"

    @property
    def vault_store_dir(self) -> Path:
        return self.data_dir / "vault_store"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def thumbs_dir(self) -> Path:
        return self.cache_dir / "thumbs"

    @property
    def transcodes_dir(self) -> Path:
        return self.cache_dir / "transcodes"

    @property
    def uploads_tmp_dir(self) -> Path:
        return self.cache_dir / "uploads_tmp"

    @property
    def log_file(self) -> Path:
        return self.logs_dir / "openvault.log"

    @property
    def ffmpeg_path(self) -> str | None:
        local_bin = SERVER_DIR / "bin" / "ffmpeg.exe"
        if local_bin.exists():
            return str(local_bin)
        return shutil.which("ffmpeg")

    @property
    def ffprobe_path(self) -> str | None:
        local_bin = SERVER_DIR / "bin" / "ffprobe.exe"
        if local_bin.exists():
            return str(local_bin)
        return shutil.which("ffprobe")

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.logs_dir,
            self.static_dir,
            self.vault_store_dir,
            self.cache_dir,
            self.thumbs_dir,
            self.transcodes_dir,
            self.uploads_tmp_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

        if not self.api_key:
            self.api_key = _load_or_create_api_key(self.data_dir)


settings = Settings()
settings.ensure_directories()
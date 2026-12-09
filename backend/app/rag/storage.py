import hashlib
from pathlib import Path
from typing import Protocol
import uuid

from app.core.config import get_settings


class BlobStorage(Protocol):
    def save(self, *, kb_id: str, filename: str, content: bytes) -> tuple[str, str]: ...
    def load(self, storage_key: str) -> bytes: ...
    def delete(self, storage_key: str) -> bool: ...
    def exists(self, storage_key: str) -> bool: ...


class LocalBlobStorage:
    """Path-traversal-safe local blob storage with SHA-256 content addressing."""

    def __init__(self, base_dir: str | None = None):
        configured = base_dir or get_settings().RAG_STORAGE_LOCAL_PATH
        self.base_path = Path(configured).resolve()
        self.base_path.mkdir(parents=True, exist_ok=True)

    def _resolve_key(self, storage_key: str) -> Path:
        clean = storage_key.lstrip("/").replace("..", "")
        target = (self.base_path / clean).resolve()
        if not target.is_relative_to(self.base_path):
            raise ValueError(f"Illegal storage key path traversal attempt: {storage_key}")
        return target

    def save(self, *, kb_id: str, filename: str, content: bytes) -> tuple[str, str]:
        sha256 = hashlib.sha256(content).hexdigest()
        suffix = Path(filename).suffix.lower()
        safe_kb = "".join(c for c in kb_id if c.isalnum() or c in ("_", "-")) or "kb"
        key = f"{safe_kb}/{uuid.uuid4().hex}_{sha256[:12]}{suffix}"
        dest = self._resolve_key(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return key, sha256

    def load(self, storage_key: str) -> bytes:
        target = self._resolve_key(storage_key)
        if not target.is_file():
            raise FileNotFoundError(f"Blob not found: {storage_key}")
        return target.read_bytes()

    def delete(self, storage_key: str) -> bool:
        try:
            target = self._resolve_key(storage_key)
        except ValueError:
            return False
        if target.is_file():
            target.unlink()
            return True
        return False

    def exists(self, storage_key: str) -> bool:
        try:
            return self._resolve_key(storage_key).is_file()
        except ValueError:
            return False

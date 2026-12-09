from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
from pathlib import Path
import threading
import time
import zipfile
import io
from typing import Protocol

import httpx

from app.core.config import get_settings

ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".docx", ".xlsx", ".xls", ".md", ".markdown", ".mdx", ".txt", ".html", ".htm", ".csv"}
)
_ARCHIVE_BACKED_EXTENSIONS: frozenset[str] = frozenset({".docx", ".xlsx"})
_EICAR_SIGNATURE = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
_MAX_ZIP_MEMBERS = 2000
_MAX_ZIP_UNCOMPRESSED_BYTES = 128 * 1024 * 1024  # 128 MB archive expansion cap


@dataclass
class ScanVerdict:
    status: str  # clean | infected | skipped | error
    threat_name: str | None = None
    scanner: str = "noop"
    cached: bool = False
    detail: str = ""


class FileScanner(Protocol):
    def scan_bytes(self, *, filename: str, sha256: str, content: bytes) -> ScanVerdict: ...


class _VerdictCache:
    """24-hour thread-safe clean-verdict cache keyed by SHA-256."""

    def __init__(self, ttl_seconds: int = 86400, max_entries: int = 1024):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._items: OrderedDict[str, tuple[float, ScanVerdict]] = OrderedDict()

    def get(self, sha256: str) -> ScanVerdict | None:
        now = time.monotonic()
        with self._lock:
            entry = self._items.get(sha256)
            if entry is None:
                return None
            exp, verdict = entry
            if exp < now:
                self._items.pop(sha256, None)
                return None
            self._items.move_to_end(sha256)
            return ScanVerdict(
                status=verdict.status,
                threat_name=verdict.threat_name,
                scanner=verdict.scanner,
                cached=True,
                detail=verdict.detail,
            )

    def put(self, sha256: str, verdict: ScanVerdict) -> None:
        if verdict.status != "clean":
            return
        exp = time.monotonic() + self.ttl_seconds
        with self._lock:
            self._items[sha256] = (exp, verdict)
            self._items.move_to_end(sha256)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)


_SCAN_CACHE = _VerdictCache()


class DefaultFileScanner:
    """EICAR + optional HTTP malware admission scanner adapted from Dify core/file_scan."""

    def scan_bytes(self, *, filename: str, sha256: str, content: bytes) -> ScanVerdict:
        settings = get_settings()
        if not settings.ENABLE_FILE_SCAN:
            return ScanVerdict(status="skipped", scanner="disabled", detail="ENABLE_FILE_SCAN=false")

        cached = _SCAN_CACHE.get(sha256)
        if cached is not None:
            return cached

        if _EICAR_SIGNATURE in content:
            return ScanVerdict(
                status="infected",
                threat_name="EICAR-Test-Signature",
                scanner="pact-eicar",
                detail=f"Blocked malware test signature in '{filename}'.",
            )

        if settings.FILE_SCAN_API_URL.strip():
            headers = {}
            if settings.FILE_SCAN_API_KEY.strip():
                headers["Authorization"] = f"Bearer {settings.FILE_SCAN_API_KEY.strip()}"
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    settings.FILE_SCAN_API_URL.strip(),
                    headers=headers,
                    files={"file": (filename, content)},
                )
                resp.raise_for_status()
                body = resp.json()
            if body.get("infected") or body.get("status") == "infected":
                return ScanVerdict(
                    status="infected",
                    threat_name=str(body.get("threat") or "malware"),
                    scanner=settings.FILE_SCAN_PROVIDER or "external",
                    detail=str(body.get("detail") or "External scanner flagged uploaded file."),
                )

        verdict = ScanVerdict(status="clean", scanner=settings.FILE_SCAN_PROVIDER or "pact-eicar", detail="Clean")
        _SCAN_CACHE.put(sha256, verdict)
        return verdict


@dataclass
class AdmissionResult:
    accepted: bool
    filename: str
    extension: str
    byte_size: int
    sha256: str
    scan_verdict: ScanVerdict
    warnings: list[str] = field(default_factory=list)


def validate_and_admit_file(
    *,
    filename: str,
    content: bytes,
    scanner: FileScanner | None = None,
) -> AdmissionResult:
    """Enforce extension allowlist, size/archive bounds, SHA-256, and malware admission scan."""
    clean_name = Path(filename or "").name
    if not clean_name:
        raise ValueError("Uploaded filename is empty.")

    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Unsupported file type '{ext}'. Allowed extensions: {', '.join(sorted(ALLOWED_EXTENSIONS))}."
        )

    settings = get_settings()
    max_bytes = max(1, int(settings.RAG_MAX_UPLOAD_MB)) * 1024 * 1024
    byte_size = len(content or b"")
    if byte_size == 0:
        raise ValueError(f"Uploaded file '{clean_name}' is empty.")
    if byte_size > max_bytes:
        raise ValueError(f"Uploaded file '{clean_name}' exceeds {settings.RAG_MAX_UPLOAD_MB} MB limit.")

    # Zip-bomb / archive depth bounds for OOXML (.docx / .xlsx)
    if ext in _ARCHIVE_BACKED_EXTENSIONS:
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                infos = zf.infolist()
                if len(infos) > _MAX_ZIP_MEMBERS:
                    raise ValueError(f"Archive '{clean_name}' exceeds maximum member count ({_MAX_ZIP_MEMBERS}).")
                total_uncompressed = sum(i.file_size for i in infos)
                if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise ValueError(f"Archive '{clean_name}' exceeds uncompressed safety limit.")
        except zipfile.BadZipFile as exc:
            raise ValueError(f"File '{clean_name}' is not a valid {ext} archive.") from exc

    sha256 = hashlib.sha256(content).hexdigest()
    active_scanner = scanner or DefaultFileScanner()
    verdict = active_scanner.scan_bytes(filename=clean_name, sha256=sha256, content=content)
    if verdict.status == "infected":
        raise ValueError(
            f"Admission blocked by file scanner ({verdict.threat_name or 'infected'}): {verdict.detail}"
        )

    return AdmissionResult(
        accepted=True,
        filename=clean_name,
        extension=ext,
        byte_size=byte_size,
        sha256=sha256,
        scan_verdict=verdict,
    )

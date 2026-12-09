from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

import chardet


class FileEncoding(NamedTuple):
    encoding: str
    confidence: float
    language: str


def detect_file_encodings(file_path: str, timeout: int = 5) -> list[FileEncoding]:
    _ = timeout
    rawdata = Path(file_path).read_bytes()
    results = chardet.detect_all(rawdata)
    if all(res["encoding"] is None for res in results):
        return [FileEncoding("utf-8", 1.0, "")]
    return [
        FileEncoding(
            encoding=str(res["encoding"]),
            confidence=float(res.get("confidence") or 0.0),
            language=str(res.get("language") or ""),
        )
        for res in results
        if res.get("encoding") is not None
    ]

"""Upload validation: extension allow-list, magic-byte sniffing (extension must match content), size
limits, zip-bomb protection for OOXML, and a malware-scanning integration point (ClamAV clamd)."""

from __future__ import annotations

import io
import logging
import os
import socket
import struct
import zipfile
from dataclasses import dataclass

from app.core.config import get_settings
from app.core.errors import AppError, PayloadTooLarge, UnsupportedMedia

log = logging.getLogger(__name__)

SUPPORTED: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "txt": "text/plain",
    "md": "text/markdown",
    "markdown": "text/markdown",
    "csv": "text/csv",
    "html": "text/html",
    "htm": "text/html",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "tif": "image/tiff",
    "tiff": "image/tiff",
}
TEXT_TYPES = {"txt", "md", "markdown", "csv", "html", "htm"}
IMAGE_TYPES = {"png", "jpg", "jpeg", "tif", "tiff"}
OOXML_MARKER = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}
MAX_UNCOMPRESSED = 300 * 1024 * 1024
MAX_RATIO = 120


@dataclass
class ValidatedFile:
    file_type: str
    mime_type: str
    safe_name: str


def sanitize_filename(name: str) -> str:
    name = os.path.basename(name.replace("\\", "/")).strip()
    cleaned = "".join(c for c in name if c.isprintable() and c not in '<>:"/\\|?*').strip(". ")
    return cleaned[:200] or "document"


def _sniff(data: bytes, ext: str) -> bool:
    head = data[:16]
    if ext == "pdf":
        return b"%PDF-" in data[:1024]
    if ext in OOXML_MARKER:
        if not head.startswith(b"PK\x03\x04"):
            return False
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                infos = z.infolist()
                total = sum(i.file_size for i in infos)
                if total > MAX_UNCOMPRESSED or total > MAX_RATIO * max(len(data), 1):
                    raise AppError(
                        "Archive expands to an unsafe size (possible zip bomb)", code="unsafe_file"
                    )
                return OOXML_MARKER[ext] in {i.filename for i in infos}
        except zipfile.BadZipFile:
            return False
    if ext == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext in ("tif", "tiff"):
        return head[:4] in (b"II*\x00", b"MM\x00*")
    if ext in TEXT_TYPES:
        sample = data[:65536]
        if b"\x00" in sample:
            return False
        try:
            sample.decode("utf-8")
        except UnicodeDecodeError as e:
            # tolerate a multi-byte char cut at the sample boundary; otherwise allow latin-1 text
            if e.start < len(sample) - 4:
                try:
                    sample.decode("cp1252")
                except UnicodeDecodeError:
                    return False
        return True
    return False


def validate_upload(filename: str, data: bytes) -> ValidatedFile:
    s = get_settings()
    safe = sanitize_filename(filename or "document")
    ext = safe.rsplit(".", 1)[-1].lower() if "." in safe else ""
    if ext not in SUPPORTED:
        raise UnsupportedMedia(
            f"Unsupported file type '.{ext}'.", details={"supported": sorted(set(SUPPORTED))}
        )
    if len(data) == 0:
        raise AppError("The file is empty", code="empty_file")
    if len(data) > s.max_upload_mb * 1024 * 1024:
        raise PayloadTooLarge(f"File exceeds the {s.max_upload_mb} MB limit")
    if not _sniff(data, ext):
        raise UnsupportedMedia(f"File content does not match its '.{ext}' extension", code="content_mismatch")
    verdict = scan_for_malware(data)
    if verdict == "infected":
        raise AppError("The file was rejected by the malware scanner", code="malware_detected", status=422)
    file_type = {"markdown": "md", "htm": "html", "jpeg": "jpg", "tif": "tiff"}.get(ext, ext)
    return ValidatedFile(file_type=file_type, mime_type=SUPPORTED[ext], safe_name=safe)


def scan_for_malware(data: bytes) -> str:
    """Integration point. If CLAMAV_HOST is set, stream to clamd (INSTREAM). Returns
    'clean' | 'infected' | 'skipped'. Scanner outages fail closed in production, open in development."""
    host = os.environ.get("CLAMAV_HOST")
    if not host:
        return "skipped"
    port = int(os.environ.get("CLAMAV_PORT", "3310"))
    try:
        with socket.create_connection((host, port), timeout=15) as sock:
            sock.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 8192):
                chunk = data[i : i + 8192]
                sock.sendall(struct.pack("!L", len(chunk)) + chunk)
            sock.sendall(struct.pack("!L", 0))
            reply = sock.recv(4096).decode(errors="replace")
        return "infected" if "FOUND" in reply else "clean"
    except OSError as e:
        log.error("malware_scan_unavailable", extra={"error": str(e)})
        if get_settings().environment == "production":
            raise AppError(
                "Malware scanner unavailable; upload rejected", code="scanner_unavailable", status=503
            ) from e
        return "skipped"

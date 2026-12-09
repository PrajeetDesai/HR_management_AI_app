"""
Document storage on the local filesystem (employee and candidate documents).

Security measures:
- Extension allow-list (ALLOWED_UPLOAD_EXTENSIONS) *and* a magic-byte check,
  so a renamed executable can't be uploaded as a .pdf.
- Size limit enforced while streaming (never reads an oversized file fully).
- Office files with macros, archives that unpack to something huge ("zip bombs")
  and images with absurd dimensions are refused.
- Files are stored under a random UUID name - the user-supplied filename is
  only kept as metadata, so path traversal is impossible.
- SHA-256 recorded for integrity checks.

To move to S3/Azure Blob later, replace `store_stream` / `open_path` / `delete_file`.
"""
from __future__ import annotations

import hashlib
import io
import re
import uuid
import warnings
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, NotFoundError
from app.models.misc import EmployeeDocument

_CHUNK = 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024  # an Office file, once unpacked
MAX_PART_BYTES = 30 * 1024 * 1024  # one XML part of it (read into memory to find text)
MAIN_FOLDER = {"docx": "word/", "xlsx": "xl/", "pptx": "ppt/"}
MAX_ARCHIVE_FILES = 3000
MAX_PIXELS = 60_000_000  # about 60 megapixels
DOCUMENT_CATEGORIES = {"id_proof", "address_proof", "education", "offer_letter", "appointment_letter",
                       "payslip", "relieving_letter", "experience_letter", "contract", "policy_ack", "other"}

# extension -> list of acceptable leading byte signatures (None = text check)
_SIGNATURES: dict[str, list[bytes] | None] = {
    "pdf": [b"%PDF"],
    "png": [b"\x89PNG\r\n\x1a\n"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "gif": [b"GIF87a", b"GIF89a"],
    "docx": [b"PK\x03\x04"],
    "xlsx": [b"PK\x03\x04"],
    "pptx": [b"PK\x03\x04"],
    "doc": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "xls": [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"],
    "csv": None,
    "txt": None,
}
_CONTENT_TYPES = {
    "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "doc": "application/msword", "xls": "application/vnd.ms-excel", "csv": "text/csv", "txt": "text/plain",
}


def _storage_root() -> Path:
    root = Path(settings.upload_dir)
    if not root.is_dir():
        root.mkdir(parents=True, exist_ok=True)
    return root


def _extension(filename: str) -> str:
    return Path(filename).suffix.lower().lstrip(".")


def safe_display_name(filename: str) -> str:
    """Strip any path and odd characters from a user-supplied filename."""
    name = Path(filename.replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ()]", "_", name).strip(" .")
    return (name or "file")[:200]


def _validate_signature(ext: str, head: bytes, *, utf8: bool = True) -> None:
    sigs = _SIGNATURES.get(ext, [])
    if sigs is None:  # text formats: must be valid UTF-8 without NUL bytes
        if b"\x00" in head:
            raise AppError("File content does not look like a text file", code="invalid_file_content")
        if not utf8:
            return
        try:
            head.decode("utf-8")
        except UnicodeDecodeError:
            # head may cut a multi-byte char; tolerate an incomplete trailing sequence
            try:
                head[:-3].decode("utf-8")
            except UnicodeDecodeError as exc:
                raise AppError("Text files must be UTF-8 encoded", code="invalid_file_content") from exc
        return
    if not any(head.startswith(sig) for sig in sigs):
        raise AppError(f"File content does not match the .{ext} extension", code="invalid_file_content")


def _check_office(ext: str, source) -> None:
    """Office files are zip archives: no macros, no path tricks and nothing that unpacks to an enormous size."""
    try:
        with zipfile.ZipFile(source) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise AppError("This Office file is damaged.", code="invalid_file_content") from exc
    names = [i.filename.replace("\\", "/").lower() for i in infos]
    if ("[content_types].xml" not in names or not any(n.startswith(MAIN_FOLDER[ext]) for n in names)
            or any(n.startswith("/") or ".." in n.split("/") for n in names)):
        raise AppError(f"This is not a valid .{ext} file.", code="invalid_file_content")
    if any(n.rsplit("/", 1)[-1] in ("vbaproject.bin", "vbadata.xml") for n in names):
        raise AppError("Office files with macros are not allowed. Save a copy without macros.", code="macros_not_allowed")
    if (len(infos) > MAX_ARCHIVE_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES
            or any(i.file_size > MAX_PART_BYTES for i in infos if i.filename.lower().endswith((".xml", ".rels")))):
        raise AppError("This file unpacks to too much data.", code="file_too_large")


def _check_image(source) -> None:
    from PIL import Image

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # the size is checked below
            with Image.open(source, formats=("PNG", "JPEG", "GIF")) as image:
                width, height = image.size
    except Image.DecompressionBombError as exc:
        raise AppError("This image is too large.", code="file_too_large") from exc
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds of errors for damaged files
        raise AppError("This image is damaged.", code="invalid_file_content") from exc
    if width * height > MAX_PIXELS:
        raise AppError("This image is too large.", code="file_too_large")


def _check_content(ext: str, source) -> None:
    """`source`: the stored file's path, or the bytes of a file that is not stored."""
    opened = io.BytesIO(source) if isinstance(source, bytes) else source
    if ext in ("docx", "xlsx", "pptx"):
        _check_office(ext, opened)
    elif ext in ("png", "jpg", "jpeg", "gif"):
        _check_image(opened)
    elif ext in ("doc", "xls"):
        data = source if isinstance(source, bytes) else source.read_bytes()
        if "_VBA_PROJECT".encode("utf-16-le") in data:
            raise AppError("Office files with macros are not allowed. Save a copy without macros.", code="macros_not_allowed")


@dataclass
class StoredFile:
    """A validated file written to storage (not yet linked to any record)."""

    original_filename: str
    stored_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    extension: str


def store_stream(stream: BinaryIO, filename: str, *, allowed: set[str] | None = None) -> StoredFile:
    """Validate (extension, magic bytes, size) and write a file to storage.
    `allowed` narrows the extension allow-list (e.g. only pdf/docx for resumes)."""
    original = safe_display_name(filename or "file")
    ext = _extension(original)
    permitted = settings.allowed_extensions & (allowed or settings.allowed_extensions)
    if ext not in permitted or ext not in _SIGNATURES:
        raise AppError(f"File type .{ext or '?'} is not allowed. Allowed: {', '.join(sorted(permitted))}", code="invalid_file_type")

    stored_name = f"{uuid.uuid4().hex}.{ext}"
    dest = _storage_root() / stored_name
    digest, size, head = hashlib.sha256(), 0, b""
    try:
        with dest.open("wb") as out:
            while chunk := stream.read(_CHUNK):
                if not head:
                    head = chunk[:8192]
                    _validate_signature(ext, head)
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise AppError(f"File is larger than {settings.max_upload_size_mb} MB", code="file_too_large")
                digest.update(chunk)
                out.write(chunk)
        if size == 0:
            raise AppError("File is empty", code="empty_file")
        _check_content(ext, dest)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return StoredFile(original, stored_name, _CONTENT_TYPES[ext], size, digest.hexdigest(), ext)


def store_bytes(data: bytes, filename: str, *, allowed: set[str] | None = None) -> StoredFile:
    return store_stream(io.BytesIO(data), filename, allowed=allowed)


def read_upload(upload: UploadFile, *, allowed: set[str]) -> bytes:
    """A file that is processed straight away and not stored (imports, bill scans), with the same checks."""
    ext = _extension(safe_display_name(upload.filename or "file"))
    if ext not in allowed or ext not in _SIGNATURES:
        raise AppError(f"File type .{ext or '?'} is not allowed. Allowed: {', '.join(sorted(allowed))}", code="invalid_file_type")
    data = upload.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise AppError(f"File is larger than {settings.max_upload_size_mb} MB", code="file_too_large")
    if not data:
        raise AppError("File is empty", code="empty_file")
    _validate_signature(ext, data[:8192], utf8=False)  # spreadsheet programs often save CSV in a local encoding
    _check_content(ext, data)
    return data


def save_upload(db: Session, *, employee_id: int, upload: UploadFile, category: str, uploaded_by_id: int) -> EmployeeDocument:
    if category not in DOCUMENT_CATEGORIES:
        raise AppError(f"Unknown category '{category}'", code="invalid_category")
    f = store_stream(upload.file, upload.filename or "file")
    doc = EmployeeDocument(
        employee_id=employee_id,
        category=category,
        original_filename=f.original_filename,
        stored_filename=f.stored_filename,
        content_type=f.content_type,
        size_bytes=f.size_bytes,
        sha256=f.sha256,
        uploaded_by_id=uploaded_by_id,
    )
    db.add(doc)
    db.flush()
    return doc


def read_bytes(stored_filename: str) -> bytes:
    return open_path(_Ref(stored_filename)).read_bytes()


def write_file(stored_filename: str, data: bytes) -> None:
    """Write already-checked bytes to storage; the name may include one folder (e.g. photos/<uuid>.jpg)."""
    root = _storage_root().resolve()
    path = (root / stored_filename).resolve()
    if root not in path.parents:
        raise AppError("Bad storage path", code="bad_path")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def path_of(stored_filename: str) -> Path:
    return open_path(_Ref(stored_filename))


def delete_stored(stored_filename: str) -> None:
    delete_file(_Ref(stored_filename))


@dataclass
class _Ref:
    stored_filename: str


def open_path(doc) -> Path:
    """Path of a stored file for any record with a `stored_filename`."""
    root = _storage_root().resolve()
    path = (root / doc.stored_filename).resolve()
    if root not in path.parents or not path.is_file():
        raise NotFoundError("File is missing from storage")
    return path


def delete_file(doc) -> None:
    try:
        open_path(doc).unlink(missing_ok=True)
    except NotFoundError:
        pass

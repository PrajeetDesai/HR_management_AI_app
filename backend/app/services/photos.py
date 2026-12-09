"""
Employee profile photos.

- Only JPEG, PNG or WebP pictures up to 5 MB and 60 megapixels, and the bytes must really be such a picture.
- Every photo is redrawn as a small square JPEG (SIDE pixels). That drops everything that is not the picture
  itself, such as camera details and the GPS location phones store, and keeps lists fast.
- Stored under a random name in the document storage (photos/ folder); the user's file name is not kept.
- Shown through signed links (Employee.photo_url): an <img> tag can't send the sign-in token, so the API gives
  people who may see the employee a link that works for one to two hours and stops working when the photo changes.
  Like every API response, photos are sent with "Cache-Control: no-store".
"""
from __future__ import annotations

import hashlib
import hmac
import io
import time
import uuid
import warnings
from pathlib import Path

from fastapi import UploadFile

from app.core.config import settings
from app.core.errors import AppError, NotFoundError
from app.services import documents

PHOTO_TYPES = {"jpg", "jpeg", "png", "webp"}
MAX_PHOTO_BYTES = 5 * 1024 * 1024
SIDE = 320  # pixels; sharp up to about 160 px on screen on a high-density display
FOLDER = "photos"
_LINK_HOURS = 2


def _key() -> bytes:
    return hashlib.sha256(b"hrms-employee-photo:" + settings.jwt_secret_key.encode()).digest()


def _sign(employee_id: int, version: str, expires: int) -> str:
    return hmac.new(_key(), f"{employee_id}.{version}.{expires}".encode(), hashlib.sha256).hexdigest()[:32]


def _version(filename: str) -> str:
    return Path(filename).stem[:12]


def url_for(employee_id: int, filename: str | None, now: float | None = None) -> str | None:
    """A signed link to the photo. It is the same for a whole hour, so a page drawn twice asks for it once."""
    if not filename:
        return None
    expires = (int(now if now is not None else time.time()) // 3600 + _LINK_HOURS) * 3600
    version = _version(filename)
    return f"{settings.api_prefix}/employees/{employee_id}/photo?v={version}&exp={expires}&sig={_sign(employee_id, version, expires)}"


def check_link(employee, version: str, expires: int, signature: str, now: float | None = None) -> Path:
    """The stored file behind a signed link, or 404 for a wrong, old or expired link."""
    t = int(now if now is not None else time.time())
    if (employee is None or not employee.photo_filename or employee.anonymized
            or not t <= expires <= t + (_LINK_HOURS + 1) * 3600 or version != _version(employee.photo_filename)
            or not hmac.compare_digest(signature, _sign(employee.id, version, expires))):
        raise NotFoundError("Photo not found")
    return documents.path_of(employee.photo_filename)


def _read(upload: UploadFile) -> bytes:
    name = documents.safe_display_name(upload.filename or "photo")
    if Path(name).suffix.lower().lstrip(".") not in PHOTO_TYPES:
        raise AppError("Choose a JPG, PNG or WebP picture.", code="invalid_file_type")
    data = upload.file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise AppError("The picture is larger than 5 MB.", code="file_too_large")
    if not data:
        raise AppError("File is empty", code="empty_file")
    return data


def redraw(data: bytes) -> bytes:
    """The picture as a SIDE x SIDE JPEG, centred a little above the middle (where faces usually are)."""
    from PIL import Image, ImageOps

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # the size is checked below
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as image:
                if image.width * image.height > documents.MAX_PIXELS:
                    raise AppError("This picture is too large.", code="file_too_large")
                picture = ImageOps.exif_transpose(image)  # phones store the rotation separately
                if picture.mode in ("RGBA", "LA", "P", "PA"):  # transparent parts become white
                    rgba = picture.convert("RGBA")
                    picture = Image.new("RGB", rgba.size, (255, 255, 255))
                    picture.paste(rgba, mask=rgba.getchannel("A"))
                side = max(1, min(SIDE, picture.width, picture.height))
                square = ImageOps.fit(picture.convert("RGB"), (side, side), Image.Resampling.LANCZOS, centering=(0.5, 0.4))
                out = io.BytesIO()
                square.save(out, "JPEG", quality=84, optimize=True, progressive=True)  # no EXIF: nothing is copied over
                return out.getvalue()
    except AppError:
        raise
    except Image.DecompressionBombError as exc:
        raise AppError("This picture is too large.", code="file_too_large") from exc
    except Exception as exc:  # noqa: BLE001 - Pillow raises many kinds of errors for damaged files
        raise AppError("This file is not a picture that can be read. Choose a JPG, PNG or WebP picture.", code="invalid_file_content") from exc


def replace(employee, upload: UploadFile) -> str | None:
    """Store a new photo for the employee; returns the old file's name, to delete once the change is saved."""
    data = redraw(_read(upload))
    name = f"{FOLDER}/{uuid.uuid4().hex}.jpg"
    documents.write_file(name, data)
    old, employee.photo_filename = employee.photo_filename, name
    return old


def remove(employee) -> str | None:
    old, employee.photo_filename = employee.photo_filename, None
    return old


def discard(filename: str | None) -> None:
    if filename:
        documents.delete_stored(filename)
